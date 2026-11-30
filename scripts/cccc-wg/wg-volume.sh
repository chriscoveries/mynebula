#!/usr/bin/env bash
# Give one working-group container its own quota-limited btrfs subvolume at
# /srv/wg. Run as root ON WEBCLIP (the OpenNebula front end). Steps:
#   1. on lxc-7550: create /srv/wgvol/<name> (btrfs on the dedicated vdb disk),
#      owned by the container's mapped root, with a qgroup limit;
#   2. on webclip: write LXC profile wg_<name> (relative mount target!) and
#      `onehost sync --force` so lxc-7550 gets it;
#   3. set LXC_PROFILES on the VM and undeploy+resume (onevm reboot does NOT
#      regenerate the LXC config). RAW lxc.mount.entry does not work: the
#      driver's own mount.entry key overrides RAW values.
# Move existing /srv/wg content first (stop cccc, tar out, re-extract after).
# Usage: wg-volume.sh <vm-id> <name> <limit, e.g. 20G>
set -Eeuo pipefail
vm=$1; name=$2; limit=$3
[[ $vm =~ ^[0-9]+$ && $name =~ ^[a-z0-9][a-z0-9-]{0,31}$ && $limit =~ ^[0-9]+[MGT]$ ]] || { echo 'bad args' >&2; exit 1; }
host=root@lxc-7550 prof="wg_${name//-/_}"
ssh -o BatchMode=yes "$host" "set -e; mountpoint -q /srv/wgvol
  [ -e /srv/wgvol/$name ] || btrfs subvolume create /srv/wgvol/$name
  chown 600100001:600100001 /srv/wgvol/$name; chmod 0755 /srv/wgvol/$name
  btrfs qgroup limit $limit /srv/wgvol/$name"
P=/var/lib/one/remotes/etc/vmm/lxc/profiles
printf 'lxc.mount.entry = /srv/wgvol/%s srv/wg none bind,create=dir 0 0\n' "$name" > "$P/$prof"
chown oneadmin:oneadmin "$P/$prof"
su - oneadmin -s /bin/bash -c "set -e
  onehost sync --force >/dev/null
  printf 'LXC_PROFILES=\"%s\"\n' '$prof' > /tmp/wgv.$$; onevm update $vm /tmp/wgv.$$ --append; rm /tmp/wgv.$$
  onevm undeploy $vm; until onevm list -l ID,STAT --csv | grep -qx $vm,unde; do sleep 3; done
  onevm resume $vm; until onevm list -l ID,STAT --csv | grep -qx $vm,runn; do sleep 3; done"
ssh -o BatchMode=yes "$host" "until lxc-attach -n one-$vm -- true 2>/dev/null; do sleep 2; done
  lxc-attach -n one-$vm -- findmnt -no SOURCE,TARGET /srv/wg; btrfs qgroup show -re /srv/wgvol | grep -w $name"
