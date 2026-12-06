#!/usr/bin/env python3
"""Render the USB boot menu or patch a private per-host installer."""

from __future__ import annotations
import argparse
from pathlib import Path
import re

INSTALL_ENTRY = re.compile(r"^\s*linux(?:efi)?\s+.*?/casper/(?:hwe-)?vmlinuz(?=\s|$)")
STANDARD_KERNEL = re.compile(r"^\s*linux\s+/casper/vmlinuz(?=\s|$)", re.MULTILINE)
STANDARD_INITRD = re.compile(r"^\s*initrd\s+/casper/initrd(?=\s|$)", re.MULTILINE)

LOCAL_MENU = """set default=mynebula-local
set timeout_style=menu
set timeout=10
unset fallback

menuentry 'Boot existing disk' --id mynebula-local {
    set installer_root=$root
    set installer_prefix=$prefix
    unset installed
    if [ "$grub_platform" = efi ]; then
        if search --no-floppy --file --set=installed /EFI/ubuntu/grub.cfg; then
            if [ "$installed" != "$installer_root" ]; then
                configfile "($installed)/EFI/ubuntu/grub.cfg"
                set root=$installer_root
                set prefix=$installer_prefix
            fi
        fi
    else
        insmod part_gpt
        insmod part_msdos
        insmod ext2
        for boot_dir in /boot/grub /grub; do
            unset installed
            if search --no-floppy --file --set=installed "$boot_dir/grubenv"; then
                if [ "$installed" != "$installer_root" ]; then
                    if [ -f "($installed)$boot_dir/grub.cfg" ]; then
                        set root=$installed
                        set prefix="($installed)$boot_dir"
                        configfile "$boot_dir/grub.cfg"
                        set root=$installer_root
                        set prefix=$installer_prefix
                    fi
                fi
            fi
        done
    fi
    echo 'No local Ubuntu boot loader found. Choose a menu entry or use the firmware boot menu.'
    set timeout=-1
}

menuentry 'MyNebula install: review the target disk' --id mynebula-install {
    set gfxpayload=keep
    linux /casper/vmlinuz autoinstall mynebula.install=1 ---
    initrd /casper/initrd
}
"""


def universal_menu(contents: str) -> str:
    if not STANDARD_KERNEL.search(contents) or not STANDARD_INITRD.search(contents):
        raise ValueError("the Ubuntu installer kernel or initrd entry is absent")
    return LOCAL_MENU


def patch(contents: str) -> tuple[str, int]:
    result = []
    changed = 0
    for line in contents.splitlines(keepends=True):
        if INSTALL_ENTRY.search(line) and not re.search(r"\bautoinstall\b", line):
            newline = "\n" if line.endswith("\n") else ""
            value = line[:-1] if newline else line
            cut = value.find(" ---")
            if cut == -1:
                value += " autoinstall"
            else:
                value = value[:cut] + " autoinstall" + value[cut:]
            line = value + newline
            changed += 1
        result.append(line)
    return "".join(result), changed


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--universal", action="store_true")
    p.add_argument("grub_config")
    args = p.parse_args()
    path = Path(args.grub_config)
    contents = path.read_text(encoding="utf-8")
    if args.universal:
        try:
            path.write_text(universal_menu(contents), encoding="utf-8")
        except ValueError as error:
            raise SystemExit(f"{error}. Refusing ISO build.") from None
        return 0
    amended, count = patch(contents)
    if not count:
        raise SystemExit("No installer entry changed. Refusing ISO build.")
    path.write_text(amended, encoding="utf-8")
    print(f"Patched {count} Ubuntu installer GRUB entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
