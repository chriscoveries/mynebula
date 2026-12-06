#!/usr/bin/env bash
set -euo pipefail
root=${1:?usage: verify-installer-units.sh ROOT}
shopt -s nullglob
units=("$root"/etc/systemd/system/mynebula-*.service "$root"/etc/systemd/system/mynebula-*.timer)
(( ${#units[@]} > 0 ))
names=()
for unit in "${units[@]}"; do
  names+=("${unit##*/}")
done
report=
if ! report=$(LC_ALL=C systemd-analyze --root="$root" --man=no --recursive-errors=no \
    verify multi-user.target "${names[@]}" 2>&1) || grep -qi 'ordering cycle' <<<"$report"; then
  printf '%s\n' "$report" >&2
  exit 1
fi
printf 'Verified enabled installer units: %s\n' "${names[*]}"
