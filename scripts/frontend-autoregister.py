#!/usr/bin/env python3
"""Frontend side of MyNebula zero-touch enrolment (runs on webclip as root, via timer).

Enroll verified, tagged peers into a dedicated OpenNebula cluster for each node.
"""

import json
import re
import subprocess
import sys

TAG = "tag:nebula-node"


def run(cmd, user=None, check=True):
    if user:
        cmd = ["runuser", "-u", user, "--"] + cmd
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=check)


def pool(command, object_type):
    data = json.loads(run([command, "list", "--json"], user="oneadmin").stdout)
    container = data.get(f"{object_type}_POOL") or {}
    items = container.get(object_type) or []
    return [items] if isinstance(items, dict) else items


def named(rows, name):
    matches = [row for row in rows if row.get("NAME") == name]
    if len(matches) > 1:
        raise ValueError("OpenNebula returned an ambiguous name")
    return matches[0] if matches else None


def verified(peer, name):
    probe = run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "StrictHostKeyChecking=accept-new",
            name,
            "test -e /var/lib/mynebula/firstboot-complete && cat /var/lib/mynebula/verification.json",
        ],
        user="oneadmin",
        check=False,
    )
    if probe.returncode or len(probe.stdout) > 4096:
        return False
    try:
        report = json.loads(probe.stdout)
    except ValueError:
        return False
    checks = (
        "verified",
        "kvm",
        "oneadmin",
        "tagged_tailnet",
        "private_media_consumed",
        "update_policy",
    )
    return (
        isinstance(report, dict)
        and all(report.get(check) is True for check in checks)
        and report.get("ubuntu") == "26.04"
        and re.fullmatch(
            r"(?:[0-9]+:)?7\.4\.1(?:[+~-][A-Za-z0-9.+~:-]+)?",
            str(report.get("opennebula")),
        )
        and TAG in (peer.get("Tags") or [])
    )


def main() -> int:
    status = json.loads(run(["tailscale", "status", "--json"]).stdout)
    for peer in status.get("Peer", {}).values():
        hostname = peer.get("HostName", "")
        if (
            TAG not in (peer.get("Tags") or [])
            or not peer.get("Online")
            or peer.get("OS") != "linux"
            or not re.fullmatch(r"nebula-[0-9a-f]{12}", hostname)
        ):
            continue
        name = peer.get("DNSName", "").rstrip(".")
        if not name.startswith(hostname + ".") or not re.fullmatch(
            r"[a-z0-9.-]{1,253}", name
        ):
            continue
        host = named(pool("onehost", "HOST"), name)
        cluster = named(pool("onecluster", "CLUSTER"), hostname)
        if host is not None:
            if cluster is None or str(host["CLUSTER_ID"]) != str(cluster["ID"]):
                raise ValueError("existing host is outside its dedicated cluster")
            continue
        if not verified(peer, name):
            continue
        if cluster is None:
            run(["onecluster", "create", hostname], user="oneadmin")
            cluster = named(pool("onecluster", "CLUSTER"), hostname)
        if cluster is None or not re.fullmatch(r"[0-9]+", str(cluster["ID"])):
            raise ValueError("dedicated cluster readback differs")
        cluster_id = str(cluster["ID"])
        if any(
            str(row.get("CLUSTER_ID")) == cluster_id for row in pool("onehost", "HOST")
        ):
            raise ValueError("dedicated cluster already contains a host")
        run(
            [
                "onehost",
                "create",
                name,
                "-i",
                "kvm",
                "-v",
                "kvm",
                "--cluster",
                cluster_id,
            ],
            user="oneadmin",
        )
        host = named(pool("onehost", "HOST"), name)
        if host is None or str(host["CLUSTER_ID"]) != cluster_id:
            raise ValueError("new host was not assigned to its dedicated cluster")
        print("verified node registered in its dedicated cluster")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        print("MyNebula enrollment refused by a frontend check", file=sys.stderr)
        sys.exit(1)
