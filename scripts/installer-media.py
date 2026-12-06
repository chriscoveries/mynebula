#!/usr/bin/env python3
"""Select a safe install target and consume the private MyNebula partition."""

from array import array
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import termios
import time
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
INSTALL_REQUEST = "mynebula.install=1"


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
    }:
        raise ValueError("unknown private.json fields")
    public_key(value.get("admin_public_key"))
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
            candidates.append((row, sysfs, info))
    if not candidates:
        raise ValueError("no eligible disk matches the approved ID_SERIAL")
    if len(candidates) != 1:
        raise ValueError("installation disk is ambiguous; supply a unique ID_SERIAL")
    row, sysfs, info = candidates[0]
    size, disk = row["size"], row["path"]
    model = (row.get("model") or info.get("ID_MODEL") or "").strip()
    if not model and (sysfs / "device/driver").resolve().name == "virtio_blk":
        model = "Virtio Block Device"
    device_number = row.get("maj:min") or ""
    if (
        type(size) is not int
        or size <= 0
        or not re.fullmatch(r"/dev/[a-zA-Z0-9_.-]+", disk)
        or not re.fullmatch(r"[ -~]{1,128}", model)
        or not re.fullmatch(r"[0-9]+:[0-9]+", device_number)
    ):
        raise ValueError("installation disk identity differs")
    return {
        "path": disk,
        "serial": serial,
        "model": model,
        "size": size,
        "device_number": device_number,
        "sysfs": str(sysfs),
    }


@contextmanager
def install_console():
    # Allocate a screen separate from the Subiquity UI. These ioctl numbers
    # are VT_OPENQRY, VT_GETSTATE, VT_ACTIVATE and VT_WAITACTIVE in linux/vt.h.
    with open("/dev/tty0", "rb", buffering=0) as control:
        active = array("H", [0, 0, 0])
        available = array("i", [0])
        fcntl.ioctl(control, 0x5603, active)
        fcntl.ioctl(control, 0x5600, available)
        tty = available[0]
        if active[0] <= 0 or tty <= 0:
            raise ValueError("no local virtual terminal is available for confirmation")
        fd = os.open(f"/dev/tty{tty}", os.O_RDWR | os.O_NOCTTY | os.O_NOFOLLOW)
        with (
            os.fdopen(fd, "r", encoding="utf-8") as source,
            os.fdopen(os.dup(fd), "w", encoding="utf-8") as output,
        ):
            fcntl.ioctl(control, 0x5606, tty)
            try:
                fcntl.ioctl(control, 0x5607, tty)
                termios.tcflush(source.fileno(), termios.TCIFLUSH)
                yield source, output
            finally:
                fcntl.ioctl(control, 0x5606, active[0])


def confirm_target(selected, source, output):
    description = (
        f"{selected['model']}, {selected['size']:,} bytes, "
        f"serial {selected['serial']} ({selected['path']})"
    )
    print(f"\n1. Install mynebula: ERASES {description}", file=output)
    print(
        "Type 1 to choose this disk. Any other input cancels.", file=output, flush=True
    )
    if source.readline(8) != "1\n":
        raise ValueError("install target was not selected")
    print(f"\nConfirm erase of {description}.", file=output)
    answer = f"ERASE {selected['serial']}"
    print(
        f"Type {answer} and press Enter to erase. Press Enter alone to cancel.",
        file=output,
        flush=True,
    )
    if source.readline(len(answer) + 2) != answer + "\n":
        raise ValueError("disk erase was not confirmed")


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


def install_seed():
    device = secret_device()
    uuid = volume_id(device)
    with mounted(device) as root:
        if (root / INSTALLED_MARK).exists():
            raise ValueError("this private volume has already armed an installation")
        seed, value_sha = read_seed(root / CONFIG)
    return device, uuid, seed, value_sha


