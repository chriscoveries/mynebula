"""Offline smoke tests for the pinned Coder template staging helper."""
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "stage-coder-incus.sh"


class CoderStage(unittest.TestCase):
    def test_refuses_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp)
            result = subprocess.run(["bash", str(SCRIPT), str(dest)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("existing destination", result.stderr)

    def test_bad_download_never_creates_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            curl = root / "curl"
            curl.write_text('#!/bin/bash\nwhile [ "$#" -gt 0 ]; do\n'
                            ' if [ "$1" = --output ]; then shift; '
                            'printf bad > "$1"; exit 0; fi\n'
                            ' shift\ndone\nexit 1\n')
            curl.chmod(0o755)
            dest = root / "new"
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"])
            result = subprocess.run(["bash", str(SCRIPT), str(dest)],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertFalse(dest.exists())
            self.assertIn("blob mismatch", result.stderr)


if __name__ == "__main__":
    unittest.main()
