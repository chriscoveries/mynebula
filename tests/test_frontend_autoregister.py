"""Fixture-only tests: no SSH, Tailscale or OpenNebula calls."""
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "frontend", Path(__file__).resolve().parents[1] / "scripts/frontend-autoregister.py"
)
frontend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(frontend)

HOST = "nebula-0123456789ab"
DNS = HOST + ".example.ts.net"


class FrontendProof(unittest.TestCase):
    def invoke(self, state, new=False, verified=True, online=True):
        peer = {"HostName": HOST, "DNSName": DNS + ".", "Online": online,
                "OS": "linux", "Tags": [frontend.TAG]}
        host = {"NAME": DNS, "CLUSTER_ID": "7", "STATE": state}
        cluster = {"NAME": HOST, "ID": "7"}
        rows = [] if new else [host]
        mutations = []

        def run(cmd, **kwargs):
            if cmd == ["tailscale", "status", "--json"]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"Peer": {"fixture": peer}}), "")
            if cmd[:2] == ["onehost", "create"]:
                mutations.append(cmd)
                rows.append(host)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            self.fail("unexpected command: " + repr(cmd))

        def pool(command, object_type):
            return list(rows) if command == "onehost" else [cluster]

        with patch.object(frontend, "run", side_effect=run), \
             patch.object(frontend, "pool", side_effect=pool), \
             patch.object(frontend, "verified", return_value=verified), \
             patch("sys.argv", ["frontend-autoregister.py", "--only-node", HOST]):
            code = frontend.main()
        return code, len(mutations)

    def test_existing_monitored_host_proves_without_mutation(self):
        for state in ("2", 2):
            with self.subTest(state=state):
                self.assertEqual(self.invoke(state), (0, 0))

    def test_existing_nonmonitored_host_never_proves(self):
        for state in (0, 1, 3, 4, 5, 6, 7, 8, None, "unknown"):
            with self.subTest(state=state):
                self.assertEqual(self.invoke(state), (1, 0))

    def test_creation_is_not_monitoring_proof(self):
        self.assertEqual(self.invoke("0", new=True), (1, 1))
        self.assertEqual(self.invoke("2", new=True), (0, 1))

    def test_pending_or_offline_never_proves(self):
        self.assertEqual(self.invoke("2", verified=False), (1, 0))
        self.assertEqual(self.invoke("2", online=False), (1, 0))
        self.assertEqual(self.invoke("0", new=True, verified=False), (1, 0))


if __name__ == "__main__":
    unittest.main()
