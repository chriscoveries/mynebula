import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "garm-forward.sh"

GOOD = """# example node config (documentation addresses)
GARM_VIP=192.0.2.1
GARM_PORT=9997
GARM_TARGET="198.51.100.10"
CI_BRIDGE=ci-br0
CI_SUBNET=203.0.113.0/24
"""


def run(config: str, *args: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "garm-forward.env"
        env_file.write_text(config, encoding="utf-8")
        env = dict(os.environ, MYNEBULA_GARM_FORWARD_ENV=str(env_file))
        return subprocess.run(
            ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, check=False
        )


class GarmForwardTest(unittest.TestCase):
    def test_print_renders_scoped_rules(self):
        result = run(GOOD, "print")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn("table ip mynebula_garm_forward", out)
        self.assertIn(
            'iifname "ci-br0" ip daddr 192.0.2.1 tcp dport 9997 counter dnat to 198.51.100.10:9997', out
        )
        self.assertIn(
            'ip saddr 203.0.113.0/24 oifname "tailscale0" ip daddr 198.51.100.10 tcp dport 9997 counter masquerade',
            out,
        )

    def test_target_port_and_interface_override(self):
        result = run(GOOD + "GARM_TARGET_PORT=9443\nTAILNET_IF=ts0\n", "print")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dnat to 198.51.100.10:9443", result.stdout)
        self.assertIn('oifname "ts0"', result.stdout)

    def test_rejects_bad_values(self):
        cases = {
            "GARM_PORT=70000\n": "GARM_PORT",
            "GARM_VIP=192.0.2.300\n": "GARM_VIP",
            'CI_BRIDGE=br0"; flush ruleset\n': "CI_BRIDGE",
            "CI_SUBNET=203.0.113.0\n": "CI_SUBNET",
            "EXTRA=1\n": "unknown key",
            "not a pair\n": "KEY=VALUE",
        }
        for line, message in cases.items():
            with self.subTest(line=line):
                result = run(GOOD + line, "print")
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)

    def test_missing_required_key(self):
        result = run(GOOD.replace("GARM_TARGET=\"198.51.100.10\"\n", ""), "print")
        self.assertEqual(result.returncode, 2)
        self.assertIn("GARM_TARGET", result.stderr)

    def test_config_is_not_executed(self):
        result = run(GOOD + "GARM_PORT=$(touch /tmp/garm-forward-pwned)\n", "print")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(Path("/tmp/garm-forward-pwned").exists())

    def test_apply_requires_root(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        result = run(GOOD, "apply")
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires root", result.stderr)

    def test_usage(self):
        result = run(GOOD)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage", result.stderr)


if __name__ == "__main__":
    unittest.main()
