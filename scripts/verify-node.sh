#!/usr/bin/env bash
# Acceptance checks after the Ubuntu 26.04 host first boots.
set -Eeuo pipefail
if [[ "$EUID" -ne 0 ]]; then
  echo 'Run as root: sudo bash scripts/verify-node.sh' >&2
  exit 2
fi
report=
pending=false
if [[ ${1:-} == --pending ]]; then
  pending=true
  shift
fi
if [[ $# -eq 2 && "$1" == --report ]]; then
  report=$2
elif [[ $# -ne 0 ]]; then
  echo 'Usage: verify-node.sh [--pending] [--report /var/lib/mynebula/verification.json]' >&2
  exit 2
fi
failed=0
check() {
  local label="$1"; shift
  if "$@" >/dev/null 2>&1; then
    printf 'PASS %s\n' "$label"
  else
    printf 'FAIL %s\n' "$label"
    failed=$((failed + 1))
  fi
}
. /etc/os-release
if [[ "$ID" == ubuntu && "$VERSION_ID" == 26.04 ]]; then
  echo 'PASS Ubuntu 26.04'
else
  echo 'FAIL Ubuntu 26.04'
  failed=$((failed + 1))
fi
node_version=$(dpkg-query -W -f='${Version}' opennebula-node-lxc 2>/dev/null || true)
if [[ "$node_version" == 7.4.1-1 ]]; then
  echo 'PASS OpenNebula LXC node 7.4.1-1'
else
  echo 'FAIL OpenNebula LXC node package differs from 7.4.1-1'
  failed=$((failed + 1))
fi
check 'LXC package installed' bash -c '[[ "$(dpkg-query -W -f="\${Status}" opennebula-node-lxc)" == "install ok installed" ]]'
check 'KVM node package absent' bash -c '[[ "$(dpkg-query -W -f="\${Status}" opennebula-node-kvm 2>/dev/null || true)" != "install ok installed" ]]'
check 'LXC command available' lxc-start --version
lxcfs_ready() {
  systemctl is-enabled --quiet lxcfs.service &&
    systemctl is-active --quiet lxcfs.service &&
    findmnt -rn --mountpoint /var/lib/lxcfs -o FSTYPE | grep -qx 'fuse.lxcfs' &&
    timeout 5 grep -q '^MemTotal:' /var/lib/lxcfs/proc/meminfo
}
check 'LXCFS enabled, active and readable' lxcfs_ready
check 'cgroup v2' bash -c '[[ "$(stat -fc %T /sys/fs/cgroup)" == cgroup2fs ]]'
check 'User namespace available' test -r /proc/self/ns/user
check 'SSH active' systemctl is-active --quiet ssh
check 'oneadmin account' getent passwd oneadmin
check 'Frontend oneadmin SSH key' grep -qxF -f /etc/mynebula/frontend-oneadmin.pub /var/lib/one/.ssh/authorized_keys
check 'Tailscale daemon active' systemctl is-active --quiet tailscaled
tailscale_state=enrolled
if "$pending"; then
  tailscale_state=pending
  check 'Private media staged for enrollment' test -f /var/lib/mynebula/private-media.json
else
  check 'Tagged Tailscale enrollment' bash -o pipefail -c '
    tailscale status --json | jq -e '\''
      .BackendState == "Running" and ((.Self.Tags // []) | index("tag:nebula-node") != null)
    '\''
  '
  check 'Private file consumed' test -f /var/lib/mynebula/private-media-consumed
fi
update_policy() {
  local config origins package
  config=$(apt-config dump) || return 1
  origins=$(grep -E '^Unattended-Upgrade::(Allowed-Origins|Origins-Pattern):: ' <<<"$config") || return 1
  [[ "$origins" == 'Unattended-Upgrade::Origins-Pattern:: "origin=Ubuntu,archive=${distro_codename}-security";' ]] || return 1
  grep -Fxq 'Unattended-Upgrade::Automatic-Reboot "false";' <<<"$config" || return 1
  for package in linux- opennebula lxc liblxc libvirt qemu ovmf seabios edk2 swtpm virtiofsd; do
    grep -Fxq "Unattended-Upgrade::Package-Blacklist:: \"^$package\";" <<<"$config" || return 1
  done
  grep -Fxq "\$nrconf{restart} = 'l';" /etc/needrestart/conf.d/99-mynebula.conf
}
check 'Security-only updates and manual restart policy' update_policy
check 'Automatic security update timer enabled' systemctl is-enabled --quiet apt-daily-upgrade.timer
if grep -qxF Battery /sys/class/power_supply/*/type 2>/dev/null; then
  battery=true
  check 'Laptop CPU cap timer active' systemctl is-active --quiet mynebula-cpu-cap.timer
else
  battery=false
  if systemctl is-active --quiet mynebula-cpu-cap.timer; then
    echo 'FAIL Laptop CPU cap active without a battery'
    failed=$((failed + 1))
  fi
fi
if [[ -d /sys/kernel/iommu_groups ]] && find /sys/kernel/iommu_groups -type l | grep -q .; then
  echo 'PASS IOMMU groups present'
else
  echo 'WARN IOMMU groups missing; check BIOS and kernel command line before VFIO'
fi
echo "Kernel: $(uname -r)"
echo "Failed checks: $failed"
if [[ "$failed" -ne 0 ]]; then
  exit 1
fi
if [[ -n "$report" ]]; then
  temp=$(mktemp "$(dirname "$report")/.verification.XXXXXXXX")
  trap 'unlink "$temp" 2>/dev/null || true' EXIT
  jq -n --arg os "$VERSION_ID" --arg pkg "$node_version" --argjson battery "$battery" \
      --arg tailscale "$tailscale_state" '
    ($tailscale == "enrolled") as $enrolled |
    {verified: $enrolled, local_verified: true, tailscale: $tailscale,
     ubuntu: $os, opennebula: $pkg, battery: $battery,
     driver: "lxc", lxc: true, oneadmin: true, tagged_tailnet: $enrolled, private_media_consumed: $enrolled,
     update_policy: true}
  ' >"$temp"
  chmod 0644 "$temp"
  mv -T "$temp" "$report"
fi
