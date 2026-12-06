#!/usr/bin/env python3
"""Reconcile one operator-approved native LXC node on the frontend."""

import argparse
import base64
import binascii
import fcntl
import hashlib
import hmac
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

TAG = "tag:nebula-node"
NODE = re.compile(r"nebula-[0-9a-f]{12}")
ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")
TAILNET_INTERFACE = "tailscale0"
READINESS = (
    "systemctl is-active --quiet lxcfs.service && "
    "findmnt -rn --mountpoint /var/lib/lxcfs -o FSTYPE | grep -Fxq fuse.lxcfs && "
    "timeout 5 grep -q '^MemTotal:' /var/lib/lxcfs/proc/meminfo && "
    "cat /var/lib/mynebula/verification.json"
)


class Refused(ValueError):
    """A fixed diagnostic safe for the operator receipt."""


def run(cmd, user=None, check=True):
    if user:
        cmd = ["runuser", "-u", user, "--"] + cmd
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=check)


def unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("ambiguous JSON")
        result[name] = value
    return result


def read_private(path, maximum, forbidden_mode):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0
            or info.st_nlink != 1
            or info.st_mode & forbidden_mode
        ):
            raise ValueError("invalid root file custody")
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("oversized root file")
    return data


def approval(path, selected):
    try:
        record = json.loads(
            read_private(path, 4096, 0o022), object_pairs_hook=unique_fields
        )
    except (OSError, ValueError, RecursionError):
        raise Refused("approved-record-unverified") from None
    if (
        not isinstance(record, dict)
        or set(record) != {"node", "node_id", "state", "fingerprint", "tailnet_address"}
        or record["node"] != selected
        or record["state"] != "approved"
        or not isinstance(record["node_id"], str)
        or not ID.fullmatch(record["node_id"])
        or not isinstance(record["fingerprint"], str)
        or not FINGERPRINT.fullmatch(record["fingerprint"])
    ):
        raise Refused("approved-record-unverified")
    try:
        address = str(IPv4Address(record["tailnet_address"]))
    except ValueError:
        raise Refused("approved-record-address-invalid") from None
    if address != record["tailnet_address"]:
        raise Refused("approved-record-address-invalid")
    return record


def tailnet_route(address):
    routes = json.loads(run(["ip", "-j", "-4", "route", "get", address]).stdout)
    if len(routes) != 1 or routes[0].get("dev") != TAILNET_INTERFACE:
        raise Refused("tailnet-route-unverified")


def peer_address(record):
    status = json.loads(
        run(["tailscale", "status", "--json"]).stdout, object_pairs_hook=unique_fields
    )
    peers = [
        peer
        for peer in (status.get("Peer") or {}).values()
        if peer.get("ID") == record["node_id"]
    ]
    if status.get("BackendState") != "Running" or len(peers) != 1:
        raise Refused("approved-device-unavailable")
    peer = peers[0]
    if (
        peer.get("InNetworkMap") is not True
        or peer.get("Online") is not True
        or peer.get("Expired") is True
        or peer.get("OS") != "linux"
        or peer.get("HostName") != record["node"]
        or not isinstance(peer.get("Tags"), list)
        or TAG not in peer["Tags"]
    ):
        raise Refused("approved-device-identity-differs")
    address = record["tailnet_address"]
    if (
        not isinstance(peer.get("TailscaleIPs"), list)
        or address not in peer["TailscaleIPs"]
    ):
        raise Refused("approved-device-address-differs")
    tailnet_route(address)
    return address


def scanned_key(address, fingerprint):
    scan = run(["ssh-keyscan", "-T", "5", "-t", "ed25519", address], check=False)
    if scan.returncode or len(scan.stdout) > 4096:
        raise Refused("host-key-unverified")
    rows = [
        line.split() for line in scan.stdout.splitlines() if not line.startswith("#")
    ]
    if len(rows) != 1 or len(rows[0]) != 3 or rows[0][:2] != [address, "ssh-ed25519"]:
        raise Refused("host-key-unverified")
    blob = rows[0][2]
    try:
        contents = base64.b64decode(blob, validate=True)
    except binascii.Error:
        raise Refused("host-key-unverified") from None
    if len(contents) != 51 or not contents.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0 "):
        raise Refused("host-key-unverified")
    actual = "SHA256:" + base64.b64encode(
        hashlib.sha256(contents).digest()
    ).decode().rstrip("=")
    if not hmac.compare_digest(actual, fingerprint):
        raise Refused("host-key-mismatch")
    return f"ssh-ed25519 {blob}"


def verified(address, key):
    # oneadmin can read this root-owned pin but cannot replace it.
    with TemporaryDirectory(prefix="mynebula-pin-", dir="/run") as directory:
        pin = Path(directory) / "known_hosts"
        pin.write_text(f"{address} {key}\n", encoding="ascii")
        pin.chmod(0o644)
        Path(directory).chmod(0o755)
        probe = run(
            [
                "ssh",
                "-F",
                "/dev/null",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "UpdateHostKeys=no",
                "-o",
                "HostKeyAlgorithms=ssh-ed25519",
                "-o",
                f"BindInterface={TAILNET_INTERFACE}",
                "-o",
                "GlobalKnownHostsFile=/dev/null",
                "-o",
                f"UserKnownHostsFile={pin}",
                address,
                READINESS,
            ],
            user="oneadmin",
            check=False,
        )
    return ready_report(probe)


