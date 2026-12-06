"""Offline native LXC pilot enrollment contracts; no live SSH, tailnet or frontend."""

import base64
from contextlib import nullcontext
import hashlib
import importlib.util
from ipaddress import IPv4Address
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_render import PUBLIC_KEY

spec = importlib.util.spec_from_file_location(
    "register", Path(__file__).resolve().parents[1] / "scripts/frontend-autoregister.py"
)
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)


class NativeLxcEnrollment(unittest.TestCase):
    def test_report_requires_lxc_and_verified_host_key(self):
        report = dict(
            local_verified=True,
            lxc=True,
            driver="lxc",
            oneadmin=True,
            update_policy=True,
            ubuntu="26.04",
            opennebula="7.4.1-1",
        )
        address = str(IPv4Address(3221225985))  # documentation address
        with TemporaryDirectory() as directory:
            with patch.object(
                register, "TemporaryDirectory", return_value=nullcontext(directory)
            ):
                with patch.object(
                    register,
                    "run",
                    return_value=SimpleNamespace(
                        returncode=0, stdout=json.dumps(report)
                    ),
                ) as run:
                    self.assertTrue(register.verified(address, PUBLIC_KEY))
                    options = run.call_args.args[0]
                    self.assertIn("StrictHostKeyChecking=yes", options)
                    self.assertIn("BindInterface=tailscale0", options)
                    self.assertIn(address, options)
                    self.assertIn(
                        "systemctl is-active --quiet lxcfs.service && ", options[-1]
                    )
                    self.assertIn("/var/lib/lxcfs/proc/meminfo && ", options[-1])
                    self.assertEqual(
                        (Path(directory) / "known_hosts").read_text(),
                        f"{address} {PUBLIC_KEY}\n",
                    )
                report.update(driver="kvm")
                with patch.object(
                    register,
                    "run",
                    return_value=SimpleNamespace(
                        returncode=0, stdout=json.dumps(report)
                    ),
                ):
                    self.assertFalse(register.verified(address, PUBLIC_KEY))

    def test_wrong_console_fingerprint_refuses(self):
        address = str(IPv4Address(3221225985))
        key = base64.b64decode(PUBLIC_KEY.split()[1])
        expected = "SHA256:" + base64.b64encode(
            hashlib.sha256(key).digest()
        ).decode().rstrip("=")
        with patch.object(
            register,
            "run",
            return_value=SimpleNamespace(
                returncode=0, stdout=f"{address} {PUBLIC_KEY}\n"
            ),
        ):
            self.assertEqual(register.scanned_key(address, expected), PUBLIC_KEY)
            wrong = expected[:-1] + ("A" if expected[-1] != "A" else "B")
            with self.assertRaisesRegex(register.Refused, "host-key-mismatch"):
                register.scanned_key(address, wrong)

    def test_peer_discovery_alone_never_allows_enrollment(self):
        node = "nebula-123456789abc"
        address = str(IPv4Address(3221225985))
        record = {
            "node": node,
            "node_id": "test-node",
            "state": "approved",
            "tailnet_address": address,
            "fingerprint": "fixture",
        }
        args = SimpleNamespace(only_node=node, approved_record=None)
        empty = dict(BackendState="Running", Peer={})
        with (
            patch.object(register, "approval", return_value=record),
            patch.object(
                register, "run", return_value=SimpleNamespace(stdout=json.dumps(empty))
            ) as run,
        ):
            with self.assertRaisesRegex(
                register.Refused, "approved-device-unavailable"
            ):
                register.reconcile(args)
            run.assert_called_once_with(["tailscale", "status", "--json"])

        peer = dict(
            ID="test-node",
            HostName=node,
            Online=True,
            InNetworkMap=True,
            OS="linux",
            Tags=[register.TAG],
            TailscaleIPs=[address],
        )
        live = dict(BackendState="Running", Peer={"matched": peer})
        with (
            patch.object(register, "approval", return_value=record),
            patch.object(
                register,
                "run",
                side_effect=[
                    SimpleNamespace(stdout=json.dumps(live)),
                    SimpleNamespace(stdout='[{"dev":"other-route"}]'),
                ],
            ) as run,
            patch.object(register, "scanned_key") as scan,
        ):
            with self.assertRaisesRegex(register.Refused, "tailnet-route-unverified"):
                register.reconcile(args)
            run.assert_called_with(["ip", "-j", "-4", "route", "get", address])
            scan.assert_not_called()

    def test_lost_pinned_ssh_rejects_a_write_even_if_peer_is_still_visible(self):
        node = "nebula-123456789abc"
        address = str(IPv4Address(3221225985))
        args = SimpleNamespace(only_node=node, approved_record=None)
        with (
            patch.object(register, "approval", return_value={"fingerprint": "fixture"}),
            patch.object(register, "peer_address", return_value=address),
            patch.object(register, "scanned_key", return_value=PUBLIC_KEY),
            patch.object(register, "verified", return_value=True),
            patch.object(register, "pool", return_value=[]),
            patch.object(register, "native_policy"),
            patch.object(register, "pin_for_opennebula"),
            patch.object(
                register,
                "run",
                return_value=SimpleNamespace(
                    returncode=1,
                    stdout="",
                ),
            ) as run,
        ):
            with self.assertRaisesRegex(
                register.Refused, "opennebula-pinned-node-not-ready"
            ):
                register.reconcile(args)
            run.assert_called_once_with(
                ["ssh", "-n", address, register.READINESS], user="oneadmin", check=False
            )

    def test_native_ssh_policy_uses_effective_openssh_configuration(self):
        address = str(IPv4Address(3221225985))
        home = Path.home()
        options = [
            "User=oneadmin",
            "BindInterface=tailscale0",
            "HostKeyAlgorithms=ssh-ed25519",
            "GlobalKnownHostsFile=/dev/null",
            f"UserKnownHostsFile={home / '.ssh' / 'known_hosts'}",
            "VerifyHostKeyDNS=no",
            "ControlMaster=no",
        ]
        contract = ["ssh", "-G", "-F", "/dev/null"]
        for option in options:
            contract.extend(("-o", option))
        for policy, effective_option in (
            ("strict", "StrictHostKeyChecking=yes"),
            ("accept-new", "StrictHostKeyChecking=accept-new"),
            ("key-update", "UpdateHostKeys=yes"),
            ("destination", "HostName=localhost"),
            ("port", "Port=2222"),
            ("proxy", "ProxyCommand=/bin/false"),
            ("mux", "ControlPath=/tmp/mynebula-test-control"),
        ):
            with self.subTest(policy=policy):
                configuration = subprocess.run(
                    [
                        *contract,
                        "-o",
                        effective_option,
                        "-o",
                        "StrictHostKeyChecking=yes",
                        "-o",
                        "UpdateHostKeys=no",
                        address,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=5,
                ).stdout
                if policy == "strict":
                    register.check_native_policy(address, home, configuration)
                else:
                    with self.assertRaisesRegex(
                        register.Refused, "opennebula-ssh-policy-differs"
                    ):
                        register.check_native_policy(address, home, configuration)

    def test_approval_is_rechecked_after_native_ssh_before_host_or_cluster_create(self):
        name = "nebula-123456789abc"
        address = str(IPv4Address(3221225985))
        record = {"fingerprint": "fixture"}
        args = SimpleNamespace(only_node=name, approved_record=None)
        for clusters in ([], [{"NAME": name, "ID": 1}]):
            with (
                patch.object(register, "approval", side_effect=[record, record, {}]),
                patch.object(register, "peer_address", return_value=address),
                patch.object(register, "scanned_key", return_value=PUBLIC_KEY),
                patch.object(register, "verified", return_value=True),
                patch.object(register, "native_policy"),
                patch.object(register, "pin_for_opennebula"),
                patch.object(register, "native_ready") as ready,
                patch.object(register, "pool", side_effect=[[], clusters, []]),
                patch.object(register, "run") as run,
            ):
                with self.assertRaisesRegex(
                    register.Refused, "approved-record-changed"
                ):
                    register.reconcile(args)
                ready.assert_called_once_with(address, PUBLIC_KEY)
                run.assert_not_called()

    def test_existing_kvm_refused_and_monitored_lxc_required(self):
        name = "nebula-123456789abc"
        address = str(IPv4Address(3221225985))
        row = {
            "NAME": address,
            "CLUSTER_ID": 1,
            "IM_MAD": "kvm",
            "VM_MAD": "kvm",
            "STATE": 2,
        }
        cluster = {"NAME": name, "ID": 1}

        def pool(command, _):
            return [row] if command == "onehost" else [cluster]

        args = SimpleNamespace(only_node=name, approved_record=None)
        with (
            patch.object(register, "approval", return_value={"fingerprint": "fixture"}),
            patch.object(register, "peer_address", return_value=address),
            patch.object(register, "scanned_key", return_value=PUBLIC_KEY),
            patch.object(register, "pool", side_effect=pool),
            patch.object(register, "verified", return_value=True),
            patch.object(register, "native_policy"),
            patch.object(register, "native_ready") as ready,
            patch.object(register, "run") as run,
        ):
            with self.assertRaisesRegex(
                register.Refused, "existing-host-driver-differs"
            ):
                register.reconcile(args)
            row.update(IM_MAD="lxc", VM_MAD="lxc", STATE=1)
            self.assertEqual(register.reconcile(args), 1)
            row["STATE"] = 2
            self.assertEqual(register.reconcile(args), 0)
            self.assertEqual(ready.call_count, 2)
            run.assert_not_called()

    def test_requires_explicit_node(self):
        with patch("sys.argv", ["register"]), patch.object(register, "run") as run:
            with self.assertRaises(SystemExit):
                register.main()
            run.assert_not_called()

    def test_lxcfs_activation_and_read_only_verification(self):
        root = Path(__file__).resolve().parents[1]
        firstboot = (root / "scripts/firstboot-node.sh").read_text()
        verifier = (root / "scripts/verify-node.sh").read_text()
        self.assertLess(
            firstboot.index("ensure_lxcfs\nfi"), firstboot.index("# --- Tailscale")
        )
        for script, name in ((firstboot, "ensure_lxcfs"), (verifier, "lxcfs_ready")):
            function = (
                name
                + "() {"
                + script.split(name + "() {", 1)[1].split("\n}", 1)[0]
                + "\n}"
            )
            for scenario, expected in (
                ("ready", 0),
                ("delayed", 0 if name == "ensure_lxcfs" else 1),
                ("inactive", 1),
                ("wrong-mount", 1),
                ("unreadable", 1),
            ):
                with self.subTest(function=name, scenario=scenario):
                    mocks = r"""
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
"""
                    result = subprocess.run(
                        [
                            "bash",
                            "-euo",
                            "pipefail",
                            "-c",
                            mocks + "\n" + function + "\n" + name,
                        ],
                        env={**os.environ, "scenario": scenario},
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, expected, result.stderr)


if __name__ == "__main__":
    unittest.main()
