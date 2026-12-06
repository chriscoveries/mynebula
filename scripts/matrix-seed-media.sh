#!/bin/bash
# Build seeded disposable media for the USB VM matrix (docs/usb-vm-matrix.md).
# Run as root on the front end. The pristine ISO is never modified.
#   matrix-seed-media.sh <iso> <expected-iso-sha256> <out.img> < private.json
# private.json arrives on stdin (local rows: admin and front-end public keys only).
# <out.img> must not exist; it is created exclusively inside a root-owned directory
# that no one else can write.
set -euo pipefail
umask 077
[ "$#" -eq 3 ] || { echo "usage: $0 <iso> <sha256> <out.img> < private.json" >&2; exit 2; }
iso=$1 want=$2 out=$3

[ -f "$iso" ] && [ ! -L "$iso" ] || { echo "ISO must be a regular file, not a link" >&2; exit 1; }
[[ $want =~ ^[0-9a-f]{64}$ ]] || { echo "expected a 64-hex SHA-256" >&2; exit 1; }
case $out in /*) ;; *) echo "output path must be absolute" >&2; exit 1 ;; esac
dir=$(dirname -- "$out")
[ -d "$dir" ] && [ ! -L "$dir" ] || { echo "output directory must be a real directory" >&2; exit 1; }
[ "$(stat -c %u -- "$dir")" = 0 ] || { echo "output directory must be owned by root" >&2; exit 1; }
[ $(( 0$(stat -c %a -- "$dir") & 022 )) -eq 0 ] || { echo "output directory must not be group/other writable" >&2; exit 1; }
if [ -e "$out" ] || [ -L "$out" ]; then echo "refusing: $out already exists" >&2; exit 1; fi

echo "$want  $iso" | sha256sum -c -
seed=$(mktemp)
loop="" mnt=""
cleanup() {
  [ -n "$mnt" ] && { umount "$mnt" 2>/dev/null || true; rmdir "$mnt" 2>/dev/null || true; }
  [ -n "$loop" ] && { losetup -d "$loop" 2>/dev/null || true; }
  rm -f "$seed"
}
trap cleanup EXIT
cat > "$seed"
python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' "$seed"

# conv=excl fails if the destination appeared after the check above.
dd if="$iso" of="$out" bs=4M conv=excl,fsync status=none
[ -f "$out" ] && [ ! -L "$out" ] || { echo "output is not a regular file" >&2; exit 1; }

loop=$(losetup --find --show -P "$out")
case $loop in /dev/loop[0-9]*) ;; *) echo "unexpected loop device: $loop" >&2; exit 1 ;; esac
udevadm settle
for _ in 1 2 3 4 5; do [ -b "${loop}p3" ] && break; sleep 1; done
[ "$(blkid -s LABEL -o value "${loop}p3")" = MYNEBCFG ] || { echo "partition 3 is not MYNEBCFG" >&2; exit 1; }
mnt=$(mktemp -d)
mount -o uid=0,gid=0,fmask=0177,dmask=0077 "${loop}p3" "$mnt"
install -m 0600 "$seed" "$mnt/private.json"
sync
echo "pristine $(sha256sum "$iso" | cut -c1-16)  seeded (after unmount below)"
umount "$mnt"; rmdir "$mnt"; mnt=""
losetup -d "$loop"; loop=""
echo "seeded $(sha256sum "$out" | cut -c1-16)"
