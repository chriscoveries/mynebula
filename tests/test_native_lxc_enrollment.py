"""Offline native LXC pilot enrollment contracts; no live SSH, tailnet or frontend."""
import importlib.util
import json
import os
import subprocess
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


    def test_lxcfs_activation_and_read_only_verification(self):
        root = Path(__file__).resolve().parents[1]
        firstboot = (root / "scripts/firstboot-node.sh").read_text()
        verifier = (root / "scripts/verify-node.sh").read_text()
        self.assertLess(firstboot.index("ensure_lxcfs\nfi"), firstboot.index("# --- Tailscale"))
        for script, name in ((firstboot, "ensure_lxcfs"), (verifier, "lxcfs_ready")):
            function = name + "() {" + script.split(name + "() {", 1)[1].split("\n}", 1)[0] + "\n}"
            for scenario, expected in (("ready", 0), ("delayed", 0 if name == "ensure_lxcfs" else 1),
                                       ("inactive", 1), ("wrong-mount", 1), ("unreadable", 1)):
                with self.subTest(function=name, scenario=scenario):
                    mocks = r'''
systemctl() {
  case "$1" in
    enable) [[ "$2" == --now && "$3" == lxcfs.service ]] ;;
    is-enabled) return 0 ;;
    is-active) [[ "$scenario" != inactive ]] ;;
    status) return 0 ;;
    *) return 1 ;;
  esac
}
findmnt() {
  [[ "$*" == "-rn --mountpoint /var/lib/lxcfs -o FSTYPE" ]] || return 1
  if [[ "$scenario" == wrong-mount || ( "$scenario" == delayed && "${attempt:-1}" == 1 ) ]]; then
    echo ext4
  else
    echo fuse.lxcfs
  fi
}
timeout() { [[ "$*" == "5 grep -q ^MemTotal: /var/lib/lxcfs/proc/meminfo" && "$scenario" != unreadable ]]; }
sleep() { :; }
'''
                    result = subprocess.run(
                        ["bash", "-euo", "pipefail", "-c", mocks + "\n" + function + "\n" + name],
                        env={**os.environ, "scenario": scenario}, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, expected, result.stderr)

if __name__ == "__main__":
    unittest.main()
