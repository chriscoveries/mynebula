#!/usr/bin/env python3
"""Verify extracted CI installer against independently obtained expected values."""
import argparse
import hashlib
from pathlib import Path
import re
import stat
import sys


ISO = "nebula-universal-confirm-install.iso"


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected regular artifact file")
    return path


def small_text(path):
    with regular(path).open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("oversized metadata")
    return data.decode("ascii")


def verify(directory, commit, digest):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected full source commit SHA")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("expected full ISO SHA-256")
    lines = small_text(directory / "build-receipt.txt").splitlines()
    for key, expected in (("source_commit", commit),
                          ("first_iso_sha256", digest),
                          ("repeat_iso_sha256", digest)):
        values = [line[len(key) + 1:] for line in lines
                  if line.startswith(key + "=")]
        if values != [expected]:
            raise ValueError("missing, duplicate or mismatched " + key)
    if small_text(directory / "installer.sha256") != f"{digest}  {ISO}\n":
        raise ValueError("unexpected installer checksum manifest")
    with regular(directory / ISO).open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError("ISO digest mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--iso-sha256", required=True)
    args = parser.parse_args()
    try:
        verify(args.directory, args.source_commit, args.iso_sha256)
    except (OSError, ValueError) as exc:
        print(f"Installer verification failed: {exc}", file=sys.stderr)
        return 1
    print("Verified ISO checksum and matching CI receipt; signature not verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
