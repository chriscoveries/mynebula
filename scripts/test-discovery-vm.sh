#!/usr/bin/env bash
# Hosted CI only: boot a disposable copy of the exact discovery ISO as virtual USB.
set -Eeuo pipefail
[[ "$GITHUB_ACTIONS" == true && "$RUNNER_ENVIRONMENT" == github-hosted ]]
[[ ( $# == 1 || $# == 2 ) && -f "$1" && ! -L "$1" ]]
firmware=${2:-bios}
[[ "$firmware" == bios || "$firmware" == uefi || "$firmware" == uefi-secure ]]
iso=$(realpath -e "$1")
umask 077
work=$(mktemp -d "$RUNNER_TEMP/discovery-vm.XXXXXX")
pid=
stop_vm() {
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    pid=
  fi
}
qmp() {
  timeout 30 python3 - "$1" <<'PY'
import json
import os
import socket
import sys
from pathlib import Path

with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(20)
    sock.connect("qmp.sock")
    with sock.makefile("rwb") as stream:
        greeting = json.loads(stream.readline())
        assert "QMP" in greeting

        def execute(command, **arguments):
            stream.write(json.dumps({"execute": command, "arguments": arguments}).encode() + b"\n")
            stream.flush()
            while True:
                response = json.loads(stream.readline())
                if "event" in response:
                    continue
                if "error" in response:
                    raise RuntimeError(response["error"])
                return response["return"]

        execute("qmp_capabilities")
        if sys.argv[1] == "diagnostic":
            print("QMP status:", execute("query-status"))
            print("QMP KVM:", execute("query-kvm"))
            output = Path(os.environ["RUNNER_TEMP"]) / "discovery-screen.ppm"
            execute("screendump", filename=str(output))
        elif sys.argv[1] == "start-single-link":
            # -S keeps the guest CPUs stopped until the cable state is set.
            if execute("query-status")["running"]:
                raise RuntimeError("guest started before initial cable state was set")
            execute("set_link", name="lan2", up=False)
            execute("cont")
        elif sys.argv[1] in ("lan-down", "lan-up", "lan2-down", "lan2-up"):
            name, state = sys.argv[1].rsplit("-", 1)
            execute("set_link", name=name, up=(state == "up"))
        elif sys.argv[1] == "disk-proof":
            # Pause the disposable guest before reading lifetime backend counters.
            execute("stop")
            if execute("query-status")["running"]:
                raise RuntimeError("guest did not pause")
            stats = execute("query-blockstats")
            fields = ("wr_bytes", "wr_operations", "unmap_bytes", "unmap_operations",
                      "failed_wr_operations", "invalid_wr_operations",
                      "failed_unmap_operations", "invalid_unmap_operations")
            for disk in ("target", "spare"):
                matches = [entry["stats"] for entry in stats if entry.get("device") == disk]
                if len(matches) != 1:
                    raise RuntimeError(f"expected exactly one block backend for {disk}")
                counters = {key: matches[0][key] for key in fields}
                print(f"{disk} lifetime guest block counters: {json.dumps(counters, sort_keys=True)}")
                if any(type(value) is not int or value != 0 for value in counters.values()):
                    raise RuntimeError(f"nonzero or invalid write/discard counter for {disk}")
            print("Both disposable disk backends: zero accounted write/discard operations PASS")
        else:
            raise RuntimeError("unknown QMP operation")
PY
}
cleanup() {
  stop_vm
  rm -rf -- "$work"
}
trap cleanup EXIT
cd "$work"
# Never write the published image, mount host devices, or pass real disks.
cp --reflink=auto "$iso" boot.img
chmod u+w boot.img
start=$(sfdisk --json boot.img | jq -er '
  .partitiontable | select(.label == "gpt" and .sectorsize == 512) |
  [.partitions[] | select(.type == "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7" and .size == 32768)] |
  select(length == 1) | .[0].start')
[[ "$start" =~ ^[0-9]+$ ]]
offset=$((start * 512))
[[ "$(blkid -p -O "$offset" -S 16777216 -s LABEL -o value boot.img)" == MYNEBCFG ]]
ssh-keygen -q -t ed25519 -N '' -f admin
ssh-keygen -q -t ed25519 -N '' -f wrong
jq -n --arg key "$(cut -d ' ' -f 1,2 admin.pub)" \
  '{discovery_only:true,admin_public_key:$key}' > private.json
mcopy -i "boot.img@@$offset" private.json ::private.json
mcopy -i "boot.img@@$offset" ::private.json seed-check.json
cmp private.json seed-check.json
for disk in target spare; do
  truncate -s 16G "$disk.baseline"
  printf 'mynebula disposable %s sentinel\n' "$disk" | dd of="$disk.baseline" bs=512 seek=2048 conv=notrunc status=none
  qemu-img convert -f raw -O qcow2 "$disk.baseline" "$disk.qcow2"
done
# Two separate isolated SLIRP DHCP networks; localhost SSH forwards only, no guest Internet.
# Hosted runner only: grant this user access without running QEMU as root
# or making KVM world-writable. Fail explicitly rather than silently use TCG.
[[ -c /dev/kvm ]] || { echo 'Hosted runner has no KVM device' >&2; exit 1; }
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
  command -v setfacl >/dev/null || sudo apt-get install -y -q --no-install-recommends acl
  sudo setfacl -m "u:$(id -u):rw" /dev/kvm
fi
[[ -r /dev/kvm && -w /dev/kvm ]]
firmware_args=()
machine=q35,accel=kvm
if [[ "$firmware" != bios ]]; then
  # Ubuntu OVMF 4 MiB layout; immutable firmware, fresh guest-local NVRAM.
  code=/usr/share/OVMF/OVMF_CODE_4M.fd
  vars=/usr/share/OVMF/OVMF_VARS_4M.fd
  if [[ "$firmware" == uefi-secure ]]; then
    # The enrolled-key template enables signature verification at reset.
    # SMM and secure pflash protect guest firmware variable writes.
    code=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd
    vars=/usr/share/OVMF/OVMF_VARS_4M.ms.fd
    machine=q35,accel=kvm,smm=on
    firmware_args=(-global driver=cfi.pflash01,property=secure,value=on)
  fi
  [[ -r "$code" && -r "$vars" ]]
  cp "$vars" OVMF_VARS.fd
  chmod u+w OVMF_VARS.fd
  firmware_args+=(-drive "if=pflash,format=raw,unit=0,readonly=on,file=$code"
    -drive "if=pflash,format=raw,unit=1,file=OVMF_VARS.fd")
fi
qemu-system-x86_64 "${firmware_args[@]}" -machine "$machine" -cpu host -m 5120 -smp 2 \
  -S -display none -serial file:serial.log -monitor none -qmp unix:qmp.sock,server=on,wait=off -no-reboot \
  -device qemu-xhci -drive if=none,id=usb,format=raw,file=boot.img,readonly=on \
  -device usb-storage,drive=usb,bootindex=1 \
  -drive if=none,id=target,format=qcow2,file=target.qcow2,discard=unmap,stats-account-invalid=on,stats-account-failed=on \
  -device virtio-blk-pci,drive=target,serial=APPROVED_123 \
  -drive if=none,id=spare,format=qcow2,file=spare.qcow2,discard=unmap,stats-account-invalid=on,stats-account-failed=on \
  -device virtio-blk-pci,drive=spare,serial=UNAPPROVED_456 \
  -netdev user,id=lan,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:22222-:22 \
  -device e1000e,netdev=lan,mac=52:54:00:12:34:01 \
  -netdev user,id=lan2,net=10.0.3.0/24,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:22223-10.0.3.15:22 \
  -device virtio-net-pci,netdev=lan2,mac=52:54:00:12:34:02 >qemu.log 2>&1 &
pid=$!
# Start with only one connected Ethernet port, before firmware or guest code runs.
# Keep the unplugged adapter VirtIO: e1000e has a known paused-resume link
# restoration bug (QEMU upstream 4cadf1023498, queued for stable 8.2.3).
# Both models still undergo the later positive and recovery tests.
qmp_deadline=$((SECONDS + 30))
while [[ ! -S qmp.sock ]] && (( SECONDS < qmp_deadline )); do
  kill -0 "$pid"
  sleep 1
done
[[ -S qmp.sock ]]
qmp start-single-link
ssh_opts=(-F /dev/null -o ConnectTimeout=5 -o ConnectionAttempts=1
  -o UserKnownHostsFile="$work/known_hosts" -o GlobalKnownHostsFile=/dev/null
  -o StrictHostKeyChecking=accept-new -o IdentitiesOnly=yes -o BatchMode=yes)
# TOFU is limited to this disposable localhost guest; not a production trust proof.
probe='sudo -n test -f /run/mynebula-live-sshd.conf &&
  systemctl is-active --quiet ssh.service &&
  sudo -n test ! -e /run/mynebula-install.json &&
  nic1=$(ip -4 -o addr show scope global | grep -F "10.0.2.15/" | cut -d " " -f 2) &&
  nic2=$(ip -4 -o addr show scope global | grep -F "10.0.3.15/" | cut -d " " -f 2) &&
  test -n "$nic1" && test -n "$nic2" && test "$nic1" != "$nic2"'
if [[ "$firmware" != bios ]]; then
  probe+=' && test -d /sys/firmware/efi'
else
  probe+=' && test ! -d /sys/firmware/efi'
fi
if [[ "$firmware" == uefi-secure ]]; then
  # efivarfs stores four attribute bytes followed by the UEFI variable data.
  # Require active signature verification and authenticated policy updates.
  probe+=' && test "$(sudo -n od -An -tu1 -j4 -N1 /sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c | tr -d "[:space:]")" = 1 &&
    test "$(sudo -n od -An -tu1 -j4 -N1 /sys/firmware/efi/efivars/SetupMode-8be4df61-93ca-11d2-aa0d-00e098032b8c | tr -d "[:space:]")" = 0'
fi
probe_primary="$probe"' && set -- $SSH_CONNECTION && test "$3" = 10.0.2.15'
probe_secondary="$probe"' && set -- $SSH_CONNECTION && test "$3" = 10.0.3.15'
# One cable must suffice from a cold boot, with the other NIC present but unplugged.
# Check actual guest carrier and the absence of an IPv4 lease before reconnecting it.
initial_probe='sudo -n test -f /run/mynebula-live-sshd.conf &&
  systemctl is-active --quiet ssh.service &&
  sudo -n test ! -e /run/mynebula-install.json &&
  set -- $SSH_CONNECTION && test "$3" = 10.0.2.15 &&
  for path in /sys/class/net/*; do
    if test "$(cat "$path/address")" = 52:54:00:12:34:02; then
      carrier=$(cat "$path/carrier") || exit 1
      addresses=$(ip -4 -o addr show dev "$(basename "$path")" scope global) || exit 1
      printf "Initial disconnected NIC: %s carrier=%s IPv4=%s\n" "$(basename "$path")" "$carrier" "$addresses"
      test "$carrier" = 0 && test -z "$addresses"
      exit $?
    fi
  done; exit 1'
single_ready=false
ready=false
deadline=$((SECONDS + 1200))
while (( SECONDS < deadline )); do
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  if [[ "$single_ready" != true ]]; then
    if timeout 15 ssh "${ssh_opts[@]}" -p 22222 -i admin ubuntu@127.0.0.1 "$initial_probe" >probe.log 2>&1; then
      printf 'Disposable %s cold boot: one connected NIC, held installation and key SSH PASS.\n' "$firmware"
      qmp lan2-up
      single_ready=true
    else
      sleep 5
      continue
    fi
  fi
  if timeout 15 ssh "${ssh_opts[@]}" -p 22222 -i admin ubuntu@127.0.0.1 "$probe_primary" >probe.log 2>&1 &&
     timeout 15 ssh "${ssh_opts[@]}" -p 22223 -i admin ubuntu@127.0.0.1 "$probe_secondary" >>probe.log 2>&1; then
    ready=true
    break
  fi
  sleep 5
done
if [[ "$ready" != true ]]; then
  cat qemu.log probe.log 2>/dev/null || true
  # If SSH works but the readiness predicates fail, report guest network state.
  # This is an isolated fixture with generated keys, never a production host.
  timeout 15 ssh "${ssh_opts[@]}" -p 22222 -i admin ubuntu@127.0.0.1 \
    'ip -br link; ip -br -4 addr; networkctl --no-pager list; systemctl is-active ssh.service; sudo -n test -e /run/mynebula-install.json && echo "Unexpected install marker"' || true
  tail -n 100 serial.log 2>/dev/null || true
  # The stock ISO uses VGA; a serial log can be empty even when the guest
  # has reached the installer. Capture its display without sending input.
  if [[ -S qmp.sock ]]; then
    qmp diagnostic || echo 'QMP diagnostic unavailable' >&2
  fi
  echo "$firmware discovery did not reach authenticated single- and dual-link DHCP readiness (single_ready=$single_ready)" >&2
  exit 1
fi
# Require explicit auth rejection, not a timeout or transport failure.
deny() {
  if timeout 15 ssh "${ssh_opts[@]}" "$@" true >denial.log 2>&1; then
    echo 'Unexpected SSH authentication success' >&2
    return 1
  fi
  grep -F 'Permission denied (publickey)' denial.log
}
for port in 22222 22223; do
  deny -p "$port" -i wrong ubuntu@127.0.0.1
  deny -p "$port" -i admin root@127.0.0.1
  deny -p "$port" -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive ubuntu@127.0.0.1
done
# Positive controls after negative cases; verify hold remains active on both links.
timeout 15 ssh "${ssh_opts[@]}" -p 22222 -i admin ubuntu@127.0.0.1 "$probe_primary"
timeout 15 ssh "${ssh_opts[@]}" -p 22223 -i admin ubuntu@127.0.0.1 "$probe_secondary"
# Pin alternate public keys through the already authenticated fixture connection,
# then require each forced algorithm to match that pin on every tested endpoint.
# Unlike accept-new on a shared file, this cannot mistake an alternate key for
# a changed host identity. The initial localhost TOFU is still fixture-only.
prove_host_keys() (
  set -euo pipefail
  local identity=$1 spec kind algorithm keytype public_key pinned port guest_key
  shift
  for spec in 'ed25519:ssh-ed25519:ssh-ed25519' 'ecdsa:ecdsa-sha2-nistp256:ecdsa-sha2-nistp256' 'rsa:rsa-sha2-512:ssh-rsa'; do
    IFS=: read -r kind algorithm keytype <<< "$spec"
    public_key=$(timeout 15 ssh -o StrictHostKeyChecking=yes -o UpdateHostKeys=no "${ssh_opts[@]}" \
      -p "$1" -i "$identity" ubuntu@127.0.0.1 \
      "cat /etc/ssh/ssh_host_${kind}_key.pub" | awk '{print $1, $2}')
    [[ "$public_key" == "$keytype "* && "$public_key" != *$'\n'* ]]
    printf '%s\n' "$public_key" > "$work/negotiated.pub"
    pinned=$(ssh-keygen -l -E sha256 -f "$work/negotiated.pub" | awk '{print $2}')
    [[ "$pinned" =~ ^SHA256:[A-Za-z0-9+/]{43}$ ]]
    : > "$work/host-proof-known-hosts"
    for port in "$@"; do
      printf '[127.0.0.1]:%s %s\n' "$port" "$public_key" >> "$work/host-proof-known-hosts"
    done
    for port in "$@"; do
      guest_key=$(timeout 15 ssh -o UserKnownHostsFile="$work/host-proof-known-hosts" \
        -o StrictHostKeyChecking=yes -o HostKeyAlgorithms="$algorithm" \
        -o UpdateHostKeys=no "${ssh_opts[@]}" -p "$port" -i "$identity" ubuntu@127.0.0.1 \
        "ssh-keygen -l -E sha256 -f /etc/ssh/ssh_host_${kind}_key.pub" | awk '{print $2}')
      [[ "$guest_key" == "$pinned" ]]
    done
    printf '%s\n' "$pinned"
  done
)
# End host-key proof function.
host_keys=$(prove_host_keys admin 22222 22223)
printf 'Disposable %s: all three negotiated host keys match across both NICs PASS.\n' "$firmware"
# Simulate cable loss on each NIC in turn, from the private QMP socket.
# Check actual guest carrier via the surviving authenticated path: a QMP
# success alone does not prove the emulated adapter notified the guest.
hold_probe='sudo -n test -f /run/mynebula-live-sshd.conf &&
  systemctl is-active --quiet ssh.service &&
  sudo -n test ! -e /run/mynebula-install.json'
wait_probe() {
  local port=$1 command=$2 deadline=$((SECONDS + 120))
  while (( SECONDS < deadline )); do
    if timeout 15 ssh -o StrictHostKeyChecking=yes "${ssh_opts[@]}" -p "$port" -i admin ubuntu@127.0.0.1 "$command" >link.log 2>&1; then
      return 0
    fi
    sleep 3
  done
  cat link.log >&2
  echo "Link recovery probe failed on port $port" >&2
  return 1
}
exercise_link() {
  local backend=$1 mac=$2 survivor=$3 survivor_ip=$4 restored=$5 restored_probe=$6
  local carrier_check
  carrier_check='for path in /sys/class/net/*; do
    if test "$(cat "$path/address")" = "'"$mac"'"; then
      test "$(cat "$path/carrier")" = 0; exit $?;
    fi;
  done; exit 1'
  qmp "$backend-down"
  wait_probe "$survivor" "$hold_probe"' && set -- $SSH_CONNECTION && test "$3" = '"$survivor_ip"' && ('"$carrier_check"')'
  qmp "$backend-up"
  wait_probe "$restored" "$restored_probe"
  # Require carrier restoration explicitly, in addition to DHCP and SSH.
  wait_probe "$survivor" "$hold_probe"' && ('"${carrier_check/ = 0/ = 1}"')'
  printf 'Disposable %s %s: link loss, surviving SSH, and recovered carrier/DHCP/SSH PASS.\n' "$firmware" "$backend"
}
exercise_link lan 52:54:00:12:34:01 22223 10.0.3.15 22222 "$probe_primary"
exercise_link lan2 52:54:00:12:34:02 22222 10.0.2.15 22223 "$probe_secondary"
if [[ "$firmware" == uefi-secure ]]; then
  printf 'Disposable UEFI: SecureBoot=1 and SetupMode=0 verified over authenticated SSH PASS.\n'
fi
qmp disk-proof
stop_vm
for disk in target spare; do
  qemu-img compare -f raw -F qcow2 "$disk.baseline" "$disk.qcow2"
done
# Publish only after authentication, recovery and disk-integrity proof succeeded.
printf '%s\n' "$host_keys" > "$RUNNER_TEMP/discovery-host-keys-$firmware.txt"
printf 'Disposable %s virtual-USB discovery: dual Ethernet DHCP, key login and auth rejection on both links, and equal final disk sectors PASS.\n' "$firmware"
