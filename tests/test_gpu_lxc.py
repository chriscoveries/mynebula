from pathlib import Path
import subprocess
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
GPU_SCRIPTS = ("render-gpu-lxc-profile.sh", "inkling-gpu-lxc.sh")


class GpuLxcScripts(unittest.TestCase):
    def test_shell_syntax(self):
        for name in GPU_SCRIPTS:
            with self.subTest(script=name):
                subprocess.run(
                    ["bash", "-n", str(SCRIPTS / name)], check=True, timeout=5
                )

    def test_wrong_invocation_refuses_before_provisioning(self):
        for name in GPU_SCRIPTS:
            with self.subTest(script=name):
                result = subprocess.run(
                    ["bash", str(SCRIPTS / name)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("usage:", result.stderr)
