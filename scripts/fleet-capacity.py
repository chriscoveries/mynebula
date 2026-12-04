#!/usr/bin/env python3
"""Read onehost list --json from stdin or query it explicitly; emit a snapshot.

OpenNebula owns placement and allocation. This is an advisory projection for
operators and CIFast, never an admission or reservation mechanism.
Only KVM hosts advertise headroom for runner VM planning. Nested LXC hosts
remain visible but cannot contribute a second copy of the same resources.
"""
import argparse
import json
import re
import subprocess
import sys
import time


def number(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise ValueError("invalid unsigned integer in host pool")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def snapshot(data, now, max_age):
    pool = data["HOST_POOL"]
    if pool is None:
        pool = {}
    if not isinstance(pool, dict):
        raise ValueError("invalid host pool")
    hosts = pool.get("HOST")
    if hosts is None:
        hosts = []
    elif isinstance(hosts, dict):
        hosts = [hosts]
    if not isinstance(hosts, list):
        raise ValueError("invalid host list")
    rows, ids, names = [], set(), set()
    for host in hosts:
        host_id = number(host["ID"])
        name = host["NAME"]
        if (not isinstance(name, str) or not name.strip()
                or host_id in ids or name in names):
            raise ValueError("invalid or duplicate host identity")
        ids.add(host_id)
        names.add(name)
        driver = host["VM_MAD"]
        if not isinstance(driver, str) or not driver or driver != driver.strip():
            raise ValueError("invalid VM driver")
        cluster_id = number(host["CLUSTER_ID"])
        state = number(host["STATE"])
        monitored = number(host["LAST_MON_TIME"])
        share = host["HOST_SHARE"]
        cpu_max, cpu_alloc, mem_max, mem_alloc = (
            number(share[key])
            for key in ("MAX_CPU", "CPU_USAGE", "MAX_MEM", "MEM_USAGE")
        )
        cpu_total, mem_total = (number(share[key]) for key in ("TOTAL_CPU", "TOTAL_MEM"))
        fresh = monitored > 0 and 0 <= now - monitored <= max_age
        # VM_MAD is the native virtualization driver, not a name heuristic.
        # Do not offer nested container capacity as new runner VM capacity.
        usable = (driver == "kvm" and state == 2 and fresh
                  and min(cpu_total, mem_total, cpu_max, mem_max) > 0)
        rows.append({
            "host_id": host_id,
            "name": name,
            "vm_driver": driver,
            "cluster_id": cluster_id,
            "state": state,
            "last_monitored_unix": monitored,
            "fresh": fresh,
            # TOTAL is the raw monitored ceiling; MAX includes reservations
            # and may exceed TOTAL when OpenNebula allows overcommit.
            "cpu_total_percent": cpu_total,
            "memory_total_kib": mem_total,
            "cpu_max_percent": cpu_max,
            "cpu_allocated_percent": cpu_alloc,
            "memory_max_kib": mem_max,
            "memory_allocated_kib": mem_alloc,
            "cpu_unallocated_percent": max(0, cpu_max - cpu_alloc) if usable else None,
            "memory_unallocated_kib": max(0, mem_max - mem_alloc) if usable else None,
            "cpu_nonovercommitted_unallocated_percent": (
                max(0, min(cpu_total, cpu_max) - cpu_alloc) if usable else None
            ),
            "memory_nonovercommitted_unallocated_kib": (
                max(0, min(mem_total, mem_max) - mem_alloc) if usable else None
            ),
        })
    return {"schema_version": 1, "observed_at_unix": now,
            "max_monitor_age_seconds": max_age,
            "hosts": sorted(rows, key=lambda row: row["host_id"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-age", type=int, required=True,
                        help="maximum acceptable monitoring age in seconds")
    parser.add_argument("--query", action="store_true",
                        help="query the local OpenNebula CLI under the current account")
    parser.add_argument("--timeout", type=int, default=15,
                        help="native query timeout in seconds (default: 15)")
    args = parser.parse_args()
    if args.max_age <= 0:
        parser.error("--max-age must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        if args.query:
            # Publish nothing until the native CLI has completed successfully.
            # Do not forward its diagnostic output (may contain private details).
            raw = subprocess.run(
                ["onehost", "list", "--json"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=args.timeout,
            ).stdout
            data = json.loads(raw, object_pairs_hook=unique_keys)
        else:
            data = json.load(sys.stdin, object_pairs_hook=unique_keys)
        result = snapshot(data, int(time.time()), args.max_age)
    except (OSError, subprocess.SubprocessError):
        print("MyNebula capacity snapshot query or read failed", file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError):
        print("MyNebula capacity snapshot refused invalid host pool", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
