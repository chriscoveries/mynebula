#!/usr/bin/env bash
# MyNebula first boot (run by mynebula-firstboot.service).
# Provision the node and request a per-device tailnet approval.
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive
[[ "$EUID" -eq 0 ]] || { echo 'First boot requires root' >&2; exit 1; }
. /etc/os-release
case "$VERSION_ID" in
  26.04) ONE_UBUNTU=26.04 ;;
  *) echo "Unsupported OS for OpenNebula 7.4 node: $PRETTY_NAME" >&2; exit 1 ;;
esac
CODENAME="${VERSION_CODENAME:?}"
STATE=/var/lib/mynebula
CONF=/etc/mynebula
LIB=/usr/local/lib/mynebula
TAG=tag:nebula-node
install -d -m 0755 "$STATE" /etc/apt/keyrings
private=false
if [[ -e "$CONF/private-media" ]]; then
  private=true
  # The confirmed-install path is a fresh native LXC node. Never convert an existing KVM node.
  if [[ "$(dpkg-query -W -f='${Status}' opennebula-node-kvm 2>/dev/null || true)" == 'install ok installed' ]] ||
     [[ -e "$STATE/one-node-done" && "$(dpkg-query -W -f='${Status}' opennebula-node-lxc 2>/dev/null || true)" != 'install ok installed' ]]; then
    echo 'Existing node driver conflicts with native LXC; refusing in-place conversion' >&2
    exit 1
  fi
  trap 'unlink /run/mynebula/auth.key 2>/dev/null || true' EXIT
  if [[ ! -e "$STATE/tailscale-join-attempted" ]]; then
    python3 "$LIB/installer-media.py" stage
  fi
  if [[ -s /etc/netplan/70-mynebula-wifi.yaml && ! -e "$STATE/wifi-ready" ]]; then
    if ! command -v wpa_supplicant >/dev/null; then
      apt-get --no-download --no-install-recommends install -y "$LIB"/wifi-offline/*.deb
    fi
    if ! netplan apply >/dev/null 2>&1; then
      echo 'Private Wi-Fi configuration could not be applied' >&2
      exit 1
    fi
    touch "$STATE/wifi-ready"
  fi
fi
if [[ "$(hostname)" == nebula-node ]]; then
  read -r machine_id </etc/machine-id
  [[ "$machine_id" =~ ^[0-9a-f]{32}$ ]]
  H="nebula-${machine_id:0:12}"
  hostnamectl set-hostname "$H"
  sed -i "s/\bnebula-node\b/$H/g" /etc/hosts
fi
echo "MyNebula firstboot start: $(date -u +%FT%TZ)"

if "$private"; then
  ssh-keygen -A >/dev/null
  read -r _ fingerprint _ < <(ssh-keygen -l -E sha256 -f /etc/ssh/ssh_host_ed25519_key.pub)
  [[ $fingerprint =~ ^SHA256:[A-Za-z0-9+/]{43}$ ]]
  install -d -m 0755 /run/issue.d
  banner=$(mktemp /run/issue.d/.mynebula.XXXXXXXX)
  printf 'MyNebula %s\nSSH host key (ED25519): %s\nMatch this fingerprint before approving enrollment.\n\n' \
    "$(hostname)" "$fingerprint" > "$banner"
  chmod 0644 "$banner"
  mv -T -- "$banner" /run/issue.d/50-mynebula.issue
  agetty --reload >/dev/null 2>&1 || true
fi

network_ready=false
for _ in $(seq 1 30); do
  if timeout 5 getent ahosts downloads.opennebula.io >/dev/null; then
    network_ready=true
    break
  fi
  sleep 10
done
"$network_ready"
if ! command -v curl >/dev/null || ! command -v jq >/dev/null || ! command -v gpg >/dev/null; then
  apt-get -o Acquire::Retries=2 update -q
  apt-get install -y -q ca-certificates curl gnupg jq
fi

systemctl enable --now ssh
# Legacy per-host renderer remains KVM-only. The confirmed-install image is native LXC.
if ! "$private"; then
  printf 'vfio\nvfio-pci\n' > /etc/modules-load.d/mynebula-vfio.conf
  modprobe vfio || true; modprobe vfio-pci || true
fi

# --- OpenNebula node ---------------------------------------------------------
if [[ ! -e "$STATE/one-node-done" ]]; then
  curl -fsSL https://downloads.opennebula.io/repo/repo2.key | gpg --dearmor --yes -o /etc/apt/keyrings/opennebula.gpg
  chmod 0644 /etc/apt/keyrings/opennebula.gpg
  echo "deb [signed-by=/etc/apt/keyrings/opennebula.gpg,0B2D385C7C9304B11A0367B905A05927906DC27C] https://downloads.opennebula.io/repo/7.4.1/Ubuntu/${ONE_UBUNTU} stable opennebula" \
    > /etc/apt/sources.list.d/opennebula.list
  apt-get update -q
  if "$private"; then
    # Fail rather than remove packages or silently select a different release.
    apt-get --no-remove install -y -q "opennebula-node-lxc=7.4.1-1" unattended-upgrades needrestart
  else
    apt-get install -y -q "opennebula-node-kvm=7.4.1-1" unattended-upgrades needrestart
    systemctl restart libvirtd 2>/dev/null || systemctl restart virtqemud
  fi
  touch "$STATE/one-node-done"
fi
# LXCFS can be enabled but inactive after the node package is configured.
# Retry activation on every firstboot attempt, even after one-node-done.
ensure_lxcfs() {
  systemctl enable --now lxcfs.service || return 1
  local attempt
  for attempt in {1..15}; do
    if systemctl is-active --quiet lxcfs.service &&
       findmnt -rn --mountpoint /var/lib/lxcfs -o FSTYPE | grep -qx 'fuse.lxcfs' &&
       timeout 5 grep -q '^MemTotal:' /var/lib/lxcfs/proc/meminfo; then
      return 0
    fi
    if (( attempt < 15 )); then sleep 1; fi
  done
  systemctl status lxcfs.service --no-pager --full || true
  return 1
}
if "$private"; then
  ensure_lxcfs
fi
if [[ -s "$CONF/frontend-oneadmin.pub" ]]; then
  install -d -o oneadmin -g oneadmin -m 0700 /var/lib/one/.ssh
  touch /var/lib/one/.ssh/authorized_keys
  grep -qxF -f "$CONF/frontend-oneadmin.pub" /var/lib/one/.ssh/authorized_keys \
    || cat "$CONF/frontend-oneadmin.pub" >> /var/lib/one/.ssh/authorized_keys
  chown oneadmin:oneadmin /var/lib/one/.ssh/authorized_keys
  chmod 0600 /var/lib/one/.ssh/authorized_keys
fi

if "$private"; then
  test -s "$CONF/frontend-oneadmin.pub"
  if [[ ! -e "$STATE/host-policy-done" ]]; then
    /usr/local/sbin/mynebula-apply-host-policy.sh --native-lxc
    touch "$STATE/host-policy-done"
  fi
fi

# --- Tailscale --------------------------------------------------------------
if [[ ! -e "$STATE/tailscale-installed" ]]; then
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.noarmor.gpg" \
    -o /usr/share/keyrings/tailscale-archive-keyring.gpg
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${CODENAME}.tailscale-keyring.list" \
    -o /etc/apt/sources.list.d/tailscale.list
  apt-get update -q
  apt-get install -y -q tailscale
  systemctl enable --now tailscaled
  touch "$STATE/tailscale-installed"
fi
status=$(timeout 10 tailscale status --json) || true
state=$(jq -er '.BackendState | strings' <<<"$status")
if "$private"; then
  if [[ $state == NeedsLogin && ! -e "$STATE/tailscale-join-attempted" && -s /run/mynebula/auth.key ]]; then
    # A reboot or lost response must not resubmit a reusable key.
    touch "$STATE/tailscale-join-attempted"
    tailscale up --auth-key=file:/run/mynebula/auth.key --hostname="$(hostname)" \
      --advertise-tags="$TAG" --accept-dns=false --ssh=false --timeout=30s >/dev/null 2>&1 || true
    status=$(timeout 10 tailscale status --json) || true
    state=$(jq -er '.BackendState | strings' <<<"$status")
  fi
  if [[ $state == NeedsMachineAuth ]]; then
    touch "$STATE/tailscale-join-attempted" "$STATE/tailscale-pending-seen"
    /usr/local/sbin/mynebula-verify-node.sh --pending --report "$STATE/verification.json"
    echo 'MyNebula local provisioning verified. Tailnet device approval is pending.'
    exit 0
  fi
  if [[ $state != Running || ! -e "$STATE/tailscale-join-attempted" ]]; then
    echo 'The tailnet device is unavailable. Inspect Tailscale status locally.' >&2
    exit 1
  fi
  /usr/local/sbin/mynebula-verify-node.sh --report "$STATE/verification.json"
  touch "$STATE/enrollment-verified"
else
  if [[ $state != Running ]]; then
    auth="$CONF/tailscale-auth.key"
    if [[ ! -s "$auth" ]]; then
      echo 'No Tailscale key on this node: run "tailscale up" by hand' >&2
      exit 1
    fi
    tailscale up --auth-key="file:$auth" --hostname="$(hostname)" \
      --advertise-tags="$TAG" --accept-dns=false --ssh=false --timeout=60s
  fi
  tailscale status --json | jq -e --arg tag "$TAG" '
      .BackendState == "Running" and ((.Self.Tags // []) | index($tag) != null)
    ' >/dev/null
  if [[ -e "$CONF/tailscale-auth.key" ]]; then
    unlink "$CONF/tailscale-auth.key"
  fi
  runuser -u oneadmin -- virsh -c qemu:///system list --all >/dev/null
  touch "$STATE/firstboot-complete"
fi
echo "MyNebula firstboot complete: $(date -u +%FT%TZ)"
