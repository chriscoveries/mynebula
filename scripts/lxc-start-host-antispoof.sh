#!/bin/bash
# lxc.hook.start-host, selected by the admin LXC profile ci_runner (LXC_PROFILES on CI templates): install this container's tenant antispoof
# accept before its init runs, so the guest's first packets are not dropped while waiting
# for tenant-antispoof.timer (15 s). Never fails the start; the timer remains the backstop.
set -u
name=${LXC_NAME:-${1:-}}
[[ $name =~ ^one-([0-9]+)$ ]] || exit 0
port="one-${BASH_REMATCH[1]}-0"
for _ in 1 2 3 4 5 6; do
  /usr/local/sbin/tenant-antispoof-reconcile >/dev/null 2>&1 || true
  if nft list chain bridge tenant antispoof 2>/dev/null | grep -q "iifname \"$port\" accept"; then
    logger -t mynebula-lxc-start-host "antispoof ready for $port"
    exit 0
  fi
  sleep 0.5
done
logger -t mynebula-lxc-start-host "antispoof NOT ready for $port; timer will retry"
exit 0
