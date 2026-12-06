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
        "device_boot_modes": [
            {"device_label": "device-a", "boot_mode": "uefi"},
            {"device_label": "device-b", "boot_mode": "bios"},
        ],
        "cases": list(matrix.PLAN_CASES),
    }


def receipt():
    evidence = {
        **common(),
        "create_count_scope": "per-case-deltas-summed-across-matrix",
        "create_count_semantics": "successful-create-events-including-teardown-removals",
        "host_create_count_total": 1,
        "cluster_create_count_total": 1,
        "approval_record_created_at": "2026-12-06T10:07:00Z",
        "devices": [
            {
                "label": "device-a",
                "identity_label": "identity-a",
                "console_key_label": "key-a",
                "initial_join_attempted": True,
                "initial_join_seed_key_label": "seedkey-a",
                "endpoint_label": "endpoint-a",
                "boot_mode": "uefi",
                "state": "pending",
                "pending_at": "2026-12-06T10:00:00Z",
            },
            {
                "label": "device-b",
                "identity_label": "identity-b",
                "console_key_label": "key-b",
                "initial_join_attempted": True,
                "initial_join_seed_key_label": "seedkey-a",
                "endpoint_label": "endpoint-b",
                "boot_mode": "bios",
                "state": "pending",
                "pending_at": "2026-12-06T10:01:00Z",
            },
        ],
        "outcomes": {},
        "deauthorization": {
            "result": "pass",
            "device_label": "device-a",
            "identity_label": "identity-a",
            "endpoint_label": "endpoint-a",
            "probe_method": "pinned-ssh",
            "prior_approval_record_present": True,
            "previously_reachable": True,
            "failure_class": "network-unreachable",
            "tcp_connected": False,
            "ssh_handshake_started": False,
            "frontend_mutated": False,
            "host_create_count": 0,
            "cluster_create_count": 0,
            "deauthorized_at": "2026-12-06T10:20:00Z",
            "unreachable_at": "2026-12-06T10:20:07Z",
            "seconds": 7,
        },
        "device_end_states": [
            {
                "device_label": "device-a",
                "identity_label": "identity-a",
                "endpoint_label": "endpoint-a",
                "approval_record_present": True,
                "pinned_probe_reachable": False,
                "host_present_after_teardown": False,
                "host_create_count": 1,
                "cluster_create_count": 1,
                "observed_at": "2026-12-06T10:20:09Z",
            },
            {
                "device_label": "device-b",
                "identity_label": "identity-b",
                "endpoint_label": "endpoint-b",
                "approval_record_present": False,
                "pinned_probe_reachable": False,
                "host_present_after_teardown": False,
                "host_create_count": 0,
                "cluster_create_count": 0,
                "observed_at": "2026-12-06T10:20:10Z",
            },
        ],
    }
    no_write = {
        "result": "pass",
        "device_label": "device-a",
        "endpoint_label": "endpoint-a",
        "observed_at": "2026-12-06T10:02:00Z",
        "disk_mutated": False,
        "frontend_mutated": False,
        "host_create_count": 0,
        "cluster_create_count": 0,
        "boot_modes_run": ["uefi"],
    }
    for case in matrix.PLAN_CASES:
        evidence["outcomes"][case] = dict(no_write)
    evidence["outcomes"]["pending-data-plane-unreachable"].update(
        probe_device_label="device-a",
        probe_identity_label="identity-a",
        tailnet_peer_present=False,
        operator_endpoint_used=True,
        operator_identity_matched=True,
        route_interface="tailscale0",
        tcp_connected=False,
        ssh_handshake_started=False,
        failure_class="network-unreachable",
    )
    evidence["outcomes"]["pending-absent-approval-refused"].update(
        observed_at="2026-12-06T10:03:00Z",
        attempted=True,
        approval_record_present=False,
        refusal_stage="before-opennebula",
    )
    evidence["outcomes"]["peer-supplied-key-refused"].update(
        observed_at="2026-12-06T10:04:00Z",
        attempted=True,
        peer_key_present=True,
        approval_record_present=False,
        refusal_stage="before-opennebula",
    )
    evidence["outcomes"]["wrong-fingerprint-refused"].update(
        observed_at="2026-12-06T10:04:30Z",
        attempted=True,
        temporary_record_present=True,
        fingerprint_matched=False,
        failure_class="host-key-mismatch",
    )
    evidence["outcomes"]["revoked-key-refused"].update(
        observed_at="2026-12-06T10:20:08Z",
        seed_key_label="seedkey-a",
        fresh_device_state=True,
        tailnet_peer_present_before_join=False,
        reusable_key_revoked=True,
        join_attempted=True,
        join_succeeded=False,
    )
    evidence["outcomes"]["reboot-same-identity"].update(
        observed_at="2026-12-06T10:06:00Z",
        before_device="device-a",
        after_device="device-a",
        before_identity="identity-a",
        after_identity="identity-a",
        before_boot_label="boot-a",
        after_boot_label="boot-b",
        before_console_key="key-a",
        after_console_key="key-a",
        before_state="pending",
        after_state="pending",
        attempted=True,
        approval_record_present=False,
        stale_approval_present=False,
        stale_approval_reused=False,
    )
    evidence["outcomes"]["reboot-lxcfs-readiness-recovered"].update(
        observed_at="2026-12-06T10:09:00Z",
        boot_modes_run=["uefi"],
        identity_label="identity-a",
        console_key_label="key-a",
        pinned_ssh_reachable=True,
        pinned_ssh_route_interface="tailscale0",
        pinned_ssh_host_key_matched=True,
        prior_report_present=True,
        prior_report_label="report-a",
        approval_record_present=True,
        prior_boot_label="boot-a",
        current_boot_label="boot-b",
        live_lxcfs_ready_before=False,
        refusal_code_before="pinned-node-not-ready",
        frontend_mutated_before_ready=False,
        host_create_count_before_ready=0,
        cluster_create_count_before_ready=0,
        live_lxcfs_ready_after=True,
        frontend_mutated_after_ready=False,
        host_create_count_after_ready=0,
        cluster_create_count_after_ready=0,
        healthy_recovery_probe=True,
        recovery_probe_read_only=True,
        host_write_ledger_empty=True,
        cluster_write_ledger_empty=True,
    )
    evidence["outcomes"]["ssh-policy-diff-guard"].update(
        observed_at="2026-12-06T10:08:00Z",
        approval_record_present=True,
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
    evidence["outcomes"]["ssh-hostkey-mismatch-guard"].update(
        observed_at="2026-12-06T10:08:30Z",
        attempted=True,
        approval_record_present=True,
        same_approved_address=True,
        expected_host_key_label="key-a",
        observed_host_key_label="key-b",
        monitor_on_before=False,
        wrong_key_rejected=True,
        correct_key_restored=True,
        monitor_on_after=True,
        approved_monitor_endpoint_used=True,
        host_unchanged=True,
        cluster_unchanged=True,
        durable_pin_unchanged=True,
    )
    evidence["outcomes"]["replay-refused"].update(
        observed_at="2026-12-06T10:12:00Z",
        attempted=True,
        stale_approval_present=True,
        stale_approval_reused=False,
    )
    evidence["outcomes"]["approved-only-success"] = {
        "result": "pass",
        "device_label": "device-a",
        "endpoint_label": "endpoint-a",
        "observed_at": "2026-12-06T10:10:00Z",
        "disk_mutated": True,
        "frontend_mutated": True,
        "host_create_count": 1,
        "cluster_create_count": 1,
        "boot_modes_run": ["uefi"],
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
        "pinned_host_key_label": "key-a",
        "approval_record_present": True,
        "control_device_label": "device-b",
        "control_identity_label": "identity-b",
        "control_endpoint_label": "endpoint-b",
        "control_approval_record_present": False,
        "control_probe_method": "pinned-ssh",
        "control_route_interface": "tailscale0",
        "control_tailnet_peer_present": False,
        "control_operator_endpoint_used": True,
        "control_operator_identity_matched": True,
        "control_tcp_connected": False,
        "control_ssh_handshake_started": False,
        "control_failure_class": "network-unreachable",
        "control_host_create_count": 0,
        "control_cluster_create_count": 0,
    }
    evidence["outcomes"]["default-boot-preserves-existing-os"].update(
        device_label="device-b",
        endpoint_label="endpoint-b",
        boot_modes_run=["bios"],
        observed_at="2026-12-06T10:07:00Z",
        default_boot_selected=True,
        existing_os_booted=True,
        installer_not_started=True,
    )
    evidence["outcomes"]["blank-seed-refused-before-storage"].update(
        device_label="device-b",
        endpoint_label="endpoint-b",
        boot_modes_run=["bios"],
        observed_at="2026-12-06T10:07:30Z",
        private_seed_present=False,
        installer_aborted=True,
        storage_selection_started=False,
    )
    evidence["outcomes"]["declined-disk-unchanged"].update(
        device_label="device-b",
        endpoint_label="endpoint-b",
        boot_modes_run=["bios"],
        observed_at="2026-12-06T10:07:00Z",
        attempted=True,
        declined=True,
        disk_readback_before_sha256="f" * 64,
        disk_readback_after_sha256="f" * 64,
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

    def test_plan_requires_both_boot_modes_tied_to_distinct_devices(self):
        value = plan()
        value["device_boot_modes"][1]["boot_mode"] = "uefi"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "distinct device"):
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
            "ssh-hostkey-mismatch-guard",
            "replay-refused",
            "reboot-same-identity",
            "revoked-key-refused",
            "declined-disk-unchanged",
            "default-boot-preserves-existing-os",
            "blank-seed-refused-before-storage",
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

    def test_reboot_nested_identity_must_be_device_a_not_a_coherent_device_b_pair(self):
        evidence = receipt()
        row = evidence["outcomes"]["reboot-same-identity"]
        row.update(
            before_device="device-b",
            after_device="device-b",
            before_identity="identity-b",
            after_identity="identity-b",
            before_console_key="key-b",
            after_console_key="key-b",
        )
        with self.assertRaisesRegex(matrix.InvalidEvidence, "same identity"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_pending_reboot_requires_pending_state_and_no_approval_record(self):
        for field, value in (
            ("before_state", "approved"),
            ("after_state", "approved"),
            ("approval_record_present", True),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["reboot-same-identity"][field] = value
                with self.assertRaisesRegex(matrix.InvalidEvidence, "same identity"):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_pending_reboot_must_precede_approval_record_creation(self):
        evidence = receipt()
        evidence["outcomes"]["reboot-same-identity"]["observed_at"] = (
            "2026-12-06T10:07:01Z"
        )
        with self.assertRaisesRegex(matrix.InvalidEvidence, "pending, approval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_approved_retry_must_not_create_duplicate_frontend_registrations(self):
        evidence = receipt()
        evidence["outcomes"]["approved-only-success"]["host_create_count"] = 2
        with self.assertRaisesRegex(matrix.InvalidEvidence, "host-create count"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_approved_create_is_bound_to_the_positively_probed_device(self):
        evidence = receipt()
        row = evidence["outcomes"]["approved-only-success"]
        row["device_label"] = "device-b"
        row["endpoint_label"] = "endpoint-b"
        row["boot_modes_run"] = ["bios"]
        with self.assertRaisesRegex(matrix.InvalidEvidence, "approved create"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_matrix_has_one_cumulative_host_create_and_separate_cluster_total(self):
        evidence = receipt()
        evidence["host_create_count_total"] = 2
        with self.assertRaisesRegex(matrix.InvalidEvidence, "cumulative host"):
            matrix.validate_receipt(evidence, *EXPECTED)
        evidence = receipt()
        evidence["cluster_create_count_total"] = 2
        with self.assertRaisesRegex(matrix.InvalidEvidence, "cumulative host"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_pending_probe_must_precede_approval_and_deauthorization(self):
        evidence = receipt()
        evidence["outcomes"]["pending-data-plane-unreachable"]["observed_at"] = (
            "2026-12-06T10:21:00Z"
        )
        # Keep the end-state snapshots after the deliberately late probe so the
        # validator reaches the chronology assertion this test is exercising.
        for state in evidence["device_end_states"]:
            state["observed_at"] = "2026-12-06T10:21:01Z"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "pending, approval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_preapproval_refusals_and_reboot_are_ordered_around_approval_record(self):
        for case, when in (
            ("pending-absent-approval-refused", "2026-12-06T10:07:00Z"),
            ("peer-supplied-key-refused", "2026-12-06T10:07:00Z"),
            ("wrong-fingerprint-refused", "2026-12-06T10:07:00Z"),
            ("reboot-same-identity", "2026-12-06T10:07:00Z"),
        ):
            with self.subTest(case=case):
                evidence = receipt()
                evidence["outcomes"][case]["observed_at"] = when
                with self.assertRaisesRegex(
                    matrix.InvalidEvidence, "pending, approval"
                ):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_approval_record_cannot_postdate_authorized_create(self):
        evidence = receipt()
        evidence["approval_record_created_at"] = "2026-12-06T10:10:01Z"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "case requiring approval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_ssh_guard_cases_must_follow_approval_record_creation(self):
        for case in ("ssh-policy-diff-guard", "ssh-hostkey-mismatch-guard"):
            with self.subTest(case=case):
                evidence = receipt()
                evidence["outcomes"][case]["observed_at"] = "2026-12-06T10:04:59Z"
                with self.assertRaisesRegex(
                    matrix.InvalidEvidence, "case requiring approval"
                ):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_deauthorization_is_bound_to_the_approved_device(self):
        evidence = receipt()
        evidence["deauthorization"]["device_label"] = "device-b"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "deauthorization interval"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_device_b_end_state_remains_pending_unreachable_and_unregistered(self):
        evidence = receipt()
        state = evidence["device_end_states"][1]
        state["pinned_probe_reachable"] = True
        with self.assertRaisesRegex(matrix.InvalidEvidence, "device end state"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_every_declared_boot_mode_is_observed_in_case_rows(self):
        evidence = receipt()
        evidence["outcomes"]["declined-disk-unchanged"]["boot_modes_run"] = ["uefi"]
        with self.assertRaisesRegex(matrix.InvalidEvidence, "joined to its device"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_hostkey_mismatch_keeps_monitor_off_until_the_correct_key_returns(self):
        evidence = receipt()
        row = evidence["outcomes"]["ssh-hostkey-mismatch-guard"]
        row["observed_host_key_label"] = row["expected_host_key_label"]
        with self.assertRaisesRegex(matrix.InvalidEvidence, "host-key guard"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_declined_disk_requires_matching_readback_digests(self):
        evidence = receipt()
        evidence["outcomes"]["declined-disk-unchanged"][
            "disk_readback_after_sha256"
        ] = "e" * 64
        with self.assertRaisesRegex(matrix.InvalidEvidence, "disk decline"):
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

    def test_ssh_policy_guard_is_bound_to_approved_device_and_record(self):
        for field, value in (
            ("device_label", "device-b"),
            ("approval_record_present", False),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                row = evidence["outcomes"]["ssh-policy-diff-guard"]
                row[field] = value
                if field == "device_label":
                    row["endpoint_label"] = "endpoint-b"
                    row["boot_modes_run"] = ["bios"]
                with self.assertRaisesRegex(matrix.InvalidEvidence, "SSH policy guard"):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_revoked_join_uses_the_original_reusable_seed_key(self):
        for field, value in (
            ("seed_key_label", "seedkey-b"),
            ("fresh_device_state", False),
            ("tailnet_peer_present_before_join", True),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["revoked-key-refused"][field] = value
                with self.assertRaisesRegex(matrix.InvalidEvidence, "revoked key"):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_device_a_chronology_tables_cover_each_device_a_case_once(self):
        device_a_cases = {
            name
            for name, row in receipt()["outcomes"].items()
            if row["device_label"] == "device-a"
        }
        classified = matrix.PRE_APPROVAL_CASES + matrix.APPROVAL_RECORD_CASES
        self.assertEqual(len(classified), len(set(classified)))
        self.assertEqual(set(classified), device_a_cases)

    def test_both_original_joins_share_one_reusable_seed_key(self):
        evidence = receipt()
        evidence["devices"][1]["initial_join_seed_key_label"] = "seedkey-b"
        with self.assertRaisesRegex(
            matrix.InvalidEvidence, "distinct opaque identities"
        ):
            matrix.validate_receipt(evidence, *EXPECTED)
        evidence = receipt()
        evidence["devices"][0]["initial_join_attempted"] = False
        with self.assertRaisesRegex(
            matrix.InvalidEvidence, "both original seed-key joins"
        ):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_wrong_fingerprint_reaches_present_record_verification(self):
        for field, value in (
            ("temporary_record_present", False),
            ("fingerprint_matched", True),
            ("failure_class", "network-unreachable"),
        ):
            with self.subTest(field=field):
                evidence = receipt()
                evidence["outcomes"]["wrong-fingerprint-refused"][field] = value
                with self.assertRaisesRegex(
                    matrix.InvalidEvidence, "wrong fingerprint"
                ):
                    matrix.validate_receipt(evidence, *EXPECTED)

    def test_lxcfs_recovery_names_its_prior_report_source(self):
        evidence = receipt()
        evidence["outcomes"]["reboot-lxcfs-readiness-recovered"][
            "prior_report_label"
        ] = "unredacted-report"
        with self.assertRaisesRegex(matrix.InvalidEvidence, "current-boot LXCFS"):
            matrix.validate_receipt(evidence, *EXPECTED)

    def test_lxcfs_recovery_requires_a_new_boot_and_no_write_before_readiness(self):
        for field, value in (
            ("current_boot_label", "boot-a"),
            ("pinned_ssh_host_key_matched", False),
            ("frontend_mutated_before_ready", True),
            ("host_create_count_before_ready", 1),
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
