#!/usr/bin/env bash
# On the LXC host VM, render a profile for its passed-through Quadro.
set -euo pipefail

fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $# == 1 && $1 =~ ^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$ ]] ||
    fail 'usage: render-gpu-lxc-profile.sh GUEST_PCI_BDF'
[[ $(systemd-detect-virt) == kvm ]] || fail 'run in the LXC host VM'
[[ $(stat -fc '%T' /sys/fs/cgroup) == cgroup2fs ]] || fail 'cgroup v2 is required'

bdf=$1
pci=/sys/bus/pci/devices/$bdf
[[ -r $pci/vendor && -r $pci/device ]] || fail 'GPU is absent in this VM'
[[ $(<"$pci/vendor") == 0x10de ]] || fail 'expected an NVIDIA PCI function'
case $(<"$pci/device") in
    0x1f36|0x1f76) ;;
    *) fail 'expected a Quadro RTX 3000 Mobile PCI ID' ;;
esac
[[ $(readlink "$pci/driver") == */nvidia ]] || fail 'the VM driver must be nvidia'

gpu_minor=$(nvidia-smi --id "$bdf" --query-gpu=minor_number --format=csv,noheader,nounits)
[[ $gpu_minor =~ ^[0-9]+$ ]] || fail 'expected one NVIDIA GPU minor'

# Emit the profile only after all three character nodes have been verified.
profile=$(
    for device in "/dev/nvidia$gpu_minor" /dev/nvidiactl /dev/nvidia-uvm; do
        [[ -c $device && ! -L $device ]] || fail "missing device node: $device"
        numbers=$(stat -Lc '%t %T' "$device") || fail "cannot read device identity: $device"
        read -r major minor <<< "$numbers" || fail "invalid device identity: $device"
        [[ $major =~ ^[0-9a-f]+$ && $minor =~ ^[0-9a-f]+$ ]] ||
            fail "invalid device identity: $device"
        printf 'lxc.cgroup2.devices.allow = c %d:%d rw\n' "$((16#$major))" "$((16#$minor))"
        printf 'lxc.mount.entry = %s %s none bind,create=file 0 0\n' "$device" "${device#/}"
    done
)
printf '%s\n' "$profile"
