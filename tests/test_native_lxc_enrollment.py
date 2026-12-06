"""Offline native LXC pilot enrollment contracts; no live SSH, tailnet or frontend."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("register", Path(__file__).resolve().parents[1] / "scripts/frontend-autoregister.py")
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)

class NativeLxcEnrollment(unittest.TestCase):
    def test_report_requires_lxc_and_verified_host_key(self):
        report = dict(verified=True, lxc=True, driver="lxc", oneadmin=True,
                      tagged_tailnet=True, private_media_consumed=True, update_policy=True,
                      ubuntu="26.04", opennebula="7.4.1-1")
        peer = {"Tags": [register.TAG]}
        with patch.object(register, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(report))) as run:
            self.assertTrue(register.verified(peer, "nebula-123456789abc.test"))
            self.assertIn("StrictHostKeyChecking=yes", run.call_args.args[0])
        report.update(driver="kvm", kvm=True)
        with patch.object(register, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(report))):
            self.assertFalse(register.verified(peer, "nebula-123456789abc.test"))

    def test_existing_kvm_refused_and_monitored_lxc_required(self):
        name = "nebula-123456789abc"
        dns = name + ".test"
        status = {"Peer": {"one": {"HostName": name, "DNSName": dns, "Tags": [register.TAG], "Online": True, "OS": "linux"}}}
        row = {"NAME": dns, "CLUSTER_ID": 1, "IM_MAD": "kvm", "VM_MAD": "kvm", "STATE": 2}
        cluster = {"NAME": name, "ID": 1}
        def pool(command, _):
            return [row] if command == "onehost" else [cluster]
        with patch("sys.argv", ["register", "--only-node", name]), patch.object(register, "pool", side_effect=pool), patch.object(register, "run", return_value=SimpleNamespace(stdout=json.dumps(status))), patch.object(register, "verified", return_value=True):
            with self.assertRaisesRegex(ValueError, "refusing conversion"):
                register.main()
            row.update(IM_MAD="lxc", VM_MAD="lxc", STATE=1)
            self.assertEqual(register.main(), 1)
            row["STATE"] = 2
            self.assertEqual(register.main(), 0)

    def test_requires_explicit_node(self):
        with patch("sys.argv", ["register"]), patch.object(register, "run") as run:
            with self.assertRaises(SystemExit):
                register.main()
            run.assert_not_called()

if __name__ == "__main__":
    unittest.main()
