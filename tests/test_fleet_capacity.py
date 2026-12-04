import copy
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts/fleet-capacity.py"
SPEC = importlib.util.spec_from_file_location("fleet_capacity", SCRIPT)
fleet = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fleet)


def host(**overrides):
    row = {
        "ID": "7", "NAME": "fixture-host", "STATE": "2",
        "LAST_MON_TIME": "990", "VM_MAD": "kvm", "CLUSTER_ID": "100",
        "HOST_SHARE": {
            "TOTAL_CPU": "800", "TOTAL_MEM": "8388608",
            "MAX_CPU": "800", "CPU_USAGE": "300",
            "MAX_MEM": "8388608", "MEM_USAGE": "2097152",
            "FREE_CPU": "799", "FREE_MEM": "8000000",
        },
    }
    row.update(overrides)
    return row


def pool(rows):
    return {"HOST_POOL": {"HOST": rows}}


class TestCapacity(unittest.TestCase):
    def test_allocated_not_idle_capacity_and_singleton(self):
        result = fleet.snapshot(pool(host()), 1000, 60)
        row = result["hosts"][0]
        self.assertEqual(row["cpu_unallocated_percent"], 500)
        self.assertEqual(row["memory_unallocated_kib"], 6291456)
        self.assertTrue(row["fresh"])
        self.assertEqual(row["vm_driver"], "kvm")
        self.assertEqual(row["cluster_id"], 100)

    def test_nested_lxc_and_other_drivers_cannot_offer_runner_vm_capacity(self):
        rows = [host(), host(ID=8, NAME="nested-lxc", VM_MAD="lxc"),
                host(ID=9, NAME="other-driver", VM_MAD="nico")]
        result = fleet.snapshot(pool(rows), 1000, 60)["hosts"]
        self.assertEqual(result[0]["cpu_unallocated_percent"], 500)
        for row in result[1:]:
            self.assertTrue(row["fresh"])
            self.assertIsNone(row["cpu_unallocated_percent"])
            self.assertIsNone(row["memory_unallocated_kib"])
            self.assertEqual(row["cpu_allocated_percent"], 300)
            self.assertIsNone(row["cpu_nonovercommitted_unallocated_percent"])
            self.assertIsNone(row["memory_nonovercommitted_unallocated_kib"])

    def test_missing_or_malformed_driver_and_cluster_refused(self):
        for key in ("VM_MAD", "CLUSTER_ID"):
            row = host()
            del row[key]
            with self.assertRaises(KeyError):
                fleet.snapshot(pool(row), 1000, 60)
        for row in (host(VM_MAD=None), host(VM_MAD=" kvm"),
                    host(VM_MAD=""), host(CLUSTER_ID=True)):
            with self.assertRaises(ValueError):
                fleet.snapshot(pool(row), 1000, 60)

    def test_stale_future_disabled_and_initialising(self):
        for row in (host(STATE="4"), host(STATE="0"),
                    host(LAST_MON_TIME="900"), host(LAST_MON_TIME="1001"),
                    host(LAST_MON_TIME="0")):
            with self.subTest(row=row):
                result = fleet.snapshot(pool(row), 1000, 60)["hosts"][0]
                self.assertIsNone(result["cpu_unallocated_percent"])
                self.assertIsNone(result["memory_unallocated_kib"])

    def test_overallocated_clamps_and_preserves_usage(self):
        row = host()
        row["HOST_SHARE"]["CPU_USAGE"] = "900"
        row["HOST_SHARE"]["MEM_USAGE"] = "9000000"
        result = fleet.snapshot(pool(row), 1000, 60)["hosts"][0]
        self.assertEqual(result["cpu_unallocated_percent"], 0)
        self.assertEqual(result["memory_unallocated_kib"], 0)
        self.assertEqual(result["cpu_allocated_percent"], 900)

    def test_reservations_and_overcommit_keep_distinct_ceilings(self):
        row = host()
        row["HOST_SHARE"].update(MAX_CPU="1200", MAX_MEM="16777216")
        result = fleet.snapshot(pool(row), 1000, 60)["hosts"][0]
        self.assertEqual(result["cpu_total_percent"], 800)
        self.assertEqual(result["memory_total_kib"], 8388608)
        self.assertEqual(result["cpu_unallocated_percent"], 900)
        self.assertEqual(result["memory_unallocated_kib"], 14680064)
        self.assertEqual(result["cpu_nonovercommitted_unallocated_percent"], 500)
        self.assertEqual(result["memory_nonovercommitted_unallocated_kib"], 6291456)
        row["HOST_SHARE"].update(MAX_CPU="400", MAX_MEM="4194304")
        result = fleet.snapshot(pool(row), 1000, 60)["hosts"][0]
        self.assertEqual(result["cpu_nonovercommitted_unallocated_percent"], 100)
        self.assertEqual(result["memory_nonovercommitted_unallocated_kib"], 2097152)

    def test_missing_or_zero_raw_total_cannot_offer_capacity(self):
        for field in ("TOTAL_CPU", "TOTAL_MEM"):
            row = host()
            del row["HOST_SHARE"][field]
            with self.assertRaises(KeyError):
                fleet.snapshot(pool(row), 1000, 60)
            row["HOST_SHARE"][field] = "0"
            result = fleet.snapshot(pool(row), 1000, 60)["hosts"][0]
            self.assertIsNone(result["cpu_unallocated_percent"])
            self.assertIsNone(result["memory_unallocated_kib"])
            self.assertIsNone(result["cpu_nonovercommitted_unallocated_percent"])
            self.assertIsNone(result["memory_nonovercommitted_unallocated_kib"])

    def test_empty_and_ordered_pool(self):
        self.assertEqual(fleet.snapshot({"HOST_POOL": None}, 1000, 60)["hosts"], [])
        rows = [host(), host(ID=1, NAME="other")]
        result = fleet.snapshot(pool(rows), 1000, 60)
        self.assertEqual([row["host_id"] for row in result["hosts"]], [1, 7])

    def test_duplicate_identity_or_bad_number_refused(self):
        for rows in ([host(), host(NAME="other")],
                     [host(), host(ID=8)], [host(STATE=True)]):
            with self.assertRaises(ValueError):
                fleet.snapshot(pool(rows), 1000, 60)
        row = copy.deepcopy(host())
        del row["HOST_SHARE"]["MEM_USAGE"]
        with self.assertRaises(KeyError):
            fleet.snapshot(pool(row), 1000, 60)

    def test_cli_refuses_duplicate_keys_without_output(self):
        run = subprocess.run(
            [sys.executable, str(SCRIPT), "--max-age", "60"],
            input='{"HOST_POOL": null, "HOST_POOL": null}',
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, "")

    def query_fixture(self, program, *args):
        with tempfile.TemporaryDirectory() as directory:
            command = pathlib.Path(directory) / "onehost"
            if program is not None:
                command.write_text(
                    "#!" + sys.executable + "\n"
                    "import sys, time\n"
                    "assert sys.argv[1:] == ['list', '--json']\n" + program,
                    encoding="utf-8",
                )
                command.chmod(0o700)
            return subprocess.run(
                [sys.executable, str(SCRIPT), "--max-age", "60", "--query", *args],
                env={**os.environ, "PATH": directory}, input="", text=True,
                capture_output=True, timeout=10, check=False,
            )

    def test_query_success_only_emits_projection(self):
        raw = json.dumps(pool(host(LAST_MON_TIME=str(int(time.time())),
                                   TEMPLATE={"PRIVATE": "fixture-sensitive"})))
        result = self.query_fixture("print(" + repr(raw) + ")")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["hosts"][0]["cpu_unallocated_percent"], 500)
        self.assertNotIn("fixture-sensitive", result.stdout)

    def test_query_failure_discards_even_valid_json(self):
        result = self.query_fixture(
            "print('{\"HOST_POOL\": null}')\n"
            "print('fixture-sensitive', file=sys.stderr)\n"
            "sys.exit(3)"
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("fixture-sensitive", result.stderr)

    def test_query_timeout_missing_cli_and_invalid_json(self):
        for program in (None, "time.sleep(30)", "print('not json')"):
            with self.subTest(program=program):
                result = self.query_fixture(program, "--timeout", "1")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