def ready_report(probe):
    if probe.returncode or len(probe.stdout) > 4096:
        return False
    try:
        report = json.loads(probe.stdout, object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        return False
    checks = ("local_verified", "lxc", "oneadmin", "update_policy")
    # Local readiness can be reported while device approval is pending.
    return (
        isinstance(report, dict)
        and all(report.get(check) is True for check in checks)
        and report.get("driver") == "lxc"
        and report.get("ubuntu") == "26.04"
        and report.get("opennebula") == "7.4.1-1"
    )


def check_native_policy(address, home, configuration):
    options = dict(
        line.split(None, 1) for line in configuration.splitlines() if " " in line
    )
    required = {
        "user": "oneadmin",
        "hostname": address,
        "port": "22",
        "bindinterface": TAILNET_INTERFACE,
        "hostkeyalgorithms": "ssh-ed25519",
        "globalknownhostsfile": "/dev/null",
        "stricthostkeychecking": "true",
        "updatehostkeys": "false",
        "verifyhostkeydns": "false",
        "controlmaster": "false",
    }
    no_override = (
        "bindaddress",
        "hostkeyalias",
        "knownhostscommand",
        "proxycommand",
        "proxyjump",
        "controlpath",
    )
    if (
        any(options.get(name) != value for name, value in required.items())
        or any(options.get(name, "none") != "none" for name in no_override)
        or options.get("userknownhostsfile")
        not in {
            "~/.ssh/known_hosts",
            str(home / ".ssh" / "known_hosts"),
        }
    ):
        raise Refused("opennebula-ssh-policy-differs")


def native_policy(address):
    # OpenNebula's native driver invokes ssh as oneadmin without a separate config.
    home = Path(pwd.getpwnam("oneadmin").pw_dir)
    configuration = run(["ssh", "-G", "-n", address], user="oneadmin").stdout
    check_native_policy(address, home, configuration)


def pin_for_opennebula(name, key, *, install):
    # Keep the verified pin in OpenNebula's existing oneadmin SSH store.
    # The command runs with oneadmin's filesystem privileges.
    result = run(
        [
            "sh",
            "-ec",
            """
umask 077
file="$HOME/.ssh/known_hosts"
test -d "$HOME/.ssh"
test ! -L "$file"
if [ ! -e "$file" ]; then
    test "$3" = install
    : >"$file"
fi
test -f "$file"
test -r "$file"
entry="$1 $2"
present=$(ssh-keygen -F "$1" -f "$file" | sed '/^#/d')
if [ -z "$present" ]; then
    test "$3" = install
    test -w "$file"
    printf '\n%s\n' "$entry" >> "$file"
elif [ "$present" != "$entry" ]; then
    exit 1
fi
""",
            "mynebula-pin",
            name,
            key,
            "install" if install else "verify",
        ],
        user="oneadmin",
        check=False,
    )
    if result.returncode:
        raise Refused("opennebula-host-pin-conflict")


def native_ready(address, key):
    native_policy(address)
    pin_for_opennebula(address, key, install=False)
    if not ready_report(
        run(["ssh", "-n", address, READINESS], user="oneadmin", check=False)
    ):
        raise Refused("opennebula-pinned-node-not-ready")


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


def reconcile(args):
    record = approval(args.approved_record, args.only_node)
    address = peer_address(record)
    key = scanned_key(address, record["fingerprint"])
    if not verified(address, key):
        raise Refused("pinned-node-not-ready")
    native_policy(address)

    def require_approval():
        if approval(args.approved_record, args.only_node) != record:
            raise Refused("approved-record-changed")

    def recheck():
        peer_address(record)
        native_ready(address, key)
        require_approval()

    host = named(pool("onehost", "HOST"), address)
    cluster = named(pool("onecluster", "CLUSTER"), args.only_node)
    if host is not None:
        if cluster is None or str(host["CLUSTER_ID"]) != str(cluster["ID"]):
            raise Refused("existing-host-cluster-differs")
        if host.get("IM_MAD") != "lxc" or host.get("VM_MAD") != "lxc":
            raise Refused("existing-host-driver-differs")
        recheck()
        return 0 if str(host.get("STATE")) == "2" else 1

    require_approval()
    pin_for_opennebula(address, key, install=True)
    if cluster is None:
        recheck()
        run(["onecluster", "create", args.only_node], user="oneadmin")
        cluster = named(pool("onecluster", "CLUSTER"), args.only_node)
    if cluster is None or not re.fullmatch(r"[0-9]+", str(cluster["ID"])):
        raise Refused("dedicated-cluster-unverified")
    cluster_id = str(cluster["ID"])
    if any(str(row.get("CLUSTER_ID")) == cluster_id for row in pool("onehost", "HOST")):
        raise Refused("dedicated-cluster-occupied")
    recheck()
    run(
        [
            "onehost",
            "create",
            address,
            "-i",
            "lxc",
            "-v",
            "lxc",
            "--cluster",
            cluster_id,
        ],
        user="oneadmin",
    )
    host = named(pool("onehost", "HOST"), address)
    if (
        host is None
        or str(host["CLUSTER_ID"]) != cluster_id
        or host.get("IM_MAD") != "lxc"
        or host.get("VM_MAD") != "lxc"
    ):
        raise Refused("new-host-readback-differs")
    print("Approved node registered in its dedicated native LXC cluster.")
    return 0 if str(host.get("STATE")) == "2" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only-node", required=True, help="exact generated node name")
    parser.add_argument("--approved-record", type=Path, required=True)
    args = parser.parse_args()
    if not NODE.fullmatch(args.only_node):
        parser.error("--only-node requires an exact generated node name")
    if os.geteuid() != 0:
        raise Refused("frontend-root-required")
    fd = os.open(
        "/run/mynebula-enroll.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600
    )
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return reconcile(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Refused as error:
        print(f"MyNebula enrollment refused: {error}", file=sys.stderr)
        sys.exit(1)
    except (
        AttributeError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ):
        print("MyNebula enrollment refused by a frontend check", file=sys.stderr)
        sys.exit(1)
