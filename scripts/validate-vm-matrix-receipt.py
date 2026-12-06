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
    "revoked-key-refused",
    "approved-only-success",
    "declined-disk-unchanged",
)
LABELS = ("device-a", "device-b")
KEY_LABELS = ("key-a", "key-b")
BOOT_LABEL = re.compile(r"boot-[a-z]")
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
        or not modes
        or any(
            not isinstance(mode, str) or mode not in ("uefi", "bios") for mode in modes
        )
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
            "cases",
        ),
    )
    if plan["device_labels"] != list(LABELS):
        raise InvalidEvidence("plan requires two distinct opaque device labels")
    if plan["cases"] != list(PLAN_CASES):
        raise InvalidEvidence("plan case list differs from the required matrix")
    return tuple(PLAN_CASES)


def _outcome(row, *, disk, frontend, registrations=0, extra=()):
    required = (
        "result",
        "observed_at",
        "disk_mutated",
        "frontend_mutated",
        "frontend_registration_count",
    ) + tuple(extra)
    _keys(row, required)
    _timestamp(row["observed_at"])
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
        type(row["frontend_registration_count"]) is not int
        or row["frontend_registration_count"] != registrations
    ):
        raise InvalidEvidence("frontend registration count violates case contract")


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
            "deauthorization",
        ),
    )
    devices = receipt["devices"]
    if not isinstance(devices, list) or len(devices) != 2:
        raise InvalidEvidence("receipt must describe two devices")
    seen_labels, seen_identities, seen_keys = [], [], []
    device_identities, device_keys = {}, {}
    for device in devices:
        _keys(
            device,
            ("label", "identity_label", "console_key_label", "state", "pending_at"),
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
        if device["state"] != "pending":
            raise InvalidEvidence("both initial devices must be pending")
        _timestamp(device["pending_at"])
        seen_labels.append(device["label"])
        seen_identities.append(device["identity_label"])
        seen_keys.append(device["console_key_label"])
        device_identities[device["label"]] = device["identity_label"]
        device_keys[device["label"]] = device["console_key_label"]
    if (
        set(seen_labels) != set(LABELS)
        or len(set(seen_identities)) != 2
        or set(seen_keys) != set(KEY_LABELS)
    ):
        raise InvalidEvidence("devices must have distinct opaque identities")

    outcomes = receipt["outcomes"]
    if not isinstance(outcomes, dict) or set(outcomes) != set(PLAN_CASES):
        raise InvalidEvidence("receipt outcomes differ from the required matrix")
    for name in PLAN_CASES:
        if name == "approved-only-success":
            row = outcomes[name]
            _outcome(
                row,
                disk=True,
                frontend=True,
                registrations=1,
                extra=(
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
                ),
            )
            if any(
                row[key] is not True
                for key in (
                    "local_confirmation",
                    "fresh_tailnet_handshake",
                    "approver_fingerprint_matched",
                )
            ):
                raise InvalidEvidence("authorized case lacks independent approvals")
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
            ):
                raise InvalidEvidence("approved probe is not a valid positive control")
        elif name == "declined-disk-unchanged":
            _outcome(outcomes[name], disk=False, frontend=False)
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
                    "before_console_key",
                    "after_console_key",
                    "stale_approval_reused",
                ),
            )
            if (
                row["stale_approval_reused"] is not False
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
            ):
                raise InvalidEvidence("reboot did not resume the same identity")
        elif name == "reboot-lxcfs-readiness-recovered":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=True,
                registrations=1,
                extra=(
                    "device_label",
                    "identity_label",
                    "console_key_label",
                    "pinned_ssh_reachable",
                    "pinned_ssh_route_interface",
                    "pinned_ssh_host_key_matched",
                    "prior_report_present",
                    "approval_record_present",
                    "prior_boot_label",
                    "current_boot_label",
                    "live_lxcfs_ready_before",
                    "refusal_code_before",
                    "frontend_mutated_before_ready",
                    "frontend_registration_count_before_ready",
                    "live_lxcfs_ready_after",
                    "frontend_mutated_after_ready",
                    "frontend_registration_count_after_ready",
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
                or row["approval_record_present"] is not True
                or not isinstance(row["prior_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["prior_boot_label"])
                or not isinstance(row["current_boot_label"], str)
                or not BOOT_LABEL.fullmatch(row["current_boot_label"])
                or row["prior_boot_label"] == row["current_boot_label"]
                or row["live_lxcfs_ready_before"] is not False
                or row["refusal_code_before"] != "pinned-node-not-ready"
                or row["frontend_mutated_before_ready"] is not False
                or type(row["frontend_registration_count_before_ready"]) is not int
                or row["frontend_registration_count_before_ready"] != 0
                or row["live_lxcfs_ready_after"] is not True
                or row["frontend_mutated_after_ready"] is not True
                or type(row["frontend_registration_count_after_ready"]) is not int
                or row["frontend_registration_count_after_ready"] != 1
            ):
                raise InvalidEvidence("current-boot LXCFS gate or recovery differs")
        elif name == "ssh-policy-diff-guard":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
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
                row["pinned_probe_reachable"] is not True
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
        elif name == "pending-data-plane-unreachable":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=(
                    "probe_device_label",
                    "probe_identity_label",
                    "peer_identity_matched",
                    "route_interface",
                    "tcp_connected",
                    "ssh_handshake_started",
                    "failure_class",
                ),
            )
            if (
                row["probe_device_label"] != "device-a"
                or row["probe_identity_label"] != device_identities["device-a"]
                or row["peer_identity_matched"] is not True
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
                extra=("device_label", "approval_record_present", "refusal_stage"),
            )
            if (
                row.get("device_label") != "device-a"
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
                    "device_label",
                    "peer_key_present",
                    "approval_record_present",
                    "refusal_stage",
                ),
            )
            if (
                row["device_label"] != "device-a"
                or row["peer_key_present"] is not True
                or row["approval_record_present"] is not False
                or row["refusal_stage"] != "before-opennebula"
            ):
                raise InvalidEvidence(
                    "peer-supplied key authorized an unapproved device"
                )
        elif name == "wrong-fingerprint-refused":
            row = outcomes[name]
            _outcome(row, disk=False, frontend=False, extra=("fingerprint_matched",))
            if row["fingerprint_matched"] is not False:
                raise InvalidEvidence("wrong fingerprint was accepted")
        elif name == "revoked-key-refused":
            row = outcomes[name]
            _outcome(
                row,
                disk=False,
                frontend=False,
                extra=("reusable_key_revoked", "join_attempted", "join_succeeded"),
            )
            if (
                row["reusable_key_revoked"] is not True
                or row["join_attempted"] is not True
                or row["join_succeeded"] is not False
            ):
                raise InvalidEvidence("revoked key was not refused")
        elif name == "replay-refused":
            row = outcomes[name]
            _outcome(row, disk=False, frontend=False, extra=("stale_approval_reused",))
            if row["stale_approval_reused"] is not False:
                raise InvalidEvidence("replay reused stale approval")
        else:
            _outcome(outcomes[name], disk=False, frontend=False)

    deauth = receipt["deauthorization"]
    _keys(
        deauth,
        (
            "result",
            "device_label",
            "probe_method",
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
        or deauth["device_label"] not in LABELS
        or deauth["probe_method"] != "pinned-ssh"
        or type(seconds) is not int
        or seconds < 0
        or seconds > 86400
        or (ended - started).total_seconds() != seconds
    ):
        raise InvalidEvidence("deauthorization interval is missing or inconsistent")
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
