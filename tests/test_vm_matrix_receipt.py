"""Schema-only receipt tests; sentinel values here are not VM evidence."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "validate-vm-matrix-receipt.py"
)
spec = importlib.util.spec_from_file_location("matrix_receipt", SCRIPT)
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)
EXPECTED = ("c" * 40, "a" * 64, "b" * 64)


def common():
    # Schema sentinels only. No installer artifact or disposable VM is represented.
    return {
        "schema_version": 1,
        "source_sha": EXPECTED[0],
        "artifact_zip_sha256": EXPECTED[1],
        "iso_sha256": EXPECTED[2],
        "boot_modes": ["uefi", "bios"],
    }


def plan():
    return {
        **common(),
        "device_labels": ["device-a", "device-b"],
        "cases": list(matrix.PLAN_CASES),
    }


def receipt():
    evidence = {
        **common(),
        "devices": [
            {
                "label": "device-a",
                "identity_label": "identity-a",
                "console_key_label": "key-a",
                "state": "pending",
                "pending_at": "2026-12-06T10:00:00Z",
            },
            {
                "label": "device-b",
                "identity_label": "identity-b",
                "console_key_label": "key-b",
                "state": "pending",
                "pending_at": "2026-12-06T10:01:00Z",
            },
        ],
        "outcomes": {},
        "deauthorization": {
            "result": "pass",
            "device_label": "device-a",
            "probe_method": "pinned-ssh",
            "deauthorized_at": "2026-12-06T10:20:00Z",
            "unreachable_at": "2026-12-06T10:20:07Z",
            "seconds": 7,
        },
    }
    no_write = {
        "result": "pass",
        "observed_at": "2026-12-06T10:02:00Z",
        "disk_mutated": False,
        "frontend_mutated": False,
        "frontend_registration_count": 0,
    }
    for case in matrix.PLAN_CASES:
        evidence["outcomes"][case] = dict(no_write)
    evidence["outcomes"]["pending-data-plane-unreachable"].update(
        probe_device_label="device-a",
        probe_identity_label="identity-a",
        peer_identity_matched=True,
        route_interface="tailscale0",
        tcp_connected=False,
        ssh_handshake_started=False,
        failure_class="network-unreachable",
    )
    evidence["outcomes"]["pending-absent-approval-refused"].update(
        device_label="device-a",
        approval_record_present=False,
        refusal_stage="before-opennebula",
    )
    evidence["outcomes"]["peer-supplied-key-refused"].update(
        device_label="device-a",
        peer_key_present=True,
        approval_record_present=False,
        refusal_stage="before-opennebula",
    )
    evidence["outcomes"]["wrong-fingerprint-refused"]["fingerprint_matched"] = False
    evidence["outcomes"]["revoked-key-refused"].update(
        reusable_key_revoked=True,
        join_attempted=True,
        join_succeeded=False,
    )
    evidence["outcomes"]["reboot-same-identity"].update(
        before_device="device-a",
        after_device="device-a",
        before_identity="identity-a",
        after_identity="identity-a",
        before_console_key="key-a",
        after_console_key="key-a",
        stale_approval_reused=False,
    )
    evidence["outcomes"]["reboot-lxcfs-readiness-recovered"].update(
        frontend_mutated=True,
        frontend_registration_count=1,
        device_label="device-a",
        identity_label="identity-a",
        console_key_label="key-a",
        pinned_ssh_reachable=True,
        pinned_ssh_route_interface="tailscale0",
        pinned_ssh_host_key_matched=True,
        prior_report_present=True,
        approval_record_present=True,
        prior_boot_label="boot-a",
        current_boot_label="boot-b",
        live_lxcfs_ready_before=False,
        refusal_code_before="pinned-node-not-ready",
        frontend_mutated_before_ready=False,
        frontend_registration_count_before_ready=0,
        live_lxcfs_ready_after=True,
        frontend_mutated_after_ready=True,
        frontend_registration_count_after_ready=1,
    )
    evidence["outcomes"]["ssh-policy-diff-guard"].update(
        pinned_probe_reachable=True,
        probe_identity_matched=True,
        probe_identity_label="identity-a",
        probe_route_interface="tailscale0",
        pinned_host_key_matched=True,
        refusal_code="opennebula-ssh-policy-differs",
        host_unchanged=True,
        cluster_unchanged=True,
        durable_pin_unchanged=True,
        policy_restored=True,
        native_monitoring_recovered=True,
        native_monitoring_endpoint_approved=True,
    )
    evidence["outcomes"]["replay-refused"]["stale_approval_reused"] = False
    evidence["outcomes"]["approved-only-success"] = {
        "result": "pass",
        "observed_at": "2026-12-06T10:10:00Z",
        "disk_mutated": True,
        "frontend_mutated": True,
        "frontend_registration_count": 1,
        "local_confirmation": True,
        "fresh_tailnet_handshake": True,
        "approver_fingerprint_matched": True,
        "reconciliation_attempts": 2,
        "probe_device_label": "device-a",
        "probe_identity_label": "identity-a",
        "post_approval_probe_reachable": True,
        "route_interface": "tailscale0",
        "peer_identity_matched": True,
        "pinned_host_key_matched": True,
    }
    evidence["outcomes"]["declined-disk-unchanged"]["observed_at"] = (
        "2026-12-06T10:11:00Z"
    )
    return evidence


class TestVmMatrixReceipt(unittest.TestCase):
    def test_dry_run_plan_lists_required_cases_without_running_them(self):
        self.assertEqual(matrix.validate_plan(plan(), *EXPECTED), matrix.PLAN_CASES)

    def test_plan_and_receipt_are_bound_to_independent_artifact_digests(self):
        value = plan()
        value["iso_sha256"] = "d" * 64
        with self.assertRaisesRegex(matrix.InvalidEvidence, "ISO SHA-256 differs"):
            matrix.validate_plan(value, *EXPECTED)

    def test_redacted_receipt_shape(self):
        self.assertEqual(
            matrix.validate_receipt(receipt(), *EXPECTED), len(matrix.PLAN_CASES)
        )

    def test_unapproved_cases_cannot_mutate_disk_or_frontend(self):
        for case in (
            "pending-data-plane-unreachable",
            "pending-absent-approval-refused",
            "peer-supplied-key-refused",
            "wrong-fingerprint-refused",
            "replay-refused",
            "reboot-same-identity",
            "revoked-key-refused",
            "declined-disk-unchanged",
        ):
            with self.subTest(case=case):
                for field in ("disk_mutated", "frontend_mutated"):
                    with self.subTest(field=field):
                        evidence = receipt()
                        evidence["outcomes"][case][field] = True
                        with self.assertRaises(matrix.InvalidEvidence):
                            matrix.validate_receipt(evidence, *EXPECTED)

    def test_approved_success_requires_both_independent_approvals(self):
        for field in (
            "local_confirmation",
            "fresh_tailnet_handshake",
            "approver_fingerprint_matched",
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["approved-only-success"][field] = False
                with self.assertRaises(matrix.InvalidEvidence):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_reboot_must_keep_device_and_identity(self):
        evidence = receipt()
        evidence["outcomes"]["reboot-same-identity"]["after_identity"] = "identity-b"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "same identity"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_approved_retry_must_not_create_duplicate_frontend_registrations(self):
        evidence = receipt()
        evidence["outcomes"]["approved-only-success"]["frontend_registration_count"] = 2
        with self.assertRaisesRegex(matrix.InvalidEvidence, "registration count"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_replay_must_not_reuse_stale_approval(self):
        evidence = receipt()
        evidence["outcomes"]["replay-refused"]["stale_approval_reused"] = True
        with self.assertRaisesRegex(matrix.InvalidEvidence, "stale approval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_pending_probe_must_be_network_failure_not_host_key_or_probe_failure(self):
        evidence = receipt()
        row = evidence["outcomes"]["pending-data-plane-unreachable"]
        row["tcp_connected"] = True
        row["failure_class"] = "host-key-mismatch"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "data-plane isolation"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_missing_approval_must_refuse_before_frontend_mutation(self):
        evidence = receipt()
        row = evidence["outcomes"]["pending-absent-approval-refused"]
        row["approval_record_present"] = True
        with self.assertRaisesRegex(matrix.InvalidEvidence, "missing approval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_post_approval_probe_is_positive_control_for_same_pending_device(self):
        evidence = receipt()
        evidence["outcomes"]["approved-only-success"]["probe_device_label"] = "device-b"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "positive control"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_ssh_policy_guard_requires_identity_pinned_probe_and_restored_approved_endpoint(
        self,
    ):
        for field, value in (
            ("pinned_probe_reachable", False),
            ("pinned_host_key_matched", False),
            ("host_unchanged", False),
            ("cluster_unchanged", False),
            ("durable_pin_unchanged", False),
            ("policy_restored", False),
            ("native_monitoring_recovered", False),
            ("native_monitoring_endpoint_approved", False),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["ssh-policy-diff-guard"][field] = value
                with self.assertRaises(matrix.InvalidEvidence):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_lxcfs_recovery_requires_a_new_boot_and_no_write_before_readiness(self):
        for field, value in (
            ("current_boot_label", "boot-a"),
            ("pinned_ssh_host_key_matched", False),
            ("frontend_mutated_before_ready", True),
            ("frontend_registration_count_before_ready", 1),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["reboot-lxcfs-readiness-recovered"][field] = value
                with self.assertRaises(matrix.InvalidEvidence):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_wrong_fingerprint_and_revoked_key_must_fail_closed(self):
        evidence = receipt()
        evidence["outcomes"]["wrong-fingerprint-refused"]["fingerprint_matched"] = True
        with self.assertRaisesRegex(matrix.InvalidEvidence, "wrong fingerprint"):
            matrix.validate_receipt(evidence, *EXPECTED)
        evidence = receipt()
        evidence["outcomes"]["revoked-key-refused"]["join_succeeded"] = True
        with self.assertRaisesRegex(matrix.InvalidEvidence, "revoked key"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_deauthorization_interval_must_match_timestamps(self):
        evidence = receipt()
        evidence["deauthorization"]["seconds"] = 8
        with self.assertRaisesRegex(matrix.InvalidEvidence, "interval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_unknown_fields_are_refused_instead_of_publishing_machine_details(self):
        evidence = receipt()
        evidence["device_address"] = "unexpected"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "unexpected field"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_duplicate_json_fields_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            with self.assertRaisesRegex(matrix.InvalidEvidence, "duplicate JSON"):
                matrix._load(path)


if __name__ == "__main__":
    unittest.main()
