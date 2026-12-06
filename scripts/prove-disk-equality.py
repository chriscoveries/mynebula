#!/usr/bin/env python3
"""Compare trusted, offline disposable VM disk images without modifying them."""
import argparse
import json
from pathlib import Path
import stat
import subprocess
import sys


def image_path(value):
    path = Path(value)
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("expected an ordinary fixture image file")
    return path.resolve(strict=True)


def qemu(*args):
    return subprocess.run(["qemu-img", *args], check=True,
                          capture_output=True, text=True).stdout


def metadata(path, fmt):
    info = json.loads(qemu("info", "-f", fmt, "--output=json", str(path)))
    size = info["virtual-size"]
    detail = info.get("format-specific", {}).get("data", {})
    if (info["format"] != fmt or type(size) is not int or size <= 0
            or size % 512 or (fmt == "raw" and path.stat().st_size != size)
            or info.get("backing-filename") or info.get("full-backing-filename")
            or "data-file" in detail or detail.get("data-file-raw") or info.get("encrypted")
            or info.get("dirty-flag") or detail.get("corrupt")):
        raise ValueError("expected a clean standalone disk image")
    return size


def stamp(path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def compare(before, after, before_format, after_format):
    before, after = image_path(before), image_path(after)
    old, new = stamp(before), stamp(after)
    if old[:2] == new[:2]:
        raise ValueError("baseline and candidate must be distinct files")
    size = metadata(before, before_format)
    if metadata(after, after_format) != size:
        raise ValueError("virtual disk size changed")
    # Non-strict compare ignores host allocation differences. The explicit
    # virtual-size check above prevents acceptance of appended zero sectors.
    # Never use -U: images must be offline and normally locked.
    version = qemu("--version").splitlines()[0]
    qemu("compare", "-f", before_format, "-F", after_format,
         str(before), str(after))
    if stamp(before) != old or stamp(after) != new:
        raise ValueError("fixture changed during comparison")
    return {"schema_version": 1, "virtual_size_bytes": size,
            "before_format": before_format, "after_format": after_format,
            "guest_sectors_equal": True, "qemu_img_version": version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-format", required=True, choices=("raw", "qcow2"))
    parser.add_argument("--after-format", required=True, choices=("raw", "qcow2"))
    parser.add_argument("before")
    parser.add_argument("after")
    args = parser.parse_args()
    try:
        receipt = compare(args.before, args.after, args.before_format,
                          args.after_format)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            subprocess.CalledProcessError):
        print("Disk equality proof failed or could not be established.", file=sys.stderr)
        return 1
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
