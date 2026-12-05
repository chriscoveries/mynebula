import copy
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts/runner-vm-handoff.py"
SPEC = importlib.util.spec_from_file_location("runner_vm_handoff", SCRIPT)
handoff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(handoff)
ARGS = ["--vm-id", "8", "--guest", "ci-guest", "--host-id", "5",
        "--host", "fixture-host", "--min-vcpus", "4", "--min-memory-mib", "8192"]


def fixture():
    return {"VM": {"ID": "8", "NAME": "ci-guest", "STATE": "3", "LCM_STATE": "3",
                   "TEMPLATE": {"VCPU": "6", "MEMORY": "16384", "CPU": "2",
                                "CONTEXT": {"PRIVATE": "fixture-sensitive"}},
                   "HISTORY_RECORDS": {"HISTORY": {
                       "OID": "8", "SEQ": "0", "HID": "5", "HOSTNAME": "fixture-host",
                       "VM_MAD": "kvm", "ETIME": "0"}}}}


def project(data):
    return handoff.project(data, 8, "ci-guest", 5, "fixture-host", 4, 8192)


class TestRunnerVMHandoff(unittest.TestCase):
    def test_projection_distinguishes_vcpu_from_scheduler_cpu(self):
        result = project(fixture())
        self.assertEqual(result["configured_vcpus"], 6)
        self.assertEqual(result["configured_memory_mib"], 16384)
        self.assertEqual(result["history_seq"], 0)
        self.assertNotIn("fixture-sensitive", json.dumps(result))

    def test_latest_placement_after_migration(self):
        data = fixture()
        current = data["VM"]["HISTORY_RECORDS"]["HISTORY"]
        previous = dict(current, HID="4", HOSTNAME="old-host", ETIME="123")
        data["VM"]["HISTORY_RECORDS"]["HISTORY"] = [previous, dict(current, SEQ="1")]
        self.assertEqual(project(data)["history_seq"], 1)
        data["VM"]["HISTORY_RECORDS"]["HISTORY"].reverse()
        with self.assertRaises(ValueError):
            project(data)

    def test_refuses_conflicting_previous_history(self):
        for changes in ({"OID": "9"}, {"ETIME": "0"}, {"ETIME": True}):
            with self.subTest(changes=changes):
                data = fixture()
                current = data["VM"]["HISTORY_RECORDS"]["HISTORY"]
                previous = dict(current, HID="4", HOSTNAME="old-host", ETIME="123")
                previous.update(changes)
                data["VM"]["HISTORY_RECORDS"]["HISTORY"] = [
                    previous, dict(current, SEQ="1")]
                with self.assertRaises(ValueError):
                    project(data)

    def test_query_timeout_discards_even_valid_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / "onevm"
            fake.write_text("#!" + sys.executable + "\nimport sys, time\n"
                            "print(" + repr(json.dumps(fixture())) + ", flush=True)\n"
                            "print('fixture-sensitive', file=sys.stderr, flush=True)\n"
                            "time.sleep(30)\n")
            fake.chmod(0o700)
            run = subprocess.run([sys.executable, str(SCRIPT), *ARGS,
                                  "--query", "--timeout", "1"],
                                 env={**os.environ, "PATH": directory},
                                 text=True, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout, "")
            self.assertNotIn("fixture-sensitive", run.stderr)

    def test_refuses_wrong_vm_or_nonrunning_state(self):
        for key, value in (("ID", "9"), ("NAME", "wrong"), ("STATE", "4"),
                           ("LCM_STATE", "4"), ("ID", True)):
            with self.subTest(key=key, value=value):
                data = fixture()
                data["VM"][key] = value
                with self.assertRaises(ValueError):
                    project(data)

    def test_refuses_wrong_or_closed_placement(self):
        for key, value in (("OID", "9"), ("HID", "6"), ("HOSTNAME", "wrong"),
                           ("VM_MAD", "lxc"), ("ETIME", "1")):
            with self.subTest(key=key):
                data = fixture()
                data["VM"]["HISTORY_RECORDS"]["HISTORY"][key] = value
                with self.assertRaises(ValueError):
                    project(data)
        data = fixture()
        history = data["VM"]["HISTORY_RECORDS"]["HISTORY"]
        data["VM"]["HISTORY_RECORDS"]["HISTORY"] = [history, copy.deepcopy(history)]
        with self.assertRaises(ValueError):
            project(data)

    def test_refuses_insufficient_or_ambiguous_resource_floor(self):
        for key, value in (("VCPU", "3"), ("MEMORY", "8191"),
                           ("VCPU", True), ("MEMORY", "8G")):
            with self.subTest(key=key, value=value):
                data = fixture()
                data["VM"]["TEMPLATE"][key] = value
                with self.assertRaises(ValueError):
                    project(data)
        data = fixture()
        del data["VM"]["TEMPLATE"]["VCPU"]
        with self.assertRaises(KeyError):
            project(data)

    def test_offline_receipt_has_no_freshness_claim(self):
        run = subprocess.run([sys.executable, str(SCRIPT), *ARGS],
                             input=json.dumps(fixture()), text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIsNone(json.loads(run.stdout)["query_completed_at_unix"])
        run = subprocess.run([sys.executable, str(SCRIPT), *ARGS],
                             input='{"VM": {}, "VM": {}}', text=True, capture_output=True)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, "")

    def test_native_query_waits_for_success_and_suppresses_private_data(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / "onevm"
            for exit_code in (0, 1):
                fake.write_text("#!" + sys.executable + "\nimport sys\n"
                                "assert sys.argv[1:] == ['show', '8', '--json']\n"
                                "print(" + repr(json.dumps(fixture())) + ")\n"
                                "print('fixture-sensitive', file=sys.stderr)\n"
                                "sys.exit(" + str(exit_code) + ")\n")
                fake.chmod(0o700)
                run = subprocess.run([sys.executable, str(SCRIPT), *ARGS, "--query"],
                                     env={**os.environ, "PATH": directory},
                                     text=True, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, exit_code)
                self.assertNotIn("fixture-sensitive", run.stdout + run.stderr)
                if exit_code:
                    self.assertEqual(run.stdout, "")
                else:
                    self.assertIsInstance(json.loads(run.stdout)["query_completed_at_unix"], int)
