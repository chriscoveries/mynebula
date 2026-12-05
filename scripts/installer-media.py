#!/usr/bin/env python3
"""Select a safe install target and consume the private MyNebula partition."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import subprocess
import sys
from tempfile import NamedTemporaryFile, mkdtemp


LABEL = "MYNEBCFG"
CONFIG = "private.json"
INSTALLED_MARK = "install-complete"
INSTALL_ID = Path("/run/mynebula-install.json")
RUNTIME = Path("/run/mynebula")
STATE = Path("/var/lib/mynebula")
INSTALLED = Path("/etc/mynebula")
KEY = re.compile(r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+) [A-Za-z0-9+/=]+")
SERIAL = re.compile(r"[A-Za-z0-9_.:+@-]{4,128}")


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def secret_device():
    result = subprocess.run(
        ["blkid", "-c", "/dev/null", "-o", "device", "-t", f"LABEL={LABEL}"],
        capture_output=True,
        text=True,
        check=False,
    )
    matches = result.stdout.splitlines()
    if result.returncode or len(matches) != 1:
        raise ValueError(f"expected one private {LABEL} volume")
    device = Path(matches[0]).resolve(strict=True)
    if not stat.S_ISBLK(device.stat().st_mode):
        raise ValueError("private media is not a block device")
    return str(device)


@contextmanager
def mounted(device, *, writable=False):
    options = "rw" if writable else "ro"
    path = Path(mkdtemp(prefix="mynebula-", dir="/run"))
    try:
        run(
            "mount",
            "-t",
            "vfat",
            "-o",
            options + ",nodev,nosuid,noexec,uid=0,gid=0,fmask=0177,dmask=0077",
            device,
            path,
        )
        try:
            yield path
        finally:
            run("umount", path)
    finally:
        path.rmdir()


def public_key(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError("expected an OpenSSH public key without a comment")
    # The regex checks the authorized_keys envelope; OpenSSH parses
    # the actual key blob before an approved disk may be touched.
    with NamedTemporaryFile(mode="w", encoding="ascii", suffix=".pub") as key:
        key.write(value + "\n")
        key.flush()
        try:
            parsed = subprocess.run(
                ["ssh-keygen", "-l", "-f", key.name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("OpenSSH public key validation timed out") from None
        if parsed.returncode != 0:
            raise ValueError("invalid OpenSSH public key blob")
    return value


def seed_file(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise ValueError("private.json must be a private root-owned file")
        data = stream.read(16 * 1024 + 1)
    if len(data) > 16 * 1024:
        raise ValueError("private.json is too large")
    return data


def unique_fields(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError("duplicate private.json field")
        fields[name] = value
    return fields


def read_seed(path):
    raw = seed_file(path)
    try:
        value = json.loads(raw, object_pairs_hook=unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("invalid private.json encoding or structure") from None
    if not isinstance(value, dict) or set(value) - {
        "admin_public_key",
        "frontend_oneadmin_public_key",
        "tailscale_auth_key",
        "disk_serial",
        "wifi",
        "discovery_only",
    }:
        raise ValueError("unknown private.json fields")
    public_key(value.get("admin_public_key"))
    discovery = value.get("discovery_only", False)
    if type(discovery) is not bool:
        raise ValueError("discovery_only must be a boolean")
    if discovery:
        # Discovery media cannot also carry installation authority or credentials.
        if set(value) != {"admin_public_key", "discovery_only"}:
            raise ValueError("discovery_only permits only the administrator public key")
        return value, hashlib.sha256(raw).hexdigest()
    public_key(value.get("frontend_oneadmin_public_key"))
    serial = value.get("disk_serial")
    if serial is not None and (
        not isinstance(serial, str) or not SERIAL.fullmatch(serial)
    ):
        raise ValueError("disk_serial must be an exact udev ID_SERIAL")
    auth = value.get("tailscale_auth_key")
    if auth is not None and (
        not isinstance(auth, str)
        or not re.fullmatch(r"tskey-auth-[A-Za-z0-9_-]+", auth)
    ):
        raise ValueError("invalid one-use tagged Tailscale key")
    wifi = value.get("wifi")
    if wifi is not None:
        if not isinstance(wifi, dict) or set(wifi) != {"ssid", "psk"}:
            raise ValueError("wifi requires ssid and psk")
        ssid, psk = wifi["ssid"], wifi["psk"]
        if (
            not isinstance(ssid, str)
            or not isinstance(psk, str)
            or not ssid.isprintable()
            or not psk.isprintable()
            or not 1 <= len(ssid.encode()) <= 32
            or not 8 <= len(psk) <= 63
        ):
            raise ValueError("invalid Wi-Fi settings")
    return value, hashlib.sha256(raw).hexdigest()


def properties(device):
    return dict(
        line.split("=", 1)
        for line in run(
            "udevadm", "info", "--query=property", "--name", device
        ).splitlines()
        if "=" in line
    )


def descendants(row):
    yield row
    for child in row.get("children", []):
        yield from descendants(child)


def install_target(rows, private, serial, live_media):
    # The operator's exact disk approval must exist before any storage action.
    if not isinstance(serial, str) or not SERIAL.fullmatch(serial):
        raise ValueError("installation requires an approved exact disk_serial")
    candidates = []
    for row in rows:
        if row["type"] != "disk" or row["ro"] or row["rm"] or row["tran"] == "usb":
            continue
        tree = list(descendants(row))
        if any(
            child["path"] in (private, live_media) or any(child["mountpoints"] or [])
            for child in tree
        ):
            continue
        disk = row["path"]
        info = properties(disk)
        sysfs = (Path("/sys/class/block") / row["kname"]).resolve()
        if info.get("ID_BUS") == "usb" or any(
            re.fullmatch(r"usb\d+", part) for part in sysfs.parts
        ):
            continue
        if info.get("ID_SERIAL") == serial:
            candidates.append((row["size"], disk))
    if not candidates:
        raise ValueError("no eligible disk matches the approved ID_SERIAL")
    if len(candidates) != 1:
        raise ValueError("installation disk is ambiguous; supply a unique ID_SERIAL")
    size, disk = candidates[0]
    if (
        type(size) is not int
        or size <= 0
        or not re.fullmatch(r"/dev/[a-zA-Z0-9_.-]+", disk)
    ):
        raise ValueError("installation disk identity differs")
    return {"path": disk, "serial": serial}

def network_devices():
    wired, wireless = [], []
    for path in sorted(Path("/sys/class/net").iterdir()):
        if not (path / "device").exists():
            continue
        if (path / "wireless").exists() or (path / "phy80211").exists():
            wireless.append(path.name)
        elif (path / "type").read_text().strip() == "1":
            wired.append(path.name)
    return wired, wireless


def hardware_hostname(wired, wireless, sys_root=Path("/sys")):
    # Prefer a permanent NIC address. Some boards and VMs ship a shared DMI placeholder.
    for name in (*wired, *wireless):
        interface = sys_root / "class/net" / name
        try:
            address = (interface / "address").read_text().strip().lower()
            assignment = (interface / "addr_assign_type").read_text().strip()
        except FileNotFoundError:
            continue
        if (
            assignment == "0"
            and re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", address)
            and address != "00:00:00:00:00:00"
            and not int(address[:2], 16) & 1
        ):
            return (
                "nebula-" + hashlib.sha256(f"mac:{address}".encode()).hexdigest()[:12]
            )
    serial_file = sys_root / "class/dmi/id/product_serial"
    serial = serial_file.read_text().strip().lower() if serial_file.exists() else ""
    if serial in {
        "",
        "default string",
        "none",
        "not applicable",
        "not specified",
        "system serial number",
        "to be filled by o.e.m.",
        "unknown",
    } or not re.search(r"[1-9a-z]", serial):
        raise ValueError(
            "no permanent network address or DMI serial for the node hostname"
        )
    return "nebula-" + hashlib.sha256(f"dmi:{serial}".encode()).hexdigest()[:12]


def dhcp(metric):
    return {
        "dhcp4": True,
        "optional": True,
        "dhcp4-overrides": {"route-metric": metric},
    }


def write(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    with os.fdopen(
        os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode),
        "w",
    ) as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def volume_id(device):
    volume = run("blkid", "-s", "UUID", "-o", "value", device).strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}", volume):
        raise ValueError("private media has no FAT volume ID")
    return volume


def live_wired_dhcp(wired):
    """Configure DHCP in the live runtime only."""
    if not wired:
        raise ValueError("live discovery requires a detected wired interface")
    # Distinct early-sorting IDs avoid inheriting cloud-init fields and
    # take precedence over ordinary interface-name or fallback alias IDs.
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name) for name in wired):
        raise ValueError("unsupported wired interface name")
    config = {"network": {"version": 2, "ethernets": {
        "00-mynebula-" + name: dhcp(100 + offset) | {
            "renderer": "networkd", "match": {"name": name}}
        for offset, name in enumerate(wired)
    }}}
    write(Path("/run/netplan/99-mynebula-live.yaml"), json.dumps(config) + "\n")
    run("netplan", "apply")


def ensure_live_user():
    """Provide the documented live administrator before Subiquity creates one."""
    try:
        run("id", "-u", "ubuntu")
        return
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
    # Native useradd defaults to a locked password. Never set or unlock one.
    run("useradd", "--create-home", "--user-group", "--shell", "/bin/bash", "ubuntu")
    rule = "ubuntu ALL=(ALL) NOPASSWD: ALL\n"
    candidate = Path("/run/mynebula-live-sudoers")
    write(candidate, rule, mode=0o440)
    run("visudo", "-cf", str(candidate))
    write(Path("/etc/sudoers.d/90-mynebula-live"), rule, mode=0o440)


def live_discovery(public, wired):
    """Configure the existing live SSH server, then hold Subiquity before storage."""
    if not wired:
        raise ValueError("live discovery requires a detected wired interface")
    ensure_live_user()
    # Socket activation may not yet have created ssh.service RuntimeDirectory.
    # sshd -t must work before any listener is restarted or extra links enabled.
    run("install", "-d", "-o", "root", "-g", "root", "-m", "0755", "/run/sshd")
    # A live image may not yet have its default host keys. Generate missing
    # keys only; never rotate existing keys or change the host trust policy.
    run("ssh-keygen", "-A")
    # The key is public and must be readable by the unprivileged sshd auth check.
    key = Path("/run/mynebula-live-authorized-keys")
    candidate = Path("/run/mynebula-live-sshd.conf")
    config = (
        "UsePAM yes\n"
        "AllowUsers ubuntu\n"
        "PermitRootLogin no\n"
        "PubkeyAuthentication yes\n"
        "AuthenticationMethods publickey\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "DisableForwarding yes\n"
        "AuthorizedKeysFile " + str(key) + "\n"
    )
    write(key, public + "\n", mode=0o644)
    write(candidate, config)
    # Standalone config avoids include ordering and existing Match overrides.
    run("/usr/sbin/sshd", "-t", "-f", str(candidate))
    write(Path("/etc/ssh/sshd_config"), config)
    run("systemctl", "restart", "ssh.service")
    run("systemctl", "is-active", "--quiet", "ssh.service")
    # Do not bring up additional wired links until key-only SSH is active.
    live_wired_dhcp(wired)
    print("MyNebula live LAN discovery: SSH configured; waiting for wired IPv4.",
          flush=True)
    # Wait for any selected physical link, not for every unplugged port.
    # No timeout: the installer stays held even if DHCP never arrives.
    run("/usr/lib/systemd/systemd-networkd-wait-online", "--any", "--ipv4",
        "--timeout=0", *(f"--interface={name}:routable" for name in wired))
    print("MyNebula live LAN discovery: wired IPv4 online; SSH key-only as ubuntu; installation held.",
          flush=True)
    # No resume file or remote trigger: a new explicitly approved seed and
    # fresh boot are required. If this function exits, prepare still refuses.
    while True:
        time.sleep(3600)


def prepare(path):
    device = secret_device()
    with mounted(device) as root:
        if (root / INSTALLED_MARK).exists():
            raise ValueError("this private volume has already armed an installation")
        seed, value_sha = read_seed(root / CONFIG)
    wired, wireless = network_devices()
    if seed.get("discovery_only"):
        live_discovery(seed["admin_public_key"], wired)
        raise ValueError("live discovery cannot resume installation")
    if seed.get("wifi") is not None and not wireless:
        raise ValueError("Wi-Fi configured without a detected wireless device")
    rows = json.loads(
        run(
            "lsblk",
            "--bytes",
            "--json",
            "--tree",
            "--output",
            "PATH,KNAME,TYPE,RO,RM,TRAN,SIZE,MOUNTPOINTS",
        )
    )["blockdevices"]
    live_media = run("findmnt", "-n", "-o", "SOURCE", "--mountpoint", "/cdrom").strip()
    live_media = str(Path(live_media).resolve())
    selected = install_target(rows, device, seed.get("disk_serial"), live_media)
    config = json.loads(Path("/cdrom/mynebula/autoinstall.json").read_text())
    auto = config["autoinstall"]
    auto["storage"]["layout"]["match"] = selected
    auto["ssh"]["authorized-keys"] = [seed["admin_public_key"]]
    auto["identity"]["hostname"] = hardware_hostname(wired, wireless)
    auto["network"] = {
        "version": 2,
        "ethernets": {name: dhcp(100 + offset) for offset, name in enumerate(wired)},
    }
    write(path, json.dumps(config, indent=2) + "\n")
    write(INSTALL_ID, json.dumps({"uuid": volume_id(device), "sha256": value_sha}))


def mark_installed():
    expected = json.loads(INSTALL_ID.read_text())
    device = secret_device()
    if volume_id(device) != expected["uuid"]:
        raise ValueError("private volume changed during installation")
    with mounted(device, writable=True) as root:
        raw = seed_file(root / CONFIG)
        if hashlib.sha256(raw).hexdigest() != expected["sha256"]:
            raise ValueError("private file changed during installation")
        (root / INSTALLED_MARK).touch(exist_ok=False)


def stage():
    device = secret_device()
    with mounted(device) as root:
        seed, value_sha = read_seed(root / CONFIG)
    if seed.get("discovery_only"):
        raise ValueError("discovery-only media cannot provision an installed node")
    auth = seed.get("tailscale_auth_key")
    wifi = seed.get("wifi")
    if wifi is not None:
        ssid, psk = wifi["ssid"], wifi["psk"]
        _, wireless = network_devices()
        if not wireless:
            raise ValueError("Wi-Fi configured without a detected wireless device")
        settings = {
            "network": {
                "version": 2,
                "wifis": {
                    name: dhcp(600 + offset)
                    | {"access-points": {ssid: {"password": psk}}}
                    for offset, name in enumerate(wireless)
                },
            }
        }
        # JSON is valid YAML. Keep the durable Wi-Fi credential private.
        write(Path("/etc/netplan/70-mynebula-wifi.yaml"), json.dumps(settings) + "\n")
    write(
        INSTALLED / "frontend-oneadmin.pub", seed["frontend_oneadmin_public_key"] + "\n"
    )
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    if auth is not None:
        write(RUNTIME / "auth.key", auth + "\n")
    write(
        STATE / "private-media.json",
        json.dumps({"uuid": volume_id(device), "sha256": value_sha}),
    )


def consume():
    expected = json.loads((STATE / "private-media.json").read_text())
    device = secret_device()
    if volume_id(device) != expected["uuid"]:
        raise ValueError("private volume changed since enrollment")
    with mounted(device, writable=True) as root:
        secret = root / CONFIG
        try:
            raw = seed_file(secret)
        except FileNotFoundError:
            pass
        else:
            if hashlib.sha256(raw).hexdigest() != expected["sha256"]:
                raise ValueError("private file changed since enrollment")
            run("shred", "--iterations=1", "--zero", "--remove", str(secret))
    write(STATE / "private-media-consumed", "verified\n")
    (STATE / "private-media.json").unlink(missing_ok=True)


def main():
    try:
        match sys.argv[1:]:
            case ["prepare"]:
                prepare(Path("/autoinstall.yaml"))
            case ["stage"]:
                stage()
            case ["mark-installed"]:
                mark_installed()
            case ["consume"]:
                consume()
            case _:
                raise ValueError(
                    "usage: installer-media.py prepare|mark-installed|stage|consume"
                )
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"MyNebula media: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