def target_snapshot(device, serial):
    try:
        rows = json.loads(
            run(
                "lsblk",
                "--bytes",
                "--json",
                "--tree",
                "--output",
                "PATH,KNAME,TYPE,RO,RM,TRAN,SIZE,MODEL,MAJ:MIN,MOUNTPOINTS",
            )
        )["blockdevices"]
        if not isinstance(rows, list):
            raise ValueError("invalid block inventory")
        # Compare kernel device numbers, not source aliases (e.g. device-mapper).
        live_id = run("findmnt", "-n", "-o", "MAJ:MIN", "--mountpoint", "/cdrom").strip()
        if not re.fullmatch(r"[0-9]+:[0-9]+", live_id):
            raise ValueError("cannot identify a unique installer mount device")
        matches = [
            (row, child)
            for row in rows
            for child in descendants(row)
            if child["maj:min"] == live_id
        ]
        paths = {child["path"] for _, child in matches}
        # A file-backed loop device has no physical parent in lsblk's tree.
        # Do not assume its backing filesystem is on an unrelated disk.
        if any(row["type"] not in ("disk", "rom") for row, _ in matches):
            raise ValueError("installer mount has unresolved physical backing")
        if len(paths) != 1 or not all(
            isinstance(path, str) and path.startswith("/dev/") for path in paths
        ):
            raise ValueError("installer mount device missing or ambiguous in block inventory")
        return install_target(rows, device, serial, paths.pop())
    except (KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError("invalid block inventory") from None

def prepare(path):
    if INSTALL_REQUEST not in Path("/proc/cmdline").read_text().split():
        raise ValueError("select the MyNebula install entry at the boot menu")
    device, uuid, seed, value_sha = install_seed()
    if seed.get("wifi") is not None and not network_devices()[1]:
        raise ValueError("Wi-Fi configured without a detected wireless device")
    selected = target_snapshot(device, seed.get("disk_serial"))
    with install_console() as (source, output):
        confirm_target(selected, source, output)
    current_device, current_uuid, _, current_sha = install_seed()
    if (device, uuid, value_sha) != (current_device, current_uuid, current_sha):
        raise ValueError("private media changed during confirmation")
    if target_snapshot(device, seed.get("disk_serial")) != selected:
        raise ValueError("installation disk changed during confirmation")
    config = json.loads(Path("/cdrom/mynebula/autoinstall.json").read_text())
    auto = config["autoinstall"]
    auto["storage"]["layout"]["match"] = {
        "path": selected["path"],
        "serial": selected["serial"],
    }
    auto["ssh"]["authorized-keys"] = [seed["admin_public_key"]]
    wired, wireless = network_devices()
    auto["identity"]["hostname"] = hardware_hostname(wired, wireless)
    auto["network"] = {
        "version": 2,
        "ethernets": {name: dhcp(100 + offset) for offset, name in enumerate(wired)},
    }
    write(path, json.dumps(config, indent=2) + "\n")
    write(INSTALL_ID, json.dumps({"uuid": uuid, "sha256": value_sha}))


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


def stop_before_install():
    """Hold the early command on refusal; never return to Subiquity's error shell."""
    message = "MyNebula installation stopped. Remove the USB after powering off."
    print(message, file=sys.stderr, flush=True)
    try:
        with install_console() as (source, output):
            print(message, file=output)
            print("Type POWER OFF and press Enter to shut down.", file=output, flush=True)
            while True:
                reply = source.readline(32)
                if not reply:
                    break
                if reply == "POWER OFF\n":
                    try:
                        run("systemctl", "poweroff")
                        print("Power-off requested.", file=output, flush=True)
                    except (OSError, subprocess.CalledProcessError):
                        print("Power-off failed. Use the physical power button.", file=output, flush=True)
                    break
                print("Installation remains stopped. Type POWER OFF to shut down.",
                      file=output, flush=True)
            # Keep the local stop screen visible until shutdown, even after EOF.
            while True:
                time.sleep(3600)
    except (ValueError, OSError, termios.error):
        print("No local console available. Use the physical power button.",
              file=sys.stderr, flush=True)
    # No local VT: still hold the early command instead of arming installation.
    while True:
        time.sleep(3600)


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
    except (ValueError, OSError, termios.error, subprocess.CalledProcessError) as error:
        print(f"MyNebula media: {error}", file=sys.stderr)
        if sys.argv[1:] == ["prepare"]:
            stop_before_install()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
