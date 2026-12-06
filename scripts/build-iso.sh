#!/usr/bin/env bash
# Patch GRUB and embed autoinstall.yaml without rebuilding the original ISO tree.
set -Eeuo pipefail
usage() {
  cat >&2 <<'EOF'
Usage:
  bash scripts/build-iso.sh --universal ORIGINAL_UBUNTU_26.04_SERVER.iso \
    build/nebula-universal-confirm-install.iso --yes-i-understand-disks-will-be-erased
  bash scripts/build-iso.sh ORIGINAL_UBUNTU_26.10_SERVER.iso \
    build/HOST/autoinstall.yaml build/HOST/HOST-AUTO-WIPES.iso \
    --yes-i-understand-disks-will-be-erased

Test in a disposable VM first. The universal ISO requires local confirmation.
The private per-host mode can wipe its configured disk without a prompt.
Requires xorriso and Python 3.
EOF
}
if [[ $# -ne 4 || "$4" != "--yes-i-understand-disks-will-be-erased" ]]; then
  usage; exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ "$1" == --universal ]]; then
  BASE="$(realpath -e "$2")"
  OUT="$(realpath -m "$3")"
  [[ -f "$BASE" && "$OUT" == *confirm-install.iso && ! -e "$OUT" ]] || { usage; exit 2; }
  . /etc/os-release
  [[ "$ID" == ubuntu && "$VERSION_ID" == 26.04 && "$(dpkg --print-architecture)" == amd64 ]] || {
    echo 'Universal build requires an Ubuntu 26.04 amd64 build VM' >&2; exit 2;
  }
  umask 077
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  mkdir -p "$(dirname "$OUT")" "$TMP/media/wifi-offline/partial"
  xorriso -osirrox on -indev "$BASE" \
    -extract /.disk/info "$TMP/base-info" -extract /boot/grub/grub.cfg "$TMP/grub.cfg"
  grep -Eq '^Ubuntu-Server 26\.04([.[:space:]]|$).*amd64' "$TMP/base-info"
  chmod u+w "$TMP/grub.cfg"
  python3 "$SCRIPT_DIR/patch-grub.py" --universal "$TMP/grub.cfg"
  grub-script-check "$TMP/grub.cfg"
  python3 "$SCRIPT_DIR/render-autoinstall.py" --universal --output "$TMP/media/autoinstall.json"
  cp "$SCRIPT_DIR"/{installer-media.py,firstboot-node.sh,apply-host-policy.sh,verify-node.sh,verify-installer-units.sh,mynebula-firstboot.service} "$TMP/media/"
  cp "$SCRIPT_DIR"/../config/{52mynebula-unattended,99-mynebula.conf,90-mynebula-admin} "$TMP/media/"
  unit_root=$TMP/unit-root
  install -d "$unit_root"/{usr/lib/systemd,etc/systemd/system,usr/local/sbin}
  cp -a /usr/lib/systemd/system "$unit_root/usr/lib/systemd/"
  cp -a /etc/systemd/system/. "$unit_root/etc/systemd/system/"
  install -m 0644 "$TMP/media/mynebula-firstboot.service" "$unit_root/etc/systemd/system/"
  install -m 0755 "$TMP/media/firstboot-node.sh" "$unit_root/usr/local/sbin/mynebula-firstboot.sh"
  systemctl --root="$unit_root" enable mynebula-firstboot.service
  bash "$TMP/media/verify-installer-units.sh" "$unit_root"
  visudo -cf "$TMP/media/90-mynebula-admin"
  # Capture resolvable Wi-Fi dependencies even when the build VM has them.
  # CI may reuse archives acquired in this disposable builder from the same
  # signed indexes. Never use a persistent cache or copy unrelated packages.
  wifi_archives="$TMP/media/wifi-offline"
  if [[ -n "${MYNEBULA_WIFI_CACHE:-}" ]]; then
    wifi_archives="$MYNEBULA_WIFI_CACHE"
    [[ -d "$wifi_archives" && ! -L "$wifi_archives" ]]
    mkdir -p "$wifi_archives/partial"
    if [[ ! -e "$wifi_archives/.complete" ]]; then
      # Resolve the empty-status closure with APT before seeding its cache.
      apt-get -o Debug::NoLocking=true -o Dir::State::status=/dev/null \
        -o "Dir::Cache::archives=$TMP/media/wifi-offline" \
        --print-uris --download-only --no-install-recommends -y install wpasupplicant \
        > "$TMP/wifi-uris"
      awk '$1 ~ /^\047https:\/\// && $2 ~ /\.deb$/ {print $2}' "$TMP/wifi-uris" > "$TMP/wifi-names"
      test -s "$TMP/wifi-names"
      while IFS= read -r name; do
        [[ "$name" != */* && "$name" != .* ]]
        if [[ -f "/var/cache/apt/archives/$name" ]]; then
          cp -- "/var/cache/apt/archives/$name" "$wifi_archives/"
        fi
      done < "$TMP/wifi-names"
    fi
  fi
  # Retry only acquisition; never install or relax authentication.
  wifi_download=(apt-get -o Debug::NoLocking=true -o Dir::State::status=/dev/null
    -o "Dir::Cache::archives=$wifi_archives"
    --download-only --no-install-recommends -y install wpasupplicant)
  if ! "${wifi_download[@]}"; then
    echo 'Offline Wi-Fi acquisition failed; retrying once with the same indexes' >&2
    sleep 30
    "${wifi_download[@]}"
  fi
  shopt -s nullglob
  if [[ "$wifi_archives" != "$TMP/media/wifi-offline" ]]; then
    # Record the exact successful closure, then verify it before reusing.
    if [[ ! -e "$wifi_archives/.complete" ]]; then
      (cd "$wifi_archives" && sha256sum -- *.deb > .complete)
    fi
    (cd "$wifi_archives" && sha256sum --check --strict .complete)
    cp -- "$wifi_archives"/*.deb "$TMP/media/wifi-offline/"
  fi
  wifi_packages=("$TMP/media/wifi-offline"/wpasupplicant_*.deb)
  [[ ${#wifi_packages[@]} -eq 1 ]]
  rmdir "$TMP/media/wifi-offline/partial"
  # CI supplies the checked-out commit timestamp. Normalize only the staged
  # files; xorriso preserves the original ISO file mtimes.
  fat_options=()
  iso_dates=()
  if [[ -n "${SOURCE_DATE_EPOCH:-}" ]]; then
    [[ "$SOURCE_DATE_EPOCH" =~ ^[0-9]+$ ]] || { echo 'Invalid SOURCE_DATE_EPOCH' >&2; exit 2; }
    export TZ=UTC
    find "$TMP/media" "$TMP/grub.cfg" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
    fat_options=(--invariant)
    iso_dates=(-volume_date uuid "$(date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M%S00)"
      -volume_date all_file_dates set_to_mtime -boot_image any gpt_disk_guid=volume_date_uuid)
  fi
  truncate -s 16M "$TMP/private.img"
  mkfs.vfat "${fat_options[@]}" -n MYNEBCFG "$TMP/private.img"
  xorriso -indev "$BASE" -outdev "$TMP/node.iso" \
    -map "$TMP/grub.cfg" /boot/grub/grub.cfg \
    -map "$TMP/media/autoinstall.json" /autoinstall.yaml \
    -map "$TMP/media" /mynebula \
    -boot_image any replay -boot_image any appended_part_as=gpt -padding 0 \
    "${iso_dates[@]}" \
    -append_partition 3 EBD0A0A2-B9E5-4433-87C0-68B6B72699C7 "$TMP/private.img"
  # Reopen the completed ISO, never the staging tree alone. Reproducible
  # output can still reproducibly contain the wrong or missing payload.
  mkdir "$TMP/readback"
  xorriso -osirrox on -indev "$TMP/node.iso" \
    -extract /mynebula "$TMP/readback/media" \
    -extract /autoinstall.yaml "$TMP/readback/autoinstall.yaml" \
    -extract /boot/grub/grub.cfg "$TMP/readback/grub.cfg"
  diff --brief --recursive --no-dereference "$TMP/media" "$TMP/readback/media"
  cmp "$TMP/media/autoinstall.json" "$TMP/readback/autoinstall.yaml"
  cmp "$TMP/grub.cfg" "$TMP/readback/grub.cfg"
  rm -rf -- "$TMP/readback"
  echo 'Embedded installer payload, offline packages and boot configuration match staging.'
  boot="$(xorriso -indev "$TMP/node.iso" -report_el_torito plain 2>&1)"
  grep -Eq 'El Torito boot img.* BIOS ' <<<"$boot"
  grep -Eq 'El Torito boot img.* UEFI ' <<<"$boot"
  # Installed GRUB creates grubenv. The BIOS search must skip the ISO itself.
  grubenv=$(xorriso -indev "$TMP/node.iso" -find / -name grubenv -exec echo)
  if [[ -n "$grubenv" ]]; then
    echo 'The ISO contains an installed GRUB marker; refusing to build' >&2
    exit 2
  fi
  private_start=$(sfdisk --json "$TMP/node.iso" | jq -er '
    .partitiontable | select(.label == "gpt" and .sectorsize == 512) |
    .partitions[] |
    select(.type == "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7" and .size == 32768) |
    .start
  ')
  [[ "$private_start" =~ ^[0-9]+$ ]]
  label=$(blkid -p -O "$((private_start * 512))" -S 16777216 -s LABEL -o value "$TMP/node.iso")
  [[ "$label" == MYNEBCFG ]]
  mv -n "$TMP/node.iso" "$OUT"
  [[ ! -e "$TMP/node.iso" ]]
  sha256sum "$OUT"
  exit 0
fi
BASE="$1"; CFG="$2"; OUT="$3"
[[ -f "$BASE" && -f "$CFG" ]] || { echo 'Missing ISO/config' >&2; exit 2; }
[[ ! -e "$OUT" ]] || { echo 'Output exists; refusing overwrite' >&2; exit 2; }
[[ "$OUT" != "$BASE" ]] || { echo 'Output equals input' >&2; exit 2; }
[[ "$OUT" == *AUTO-WIPES.iso ]] || { echo 'Output must end AUTO-WIPES.iso' >&2; exit 2; }
grep -q '^autoinstall:' "$CFG" || { echo 'Missing autoinstall top-level key' >&2; exit 2; }
grep -Eq '^[[:space:]]+serial: ' "$CFG" || { echo 'Missing disk serial selector' >&2; exit 2; }
command -v xorriso >/dev/null || { echo 'Install xorriso' >&2; exit 2; }
command -v python3 >/dev/null || { echo 'Install python3' >&2; exit 2; }
BASE="$(realpath "$BASE")"
CFG="$(realpath "$CFG")"
mkdir -p "$(dirname "$OUT")"
OUT="$(realpath -m "$OUT")"
umask 077
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
xorriso -osirrox on -indev "$BASE" -extract /boot/grub/grub.cfg "$TMP/grub.cfg"
chmod u+w "$TMP/grub.cfg"
python3 "$SCRIPT_DIR/patch-grub.py" "$TMP/grub.cfg"
echo "Building PRIVATE destructive ISO: $OUT"
xorriso -indev "$BASE" -outdev "$OUT" \
  -map "$TMP/grub.cfg" /boot/grub/grub.cfg \
  -map "$CFG" /autoinstall.yaml \
  -boot_image any replay
sha256sum "$OUT"
echo 'Built ISO; BIOS/UEFI validation still required before bare-metal boot.'
