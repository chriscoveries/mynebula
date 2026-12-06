import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prove-disk-equality.py"


@unittest.skipUnless(shutil.which("qemu-img"), "requires qemu-utils")
class TestDiskEquality(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.before = self.root / "before.raw"
        self.after = self.root / "after.raw"
        self.before.write_bytes(b"fixture" + bytes(4096 - 7))
        self.after.write_bytes(self.before.read_bytes())

    def proof(self, before=None, after=None, fmt="raw"):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--before-format", "raw",
             "--after-format", fmt, str(before or self.before),
             str(after or self.after)], check=False, capture_output=True, text=True)

    def test_equal(self):
        result = self.proof()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt["guest_sectors_equal"])
        self.assertEqual(receipt["virtual_size_bytes"], 4096)

    def test_changed_byte(self):
        self.after.write_bytes(b"x" + self.before.read_bytes()[1:])
        self.assert_refused(self.proof())

    def test_zero_extension(self):
        self.after.write_bytes(self.before.read_bytes() + bytes(512))
        self.assert_refused(self.proof())

    def test_same_inode_and_symlink(self):
        self.assert_refused(self.proof(after=self.before))
        link = self.root / "link.raw"
        link.symlink_to(self.after)
        self.assert_refused(self.proof(after=link))

    def test_qcow2_and_backing_refusal(self):
        standalone = self.root / "standalone.qcow2"
        subprocess.run(["qemu-img", "convert", "-f", "raw", "-O", "qcow2",
                        str(self.before), str(standalone)], check=True)
        result = self.proof(after=standalone, fmt="qcow2")
        self.assertEqual(result.returncode, 0, result.stderr)
        overlay = self.root / "overlay.qcow2"
        subprocess.run(["qemu-img", "create", "-f", "qcow2", "-F", "raw",
                        "-b", str(self.before), str(overlay)], check=True)
        self.assert_refused(self.proof(after=overlay, fmt="qcow2"))

    def test_partial_raw_sector_refused(self):
        # Even identical partial-sector files are not complete disk fixtures.
        self.before.write_bytes(self.before.read_bytes() + b"x")
        self.after.write_bytes(self.before.read_bytes())
        self.assert_refused(self.proof())

    def test_external_qcow2_data_refused(self):
        # Both images read as zeros, so content comparison alone would pass.
        self.before.write_bytes(bytes(4096))
        external = self.root / "external.qcow2"
        data = self.root / "external.raw"
        subprocess.run(["qemu-img", "create", "-f", "qcow2", "-o",
                        f"data_file={data},data_file_raw=on",
                        str(external), "4096"], check=True)
        subprocess.run(["qemu-img", "compare", "-f", "raw", "-F", "qcow2",
                        str(self.before), str(external)], check=True)
        self.assert_refused(self.proof(after=external, fmt="qcow2"))

    def test_invalid_image(self):
        self.assert_refused(self.proof(after=self.after, fmt="qcow2"))

    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
