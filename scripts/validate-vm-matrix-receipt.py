#!/usr/bin/env python3
"""Validate a redacted disposable enrollment matrix plan or receipt; never runs a VM."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


PLAN_CASES = (
    "pending-data-plane-unreachable",
    "pending-absent-approval-refused",
    "peer-supplied-key-refused",
    "wrong-fingerprint-refused",
    "replay-refused",
    "reboot-same-identity",
    "reboot-lxcfs-readiness-recovered",
    "ssh-policy-diff-guard",
    "ssh-hostkey-mismatch-guard",
    "revoked-key-refused",
    "approved-only-success",
    "default-boot-preserves-existing-os",
    "blank-seed-refused-before-storage",
    "declined-disk-unchanged",
)
PRE_APPROVAL_CASES = (
    "pending-data-plane-unreachable",
    "pending-absent-approval-refused",
    "peer-supplied-key-refused",
    "wrong-fingerprint-refused",
)
APPROVAL_RECORD_CASES = (
    "reboot-same-identity",
    "reboot-lxcfs-readiness-recovered",
    "ssh-policy-diff-guard",
    "ssh-hostkey-mismatch-guard",
    "approved-only-success",
    "replay-refused",
    "revoked-key-refused",
)
LABELS = ("device-a", "device-b")
KEY_LABELS = ("key-a", "key-b")
SEED_KEY_LABEL = re.compile(r"seedkey-[a-z]")
ENDPOINT_LABELS = ("endpoint-a", "endpoint-b")
BOOT_LABEL = re.compile(r"boot-[a-z]")
ENDPOINT_LABEL = re.compile(r"endpoint-[a-z]")
REPORT_LABEL = re.compile(r"report-[a-z]")
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
LABEL = re.compile(r"device-[a-z]")
IDENTITY = re.compile(r"identity-[a-z]")
KEY_IDENTITY = re.compile(r"key-[a-z]")


class InvalidEvidence(ValueError):
    """The input is incomplete, inconsistent or not safe for public reporting."""


def _keys(value, required):
    if not isinstance(value, dict) or not set(required) <= value.keys():
        raise InvalidEvidence("missing or malformed object")
    if value.keys() - set(required):
        raise InvalidEvidence("unexpected field")


def _timestamp(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise InvalidEvidence("timestamp must be UTC RFC3339")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise InvalidEvidence("timestamp must be UTC RFC3339") from exc
    if parsed.tzinfo != timezone.utc:
        raise InvalidEvidence("timestamp must be UTC RFC3339")
    return parsed


def _common(value, expected_source_sha, expected_zip_sha256, expected_iso_sha256):
    if not isinstance(value, dict):
        raise InvalidEvidence("missing or malformed object")
    required = {
        "schema_version",
        "source_sha",
        "artifact_zip_sha256",
        "iso_sha256",
        "boot_modes",
    }
    if not required <= value.keys():
        raise InvalidEvidence("missing or malformed object")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise InvalidEvidence("unsupported schema version")
    if not isinstance(value["source_sha"], str) or not HEX40.fullmatch(
        value["source_sha"]
    ):
        raise InvalidEvidence("source SHA must be full-length")
    for key in ("artifact_zip_sha256", "iso_sha256"):
        if not isinstance(value[key], str) or not HEX64.fullmatch(value[key]):
            raise InvalidEvidence("artifact digests must be full SHA-256 values")
    if (
        not isinstance(expected_source_sha, str)
        or not HEX40.fullmatch(expected_source_sha)
        or not isinstance(expected_zip_sha256, str)
        or not HEX64.fullmatch(expected_zip_sha256)
        or not isinstance(expected_iso_sha256, str)
        or not HEX64.fullmatch(expected_iso_sha256)
    ):
        raise InvalidEvidence("independent source and artifact digests are required")
    if value["source_sha"] != expected_source_sha:
        raise InvalidEvidence("source SHA differs from independent input")
    if value["artifact_zip_sha256"] != expected_zip_sha256:
        raise InvalidEvidence("artifact ZIP SHA-256 differs from independent input")
    if value["iso_sha256"] != expected_iso_sha256:
        raise InvalidEvidence("ISO SHA-256 differs from independent input")
    modes = value["boot_modes"]
    if (
        not isinstance(modes, list)
        or any(
            not isinstance(mode, str) or mode not in ("uefi", "bios") for mode in modes
        )
        or set(modes) != {"uefi", "bios"}
        or len(set(modes)) != len(modes)
    ):
        raise InvalidEvidence("boot modes must be a nonempty unique list")


def validate_plan(plan, expected_source_sha, expected_zip_sha256, expected_iso_sha256):
    """Check dry-run inputs and return only the planned case names."""
    _common(plan, expected_source_sha, expected_zip_sha256, expected_iso_sha256)
    _keys(
        plan,
        (
            "schema_version",
            "source_sha",
            "artifact_zip_sha256",
            "iso_sha256",
            "boot_modes",
            "device_labels",
            "device_boot_modes",
            "cases",
        ),
    )
    if plan["device_labels"] != list(LABELS):
        raise InvalidEvidence("plan requires two distinct opaque device labels")
    device_boot_modes = plan["device_boot_modes"]
    if not isinstance(device_boot_modes, list) or len(device_boot_modes) != 2:
        raise InvalidEvidence("plan must map both devices to boot modes")
    if any(
        not isinstance(row, dict)
        or set(row) != {"device_label", "boot_mode"}
        or row["device_label"] not in LABELS
        or row["boot_mode"] not in ("uefi", "bios")
        for row in device_boot_modes
    ):
        raise InvalidEvidence("plan device boot-mode mapping is malformed")
    if {row["device_label"] for row in device_boot_modes} != set(LABELS) or {
        row["boot_mode"] for row in device_boot_modes
    } != {"uefi", "bios"}:
        raise InvalidEvidence("plan must run each boot mode on a distinct device")
    if plan["cases"] != list(PLAN_CASES):
        raise InvalidEvidence("plan case list differs from the required matrix")
    return tuple(PLAN_CASES)


def _outcome(row, *, disk, frontend, registrations=0, extra=()):
    required = (
        "result",
        "device_label",
        "endpoint_label",
        "observed_at",
        "disk_mutated",
        "frontend_mutated",
        "host_create_count",
        "cluster_create_count",
        "boot_modes_run",
    ) + tuple(extra)
    _keys(row, required)
    _timestamp(row["observed_at"])
    if row["device_label"] not in LABELS:
        raise InvalidEvidence("case device label is not in the redacted inventory")
    if not isinstance(row["endpoint_label"], str) or not ENDPOINT_LABEL.fullmatch(
        row["endpoint_label"]
    ):
        raise InvalidEvidence("case endpoint label must be a redacted alias")
    if row["result"] != "pass":
        raise InvalidEvidence("matrix case did not pass")
    if type(row["disk_mutated"]) is not bool or row["disk_mutated"] is not disk:
        raise InvalidEvidence("disk mutation outcome violates case contract")
    if (
        type(row["frontend_mutated"]) is not bool
        or row["frontend_mutated"] is not frontend
    ):
        raise InvalidEvidence("frontend mutation outcome violates case contract")
    if (
        type(row["host_create_count"]) is not int
        or row["host_create_count"] != registrations
    ):
        raise InvalidEvidence("host-create count violates case contract")
    if type(row["cluster_create_count"]) is not int or row["cluster_create_count"] < 0:
        raise InvalidEvidence("cluster-create count must be a nonnegative integer")
    has_frontend_create = (
        row["host_create_count"] > 0 or row["cluster_create_count"] > 0
    )
    if row["frontend_mutated"] is not has_frontend_create:
        raise InvalidEvidence("frontend mutation and create counts disagree")
    boot_modes_run = row["boot_modes_run"]
    if (
        not isinstance(boot_modes_run, list)
        or not boot_modes_run
        or any(mode not in ("uefi", "bios") for mode in boot_modes_run)
        or len(set(boot_modes_run)) != len(boot_modes_run)
    ):
        raise InvalidEvidence("case boot modes must be a nonempty unique list")


def validate_receipt(
    receipt, expected_source_sha, expected_zip_sha256, expected_iso_sha256
):
    """Check a redacted result receipt. This validates structure, not VM execution."""
    _common(receipt, expected_source_sha, expected_zip_sha256, expected_iso_sha256)
    _keys(
        receipt,
        (
            "schema_version",
            "source_sha",
            "artifact_zip_sha256",
            "iso_sha256",
            "boot_modes",
            "devices",
            "outcomes",
            "approval_record_created_at",
            "deauthorization",
            "device_end_states",
            "host_create_count_total",
            "cluster_create_count_total",
            "create_count_scope",
            "create_count_semantics",
        ),
    )
    devices = receipt["devices"]
    if not isinstance(devices, list) or len(devices) != 2:
        raise InvalidEvidence("receipt must describe two devices")
    seen_labels, seen_identities, seen_keys = [], [], []
    seen_endpoints, seen_boot_modes = [], []
    device_identities, device_keys, device_seed_keys, device_pending_at = {}, {}, {}, {}
    device_endpoints, device_boot_modes = {}, {}
    for device in devices:
        _keys(
            device,
            (
                "label",
                "identity_label",
                "console_key_label",
                "initial_join_attempted",
                "initial_join_seed_key_label",
                "endpoint_label",
                "boot_mode",
                "state",
                "pending_at",
            ),
        )
        if not isinstance(device["label"], str) or not LABEL.fullmatch(device["label"]):
            raise InvalidEvidence("device labels must be redacted aliases")
        if not isinstance(device["identity_label"], str) or not IDENTITY.fullmatch(
            device["identity_label"]
        ):
            raise InvalidEvidence("identity labels must be redacted aliases")
        if not isinstance(
            device["console_key_label"], str
        ) or not KEY_IDENTITY.fullmatch(device["console_key_label"]):
            raise InvalidEvidence("console key labels must be redacted aliases")
        if not isinstance(
            device["initial_join_seed_key_label"], str
        ) or not SEED_KEY_LABEL.fullmatch(device["initial_join_seed_key_label"]):
            raise InvalidEvidence(
                "initial join seed-key labels must be redacted aliases"
            )
        if device["initial_join_attempted"] is not True:
            raise InvalidEvidence("both original seed-key joins must be represented")
        if not isinstance(
            device["endpoint_label"], str
        ) or not ENDPOINT_LABEL.fullmatch(device["endpoint_label"]):
            raise InvalidEvidence("endpoint labels must be redacted aliases")
        if device["boot_mode"] not in ("uefi", "bios"):
            raise InvalidEvidence("device boot mode is not supported by this matrix")
        if device["state"] != "pending":
            raise InvalidEvidence("both initial devices must be pending")
        _timestamp(device["pending_at"])
        seen_labels.append(device["label"])
        seen_identities.append(device["identity_label"])
        seen_keys.append(device["console_key_label"])
        device_seed_keys[device["label"]] = device["initial_join_seed_key_label"]
        seen_endpoints.append(device["endpoint_label"])
        seen_boot_modes.append(device["boot_mode"])
        device_identities[device["label"]] = device["identity_label"]
        device_keys[device["label"]] = device["console_key_label"]
        device_endpoints[device["label"]] = device["endpoint_label"]
        device_boot_modes[device["label"]] = device["boot_mode"]
        device_pending_at[device["label"]] = _timestamp(device["pending_at"])
    if (
        set(seen_labels) != set(LABELS)
        or len(set(seen_identities)) != 2
        or set(seen_keys) != set(KEY_LABELS)
        or len(set(device_seed_keys.values())) != 1
        or set(seen_endpoints) != set(ENDPOINT_LABELS)
        or set(seen_boot_modes) != {"uefi", "bios"}
    ):
        raise InvalidEvidence("devices must have distinct opaque identities")

    outcomes = receipt["outcomes"]
    approval_record_created_at = _timestamp(receipt["approval_record_created_at"])
    if not isinstance(outcomes, dict) or set(outcomes) != set(PLAN_CASES):
        raise InvalidEvidence("receipt outcomes differ from the required matrix")
    observed_boot_modes = set()
    for name in PLAN_CASES:
        if not isinstance(outcomes[name], dict):
            raise InvalidEvidence("case outcome must be an object")
        case_modes = outcomes[name].get("boot_modes_run", [])
        if not isinstance(case_modes, list) or any(
            not isinstance(mode, str) for mode in case_modes
        ):
            raise InvalidEvidence("case boot modes must be a list of strings")
        if not set(case_modes) <= set(receipt["boot_modes"]):
            raise InvalidEvidence("case uses an undeclared boot mode")
        device_label = outcomes[name].get("device_label")
        if (
            device_label not in LABELS
            or outcomes[name].get("endpoint_label") != device_endpoints[device_label]
            or case_modes != [device_boot_modes[device_label]]
        ):
            raise InvalidEvidence("case boot or endpoint is not joined to its device")
        observed_boot_modes.update(case_modes)
        if name == "approved-only-success":
            row = outcomes[name]
            _outcome(
                row,
                disk=True,
                frontend=True,
                registrations=1,
                extra=(
                    "approval_record_present",
                    "local_confirmation",
                    "fresh_tailnet_handshake",
                    "approver_fingerprint_matched",
                    "reconciliation_attempts",
                    "probe_device_label",
                    "probe_identity_label",
                    "post_approval_probe_reachable",
                    "route_interface",
                    "peer_identity_matched",
                    "pinned_host_key_matched",
                    "pinned_host_key_label",
                    "control_device_label",
                    "control_identity_label",
                    "control_endpoint_label",
                    "control_approval_record_present",
                    "control_probe_method",
                    "control_route_interface",
                    "control_tailnet_peer_present",
                    "control_operator_endpoint_used",
                    "control_operator_identity_matched",
                    "control_tcp_connected",
                    "control_ssh_handshake_started",
                    "control_failure_class",
                    "control_host_create_count",
                    "control_cluster_create_count",
                ),
            )
            if row["device_label"] != "device-a":
                raise InvalidEvidence("approved create is not bound to device-a")
            if any(
                row[key] is not True
                for key in (
                    "local_confirmation",
                    "fresh_tailnet_handshake",
                    "approver_fingerprint_matched",
                )
            ):
                raise InvalidEvidence("authorized case lacks independent approvals")
            if row["approval_record_present"] is not True:
                raise InvalidEvidence(
                    "authorized host create lacks its approval record"
                )
            if (
                type(row["reconciliation_attempts"]) is not int
                or row["reconciliation_attempts"] < 2
            ):
                raise InvalidEvidence(
                    "authorized case does not prove retry idempotency"
                )
            if (
                row["probe_device_label"] != "device-a"
                or row["probe_identity_label"] != device_identities["device-a"]
                or row["post_approval_probe_reachable"] is not True
                or row["route_interface"] != "tailscale0"
                or row["peer_identity_matched"] is not True
                or row["pinned_host_key_matched"] is not True
                or row["pinned_host_key_label"] != device_keys["device-a"]
            ):
                raise InvalidEvidence("approved probe is not a valid positive control")
            if (
                row.get("control_device_label") != "device-b"
                or row.get("control_identity_label") != device_identities["device-b"]
                or row.get("control_endpoint_label") != device_endpoints["device-b"]
                or row.get("control_approval_record_present") is not False
                or row.get("control_probe_method") != "pinned-ssh"
                or row.get("control_route_interface") != "tailscale0"
                or row.get("control_tailnet_peer_present") is not False
                or row.get("control_operator_endpoint_used") is not True
                or row.get("control_operator_identity_matched") is not True
                or row.get("control_tcp_connected") is not False
                or row.get("control_ssh_handshake_started") is not False
                or row.get("control_failure_class") != "network-unreachable"
                or row.get("control_host_create_count") != 0
                or row.get("control_cluster_create_count") != 0
            ):
                raise InvalidEvidence("second pending device control is incomplete")
        elif name == "declined-disk-unchanged":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "attempted",
                    "declined",
                    "disk_readback_before_sha256",
                    "disk_readback_after_sha256",
                ),
            )
            if (
                row["device_label"] != "device-b"
                or row["attempted"] is not True
                or row["declined"] is not True
                or not isinstance(row["disk_readback_before_sha256"], str)
                or not HEX64.fullmatch(row["disk_readback_before_sha256"])
                or row["disk_readback_after_sha256"]
                != row["disk_readback_before_sha256"]
            ):
                raise InvalidEvidence("disk decline was not exercised")
        elif name == "default-boot-preserves-existing-os":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "default_boot_selected",
                    "existing_os_booted",
                    "installer_not_started",
                ),
            )
            if (
                row["device_label"] != "device-b"
                or row["default_boot_selected"] is not True
                or row["existing_os_booted"] is not True
                or row["installer_not_started"] is not True
            ):
                raise InvalidEvidence("default boot did not preserve the existing OS")
        elif name == "blank-seed-refused-before-storage":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "private_seed_present",
                    "installer_aborted",
                    "storage_selection_started",
                ),
            )
            if (
                row["device_label"] != "device-b"
                or row["private_seed_present"] is not False
                or row["installer_aborted"] is not True
                or row["storage_selection_started"] is not False
            ):
                raise InvalidEvidence("blank seed did not refuse before storage")
        elif name == "reboot-same-identity":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "before_device",
                    "after_device",
                    "before_identity",
                    "after_identity",
                    "before_boot_label",
                    "after_boot_label",
                    "before_console_key",
                    "after_console_key",
                    "attempted",
                    "approval_record_present",
                    "stale_approval_present",
                    "stale_approval_reused",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["approval_record_present"] is not True
                or row["stale_approval_present"] is not True
                or row["stale_approval_reused"] is not False
                or row["before_device"] not in LABELS
                or row["after_device"] not in LABELS
                or row["before_identity"] not in seen_identities
                or row["after_identity"] not in seen_identities
                or row["before_console_key"] not in seen_keys
                or row["after_console_key"] not in seen_keys
                or row["before_device"] != row["after_device"]
                or row["before_identity"] != row["after_identity"]
                or row["before_console_key"] != row["after_console_key"]
                or row["before_identity"] != device_identities[row["before_device"]]
                or row["before_console_key"] != device_keys[row["before_device"]]
                or not isinstance(row["before_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["before_boot_label"])
                or not isinstance(row["after_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["after_boot_label"])
                or row["before_boot_label"] == row["after_boot_label"]
            ):
                raise InvalidEvidence("reboot did not resume the same identity")
        elif name == "reboot-lxcfs-readiness-recovered":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "identity_label",
                    "console_key_label",
                    "pinned_ssh_reachable",
                    "pinned_ssh_route_interface",
                    "pinned_ssh_host_key_matched",
                    "prior_report_present",
                    "prior_report_label",
                    "approval_record_present",
                    "prior_boot_label",
                    "current_boot_label",
                    "live_lxcfs_ready_before",
                    "refusal_code_before",
                    "frontend_mutated_before_ready",
                    "host_create_count_before_ready",
                    "cluster_create_count_before_ready",
                    "live_lxcfs_ready_after",
                    "frontend_mutated_after_ready",
                    "host_create_count_after_ready",
                    "cluster_create_count_after_ready",
                    "healthy_recovery_probe",
                    "recovery_probe_read_only",
                    "host_write_ledger_empty",
                    "cluster_write_ledger_empty",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["identity_label"] != device_identities["device-a"]
                or row["console_key_label"] != device_keys["device-a"]
                or row["pinned_ssh_reachable"] is not True
                or row["pinned_ssh_route_interface"] != "tailscale0"
                or row["pinned_ssh_host_key_matched"] is not True
                or row["prior_report_present"] is not True
                or not isinstance(row["prior_report_label"], str)
                or not REPORT_LABEL.fullmatch(row["prior_report_label"])
                or row["approval_record_present"] is not True
                or not isinstance(row["prior_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["prior_boot_label"])
                or not isinstance(row["current_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["current_boot_label"])
                or row["prior_boot_label"] == row["current_boot_label"]
                or row["live_lxcfs_ready_before"] is not False
                or row["refusal_code_before"] != "pinned-node-not-ready"
                or row["frontend_mutated_before_ready"] is not False
                or type(row["host_create_count_before_ready"]) is not int
                or row["host_create_count_before_ready"] != 0
                or type(row["cluster_create_count_before_ready"]) is not int
                or row["cluster_create_count_before_ready"] != 0
                or row["live_lxcfs_ready_after"] is not True
                or row["frontend_mutated_after_ready"] is not False
                or type(row["host_create_count_after_ready"]) is not int
                or row["host_create_count_after_ready"] != 0
                or type(row["cluster_create_count_after_ready"]) is not int
                or row["cluster_create_count_after_ready"] != 0
                or row["healthy_recovery_probe"] is not True
                or row["recovery_probe_read_only"] is not True
                or row["host_write_ledger_empty"] is not True
                or row["cluster_write_ledger_empty"] is not True
            ):
                raise InvalidEvidence("current-boot LXCFS gate or recovery differs")
        elif name == "ssh-policy-diff-guard":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "approval_record_present",
                    "pinned_probe_reachable",
                    "probe_identity_matched",
                    "probe_identity_label",
                    "probe_route_interface",
                    "pinned_host_key_matched",
                    "refusal_code",
                    "host_unchanged",
                    "cluster_unchanged",
                    "durable_pin_unchanged",
                    "policy_restored",
                    "native_monitoring_recovered",
                    "native_monitoring_endpoint_approved",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["approval_record_present"] is not True
                or row["pinned_probe_reachable"] is not True
                or row["probe_identity_matched"] is not True
                or row["probe_identity_label"] != device_identities["device-a"]
                or row["probe_route_interface"] != "tailscale0"
                or row["pinned_host_key_matched"] is not True
                or row["refusal_code"] != "opennebula-ssh-policy-differs"
                or row["host_unchanged"] is not True
                or row["cluster_unchanged"] is not True
                or row["durable_pin_unchanged"] is not True
                or row["policy_restored"] is not True
                or row["native_monitoring_recovered"] is not True
                or row["native_monitoring_endpoint_approved"] is not True
            ):
                raise InvalidEvidence("SSH policy guard or restored monitoring differs")
        elif name == "ssh-hostkey-mismatch-guard":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "attempted",
                    "approval_record_present",
                    "same_approved_address",
                    "expected_host_key_label",
                    "observed_host_key_label",
                    "monitor_on_before",
                    "wrong_key_rejected",
                    "correct_key_restored",
                    "monitor_on_after",
                    "approved_monitor_endpoint_used",
                    "host_unchanged",
                    "cluster_unchanged",
                    "durable_pin_unchanged",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["approval_record_present"] is not True
                or row["same_approved_address"] is not True
                or row["expected_host_key_label"] != device_keys["device-a"]
                or row["observed_host_key_label"] not in KEY_LABELS
                or row["observed_host_key_label"] == row["expected_host_key_label"]
                or row["monitor_on_before"] is not False
                or row["wrong_key_rejected"] is not True
                or row["correct_key_restored"] is not True
                or row["monitor_on_after"] is not True
                or row["approved_monitor_endpoint_used"] is not True
                or row["host_unchanged"] is not True
                or row["cluster_unchanged"] is not True
                or row["durable_pin_unchanged"] is not True
            ):
                raise InvalidEvidence(
                    "native monitor host-key guard or recovery differs"
                )
        elif name == "pending-data-plane-unreachable":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "probe_device_label",
                    "probe_identity_label",
                    "tailnet_peer_present",
                    "operator_endpoint_used",
                    "operator_identity_matched",
                    "route_interface",
                    "tcp_connected",
                    "ssh_handshake_started",
                    "failure_class",
                ),
            )
            if (
                row["probe_device_label"] != "device-a"
                or row["probe_identity_label"] != device_identities["device-a"]
                or row["tailnet_peer_present"] is not False
                or row["operator_endpoint_used"] is not True
                or row["operator_identity_matched"] is not True
                or row["route_interface"] != "tailscale0"
                or row["tcp_connected"] is not False
                or row["ssh_handshake_started"] is not False
                or row["failure_class"] != "network-unreachable"
            ):
                raise InvalidEvidence(
                    "pending probe does not prove data-plane isolation"
                )
        elif name == "pending-absent-approval-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=("attempted", "approval_record_present", "refusal_stage"),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["approval_record_present"] is not False
                or row["refusal_stage"] != "before-opennebula"
            ):
                raise InvalidEvidence(
                    "missing approval was not refused before OpenNebula"
                )
        elif name == "peer-supplied-key-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "attempted",
                    "peer_key_present",
                    "approval_record_present",
                    "refusal_stage",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["peer_key_present"] is not True
                or row["approval_record_present"] is not False
                or row["refusal_stage"] != "before-opennebula"
            ):
                raise InvalidEvidence(
                    "peer-supplied key authorized an unapproved device"
                )
        elif name == "wrong-fingerprint-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "attempted",
                    "temporary_record_present",
                    "fingerprint_matched",
                    "failure_class",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["temporary_record_present"] is not True
                or row["fingerprint_matched"] is not False
                or row["failure_class"] != "host-key-mismatch"
            ):
                raise InvalidEvidence("wrong fingerprint was accepted")
        elif name == "revoked-key-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "seed_key_label",
                    "fresh_device_state",
                    "tailnet_peer_present_before_join",
                    "reusable_key_revoked",
                    "join_attempted",
                    "join_succeeded",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["seed_key_label"] != device_seed_keys["device-a"]
                or row["fresh_device_state"] is not True
                or row["tailnet_peer_present_before_join"] is not False
                or row["reusable_key_revoked"] is not True
                or row["join_attempted"] is not True
                or row["join_succeeded"] is not False
            ):
                raise InvalidEvidence("revoked key was not refused")
        elif name == "replay-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=("attempted", "stale_approval_present", "stale_approval_reused"),
            )
            if (
                row["device_label"] != "device-a"
                or row["attempted"] is not True
                or row["stale_approval_present"] is not True
                or row["stale_approval_reused"] is not False
            ):
                raise InvalidEvidence("replay reused stale approval")

    if observed_boot_modes != set(receipt["boot_modes"]):
        raise InvalidEvidence("case outcomes do not cover every declared boot mode")
    if (
        receipt["create_count_scope"] != "per-case-deltas-summed-across-matrix"
        or receipt["create_count_semantics"]
        != "successful-create-events-including-teardown-removals"
    ):
        raise InvalidEvidence("create-count scope or teardown semantics differ")
    host_create_count_total = receipt["host_create_count_total"]
    cluster_create_count_total = receipt["cluster_create_count_total"]
    host_create_count_sum = sum(row["host_create_count"] for row in outcomes.values())
    cluster_create_count_sum = sum(
        row["cluster_create_count"] for row in outcomes.values()
    )
    if (
        type(host_create_count_total) is not int
        or host_create_count_total != 1
        or host_create_count_total != host_create_count_sum
        or type(cluster_create_count_total) is not int
        or cluster_create_count_total < 0
        or cluster_create_count_total != cluster_create_count_sum
    ):
        raise InvalidEvidence(
            "cumulative host or cluster create ledger is inconsistent"
        )
    end_states = receipt["device_end_states"]
    if not isinstance(end_states, list) or len(end_states) != 2:
        raise InvalidEvidence("receipt must include both device end states")
    seen_end_labels = set()
    end_host_create_count_sum = 0
    end_cluster_create_count_sum = 0
    latest_outcome_at = max(_timestamp(row["observed_at"]) for row in outcomes.values())
    for state in end_states:
        _keys(
            state,
            (
                "device_label",
                "identity_label",
                "endpoint_label",
                "approval_record_present",
                "pinned_probe_reachable",
                "host_present_after_teardown",
                "host_create_count",
                "cluster_create_count",
                "observed_at",
            ),
        )
        label = state["device_label"]
        if (
            label not in LABELS
            or label in seen_end_labels
            or state["identity_label"] != device_identities[label]
            or state["endpoint_label"] != device_endpoints[label]
            or state["approval_record_present"] is not (label == "device-a")
            or state["pinned_probe_reachable"] is not False
            or state["host_present_after_teardown"] is not False
            or type(state["host_create_count"]) is not int
            or type(state["cluster_create_count"]) is not int
            or state["host_create_count"] < 0
            or state["cluster_create_count"] < 0
            or (label == "device-a" and state["host_create_count"] != 1)
            or (label == "device-b" and state["host_create_count"] != 0)
            or (label == "device-b" and state["cluster_create_count"] != 0)
        ):
            raise InvalidEvidence("device end state differs from the matrix")
        end_at = _timestamp(state["observed_at"])
        if end_at < latest_outcome_at:
            raise InvalidEvidence("device end state predates the final matrix outcome")
        seen_end_labels.add(label)
        end_host_create_count_sum += state["host_create_count"]
        end_cluster_create_count_sum += state["cluster_create_count"]
    if (
        seen_end_labels != set(LABELS)
        or end_host_create_count_sum != host_create_count_total
        or end_cluster_create_count_sum != cluster_create_count_total
    ):
        raise InvalidEvidence("device end-state create counts do not match the totals")

    deauth = receipt["deauthorization"]
    _keys(
        deauth,
        (
            "result",
            "device_label",
            "identity_label",
            "endpoint_label",
            "probe_method",
            "prior_approval_record_present",
            "previously_reachable",
            "failure_class",
            "tcp_connected",
            "ssh_handshake_started",
            "frontend_mutated",
            "host_create_count",
            "cluster_create_count",
            "deauthorized_at",
            "unreachable_at",
            "seconds",
        ),
    )
    started, ended = (
        _timestamp(deauth["deauthorized_at"]),
        _timestamp(deauth["unreachable_at"]),
    )
    seconds = deauth["seconds"]
    if (
        deauth["result"] != "pass"
        or deauth["device_label"] != "device-a"
        or deauth["identity_label"] != device_identities["device-a"]
        or deauth["endpoint_label"] != device_endpoints["device-a"]
        or deauth["probe_method"] != "pinned-ssh"
        or deauth["prior_approval_record_present"] is not True
        or deauth["previously_reachable"] is not True
        or deauth["failure_class"] != "network-unreachable"
        or deauth["tcp_connected"] is not False
        or deauth["ssh_handshake_started"] is not False
        or deauth["frontend_mutated"] is not False
        or type(deauth["host_create_count"]) is not int
        or deauth["host_create_count"] != 0
        or type(deauth["cluster_create_count"]) is not int
        or deauth["cluster_create_count"] != 0
        or type(seconds) is not int
        or seconds < 0
        or seconds > 86400
        or (ended - started).total_seconds() != seconds
    ):
        raise InvalidEvidence("deauthorization interval is missing or inconsistent")
    if any(_timestamp(state["observed_at"]) < ended for state in end_states):
        raise InvalidEvidence("device end state predates the deauthorization probe")
    approved_at = _timestamp(outcomes["approved-only-success"]["observed_at"])
    absent_approval_at = _timestamp(
        outcomes["pending-absent-approval-refused"]["observed_at"]
    )
    peer_key_at = _timestamp(outcomes["peer-supplied-key-refused"]["observed_at"])
    wrong_fingerprint_at = _timestamp(
        outcomes["wrong-fingerprint-refused"]["observed_at"]
    )
    reboot_identity_at = _timestamp(outcomes["reboot-same-identity"]["observed_at"])
    pending_probe_at = _timestamp(
        outcomes["pending-data-plane-unreachable"]["observed_at"]
    )
    reboot_readiness_at = _timestamp(
        outcomes["reboot-lxcfs-readiness-recovered"]["observed_at"]
    )
    replay_at = _timestamp(outcomes["replay-refused"]["observed_at"])
    if not (
        device_pending_at["device-a"]
        <= pending_probe_at
        < absent_approval_at
        < peer_key_at
        < wrong_fingerprint_at
        < approval_record_created_at
        <= reboot_identity_at
        < reboot_readiness_at
        < approved_at
        < started
        < ended
        <= _timestamp(outcomes["revoked-key-refused"]["observed_at"])
    ):
        raise InvalidEvidence(
            "pending, approval, reboot, and deauthorization order differs"
        )
    if replay_at <= approved_at:
        raise InvalidEvidence("replay refusal must follow the approved host create")
    if approval_record_created_at > approved_at:
        raise InvalidEvidence("approval record postdates authorized host registration")
    for name in PRE_APPROVAL_CASES:
        if _timestamp(outcomes[name]["observed_at"]) >= approval_record_created_at:
            raise InvalidEvidence("preapproval case follows approval-record creation")
    for name in APPROVAL_RECORD_CASES:
        if _timestamp(outcomes[name]["observed_at"]) < approval_record_created_at:
            raise InvalidEvidence(
                "case requiring approval precedes approval-record creation"
            )
    for name, row in outcomes.items():
        observed_at = _timestamp(row["observed_at"])
        if observed_at < device_pending_at[row["device_label"]]:
            raise InvalidEvidence("case outcome predates its pending device")
        if name != "revoked-key-refused" and observed_at >= started:
            raise InvalidEvidence(
                "non-revocation case was observed after deauthorization"
            )
    return len(PLAN_CASES)


def _load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidEvidence("duplicate JSON field")
            result[key] = value
        return result

    try:
        with Path(path).open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise InvalidEvidence("JSON input is too large")
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InvalidEvidence("unable to read valid JSON input") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="redacted plan or matrix receipt JSON")
    parser.add_argument(
        "--source-sha", required=True, help="independent full integration commit SHA"
    )
    parser.add_argument(
        "--artifact-zip-sha256", required=True, help="independent CI artifact digest"
    )
    parser.add_argument("--iso-sha256", required=True, help="independent ISO digest")
    parser.add_argument(
        "--dry-run", action="store_true", help="validate inputs; do not run a VM"
    )
    args = parser.parse_args(argv)
    try:
        data = _load(args.input)
        checks = (args.source_sha, args.artifact_zip_sha256, args.iso_sha256)
        count = (
            len(validate_plan(data, *checks))
            if args.dry_run
            else validate_receipt(data, *checks)
        )
    except InvalidEvidence as exc:
        print(f"Matrix evidence refused: {exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        print(
            f"Dry-run inputs valid; {count} cases; no VM or host operation performed."
        )
    else:
        print(
            f"Redacted receipt structure valid; {count} cases; execution not verified."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
