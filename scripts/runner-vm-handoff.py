#!/usr/bin/env python3
"""Project a reviewed runner VM's OpenNebula identity and configured envelope.

This is control-plane evidence only. CIFast separately authenticates the guest,
checks its actual resources, provider identity and project limits.
"""
import argparse
import json
import re
import subprocess
import sys
import time


def uint(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise ValueError("invalid unsigned integer")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def project(data, vm_id, guest, host_id, host, min_vcpus, min_memory):
    vm = data["VM"]
    if (uint(vm["ID"]) != vm_id or vm["NAME"] != guest
            or guest == host or not guest.strip() or not host.strip()
            or uint(vm["STATE"]) != 3 or uint(vm["LCM_STATE"]) != 3):
        raise ValueError("unexpected VM identity or state")
    history = vm["HISTORY_RECORDS"]["HISTORY"]
    if isinstance(history, dict):
        history = [history]
    if not isinstance(history, list) or not history:
        raise ValueError("missing VM history")
    seqs = [uint(row["SEQ"]) for row in history]
    if seqs != sorted(set(seqs)):
        raise ValueError("ambiguous VM history")
    # A running VM must have one unambiguous current placement among the
    # records supplied by the controller. Do not infer missing history.
    if any(uint(row["OID"]) != vm_id for row in history):
        raise ValueError("history belongs to another VM")
    if any(uint(row["ETIME"]) == 0 for row in history[:-1]):
        raise ValueError("ambiguous open VM history")
    latest = history[-1]
    if (uint(latest["HID"]) != host_id
            or latest["HOSTNAME"] != host or latest["VM_MAD"] != "kvm"
            or uint(latest["ETIME"]) != 0):
        raise ValueError("unexpected current VM placement")
    template = vm["TEMPLATE"]
    vcpus, memory = uint(template["VCPU"]), uint(template["MEMORY"])
    if min_vcpus <= 0 or min_memory <= 0 or vcpus < min_vcpus or memory < min_memory:
        raise ValueError("configured envelope below reviewed floor")
    return {"schema_version": 1, "vm_id": vm_id, "guest_name": guest,
            "host_id": host_id, "host_name": host, "history_seq": seqs[-1],
            "configured_vcpus": vcpus, "configured_memory_mib": memory}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vm-id", type=int, required=True)
    parser.add_argument("--guest", required=True)
    parser.add_argument("--host-id", type=int, required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--min-vcpus", type=int, required=True)
    parser.add_argument("--min-memory-mib", type=int, required=True)
    parser.add_argument("--query", action="store_true",
                        help="read local onevm using the current authorized account")
    parser.add_argument("--timeout", type=int, default=15)
    args = parser.parse_args()
    if (min(args.vm_id, args.host_id) < 0
            or min(args.timeout, args.min_vcpus, args.min_memory_mib) <= 0
            or any(not n or n != n.strip() for n in (args.guest, args.host))
            or args.guest == args.host):
        parser.error("invalid reviewed VM identity or floor")
    try:
        if args.query:
            raw = subprocess.run(
                ["onevm", "show", str(args.vm_id), "--json"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, check=True, timeout=args.timeout,
            ).stdout
            observed = int(time.time())
            data = json.loads(raw, object_pairs_hook=unique_keys)
        else:
            observed = None  # replayed input cannot establish freshness
            data = json.load(sys.stdin, object_pairs_hook=unique_keys)
        result = project(data, args.vm_id, args.guest, args.host_id, args.host,
                         args.min_vcpus, args.min_memory_mib)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
        print("MyNebula runner VM handoff proof refused", file=sys.stderr)
        return 1
    result["query_completed_at_unix"] = observed
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
