#!/usr/bin/env python3
"""Verify CI installer directory or original ZIP against independently obtained expected values."""
import argparse
import hashlib
from pathlib import Path
import re
import stat
import sys
import zipfile


ISO = "nebula-universal-confirm-install.iso"
ARTIFACT_FILES = {ISO, "build-receipt.txt", "installer.sha256",
                  "build-packages.tsv", "apt-index-uris.txt", "wifi-packages.sha256"}


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected regular artifact file")
    return path


def small_text(opener, name):
    with opener(name) as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("oversized metadata")
    return data.decode("ascii")


def verify(opener, commit, digest):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("expected full source commit SHA")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("expected full ISO SHA-256")
    lines = small_text(opener, "build-receipt.txt").splitlines()
    for key, expected in (("source_commit", commit),
                          ("first_iso_sha256", digest),
                          ("repeat_iso_sha256", digest)):
        values = [line[len(key) + 1:] for line in lines
                  if line.startswith(key + "=")]
        if values != [expected]:
            raise ValueError("missing, duplicate or mismatched " + key)
    if small_text(opener, "installer.sha256") != f"{digest}  {ISO}\n":
        raise ValueError("unexpected installer checksum manifest")
    with opener(ISO) as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError("ISO digest mismatch")


def verify_archive(path, commit, digest, archive_digest):
    if not re.fullmatch(r"[0-9a-f]{64}", archive_digest):
        raise ValueError("expected full ZIP SHA-256")
    # Verify the outer artifact before parsing its directory or reading members.
    with regular(path).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != archive_digest:
            raise ValueError("ZIP digest mismatch")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            members = archive.infolist()
            if (len(members) != len(ARTIFACT_FILES)
                    or {entry.filename for entry in members} != ARTIFACT_FILES):
                raise ValueError("unexpected or duplicate ZIP members")
            for entry in members:
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if (kind not in (0, stat.S_IFREG) or entry.is_dir()
                        or entry.flag_bits & 1):
                    raise ValueError("expected unencrypted regular ZIP members")
            verify(archive.open, commit, digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path, help="extracted directory or original CI ZIP")
    parser.add_argument("--zip-sha256", help="independently obtained ZIP digest (required for ZIP)")
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--iso-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.zip_sha256 is not None:
            verify_archive(args.artifact, args.source_commit, args.iso_sha256,
                           args.zip_sha256)
        else:
            if not args.artifact.is_dir():
                raise ValueError("ZIP verification requires --zip-sha256")
            verify(lambda name: regular(args.artifact / name).open("rb"),
                   args.source_commit, args.iso_sha256)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"Installer verification failed: {exc}", file=sys.stderr)
        return 1
    prefix = "Verified ZIP checksum, " if args.zip_sha256 is not None else "Verified "
    print(prefix + "ISO checksum and matching CI receipt; signature not verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
