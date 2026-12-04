import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
import stat
import warnings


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

    def make_zip(self, duplicate=False, unexpected=False, symlink=False):
        path = self.root / "artifact.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name in (ISO, "build-receipt.txt", "installer.sha256"):
                archive.write(self.root / name, name)
            for name in ("build-packages.tsv", "apt-index-uris.txt",
                         "wifi-packages.sha256"):
                entry = zipfile.ZipInfo(name)
                if symlink:
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(entry, "fixture metadata")
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    archive.write(self.root / ISO, ISO)
            if unexpected:
                archive.writestr("../unexpected", "fixture")
        return path

    def check_zip(self, path, digest=None, include_digest=True):
        args = [sys.executable, str(SCRIPT), str(path),
                "--source-commit", self.commit, "--iso-sha256", self.digest]
        if include_digest:
            args += ["--zip-sha256", digest or hashlib.sha256(
                path.read_bytes()).hexdigest()]
        return subprocess.run(args, capture_output=True, text=True)

    def test_zip_match(self):
        result = self.check_zip(self.make_zip())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified ZIP checksum", result.stdout)

    def test_zip_wrong_outer_digest(self):
        result = self.check_zip(self.make_zip(), digest="b" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ZIP digest mismatch", result.stderr)

    def test_zip_duplicate(self):
        self.assertNotEqual(self.check_zip(self.make_zip(duplicate=True)).returncode, 0)

    def test_zip_unexpected_member(self):
        self.assertNotEqual(self.check_zip(self.make_zip(unexpected=True)).returncode, 0)

    def test_zip_symlink_member(self):
        self.assertNotEqual(self.check_zip(self.make_zip(symlink=True)).returncode, 0)

    def test_zip_requires_outer_digest(self):
        self.assertNotEqual(self.check_zip(self.make_zip(), include_digest=False).returncode, 0)

    def test_zip_wrong_inner_digest(self):
        (self.root / ISO).write_bytes(b"changed")
        result = self.check_zip(self.make_zip())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ISO digest mismatch", result.stderr)

    def test_zip_malformed(self):
        path = self.root / "artifact.zip"
        path.write_bytes(b"not a zip")
        self.assertNotEqual(self.check_zip(path).returncode, 0)
