#!/bin/bash
# Build seeded disposable media for the USB VM matrix (docs/usb-vm-matrix.md).
# Run as root on the front end. The pristine ISO is never modified.
#   matrix-seed-media.sh <iso> <expected-iso-sha256> <out.img> < private.json
# private.json arrives on stdin (local rows: admin and front-end public keys only).
set -euo pipefail
umask 077
iso=$1 want=$2 out=$3
echo "$want  $iso" | sha256sum -c -
seed=$(mktemp); trap 'rm -f "$seed"' EXIT
cat > "$seed"
python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' "$seed"
cp --reflink=auto "$iso" "$out"
loop=$(losetup --find --show -P "$out")
mnt=$(mktemp -d)
trap 'umount "$mnt" 2>/dev/null || true; losetup -d "$loop" 2>/dev/null || true; rmdir "$mnt" 2>/dev/null || true; rm -f "$seed"' EXIT
udevadm settle
for _ in 1 2 3 4 5; do [ -b "${loop}p3" ] && break; sleep 1; done
[ "$(blkid -s LABEL -o value "${loop}p3")" = MYNEBCFG ] || { echo "partition 3 is not MYNEBCFG" >&2; exit 1; }
mount -o uid=0,gid=0,fmask=0177,dmask=0077 "${loop}p3" "$mnt"
install -m 0600 "$seed" "$mnt/private.json"
sync
umount "$mnt"
losetup -d "$loop"
echo "pristine $(sha256sum "$iso" | cut -c1-16)  seeded $(sha256sum "$out" | cut -c1-16)"
