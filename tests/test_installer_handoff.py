import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-installer-handoff.py"
ISO = "nebula-universal-confirm-install.iso"


class TestInstallerHandoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.commit = "a" * 40
        self.digest = hashlib.sha256(b"fixture").hexdigest()
        (self.root / ISO).write_bytes(b"fixture")
        self.receipt = self.root / "build-receipt.txt"
        self.receipt.write_text(
            f"source_commit={self.commit}\nfirst_iso_sha256={self.digest}\n"
            f"repeat_iso_sha256={self.digest}\n")
        self.manifest = self.root / "installer.sha256"
        self.manifest.write_text(f"{self.digest}  {ISO}\n")

    def check(self, commit=None, digest=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root),
             "--source-commit", commit or self.commit,
             "--iso-sha256", digest or self.digest],
            capture_output=True, text=True)

    def test_match(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("signature not verified", result.stdout)

    def test_wrong_commit(self):
        self.assertNotEqual(self.check(commit="b" * 40).returncode, 0)

    def test_duplicate_receipt(self):
        self.receipt.write_text(self.receipt.read_text() +
                                f"source_commit={self.commit}\n")
        self.assertNotEqual(self.check().returncode, 0)

    def test_changed_iso(self):
        (self.root / ISO).write_bytes(b"changed")
        self.assertNotEqual(self.check().returncode, 0)

    def test_wrong_repeat(self):
        self.receipt.write_text(self.receipt.read_text().replace(
            f"repeat_iso_sha256={self.digest}", "repeat_iso_sha256=" + "b" * 64))
        self.assertNotEqual(self.check().returncode, 0)

    def test_wrong_manifest_name(self):
        self.manifest.write_text(f"{self.digest}  other.iso\n")
        self.assertNotEqual(self.check().returncode, 0)

    def test_symlink(self):
        path = self.root / ISO
        other = self.root / "other.iso"
        path.rename(other)
        path.symlink_to(other)
        self.assertNotEqual(self.check().returncode, 0)

    def test_wrong_expected_digest(self):
        self.assertNotEqual(self.check(digest="b" * 64).returncode, 0)
