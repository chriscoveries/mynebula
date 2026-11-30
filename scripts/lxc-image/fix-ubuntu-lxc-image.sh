#!/usr/bin/env bash
# Repair an OpenNebula LXC marketplace image (raw ext4) in place, on the LXC
# host, as root. Found 2026-11-30 on image 4 (ubuntu-26.10-lxc, app 192):
#  - dbus and one-context ship unpacked but not configured;
#  - systemd's first-boot preset-all enables one-context-reconfigure-delayed
#    in multi-user.target, which with one-context.service (After=multi-user)
#    makes an ordering cycle: boot never finishes, hostname stays LXCNAME.
#    one-context-reconfigure and -force (also WantedBy multi-user, After
#    one-context) form the same cycle; systemd drops their jobs, noisily.
# Fix: configure the packages in a chroot (no services started) and ship a
# preset that keeps those three out of multi-user (the per-minute
# one-context-reconfigure.timer still runs reconfigure; force is manual).
# A sparse backup is kept beside the image. Usage: fix-ubuntu-lxc-image.sh IMAGE_FILE
set -Eeuo pipefail
img=$1
[[ $EUID == 0 && -f $img ]] || { echo 'run as root with the image file' >&2; exit 1; }
fuser -s "$img" && { echo 'image file is in use' >&2; exit 1; }
backup="$img.prev-$(date -u +%Y%m%dT%H%M%SZ)"
cp --sparse=always --preserve=all -- "$img" "$backup"
mnt=$(mktemp -d)
cleanup() {
    rm -f -- "$mnt/usr/sbin/policy-rc.d"
    for d in dev/pts dev sys proc; do umount "$mnt/$d" 2>/dev/null || true; done
    umount "$mnt" 2>/dev/null || true; rmdir "$mnt"
}
trap cleanup EXIT
mount -o loop "$img" "$mnt"
for d in proc sys dev dev/pts; do mount --bind "/$d" "$mnt/$d"; done
printf '#!/bin/sh\nexit 101\n' > "$mnt/usr/sbin/policy-rc.d"; chmod 0755 "$mnt/usr/sbin/policy-rc.d"
chroot "$mnt" env DEBIAN_FRONTEND=noninteractive PATH=/usr/sbin:/usr/bin:/sbin:/bin dpkg --configure -a
install -d -m 0755 "$mnt/etc/systemd/system-preset"
units=(one-context-reconfigure-delayed.service one-context-reconfigure.service one-context-force.service)
printf 'disable %s\n' "${units[@]}" > "$mnt/etc/systemd/system-preset/10-one-context-delayed.preset"
chroot "$mnt" systemctl disable "${units[@]}" 2>/dev/null || true
[[ -z $(chroot "$mnt" dpkg --audit) ]] || { echo 'dpkg --audit still reports packages' >&2; exit 1; }
[[ ! -e $mnt/etc/systemd/system/multi-user.target.wants/one-context-reconfigure-delayed.service ]]
echo "fixed $img; backup $backup"
