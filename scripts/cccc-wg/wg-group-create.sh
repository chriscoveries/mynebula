#!/usr/bin/env bash
# Run as root INSIDE the container. Creates one working group owned by the
# cccc user, attaches its scope, adds a stub seat, registers it for autostart.
# Usage: bash wg-group-create.sh <scope-name> <seat-id>
set -Eeuo pipefail
name=$1; seat=$2
[[ $name =~ ^[a-z0-9][a-z0-9-]{0,31}$ && $seat =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || { echo 'bad name' >&2; exit 1; }
as() { runuser -u cccc -- env CCCC_HOME=/var/lib/cccc/home HOME=/var/lib/cccc "$@"; }
install -d -m 0750 -o cccc -g cccc "/srv/wg/$name"
gid=$(cd "/srv/wg/$name" && as cccc attach . 2>&1 | grep -oE 'g_[0-9a-f]{12}' | head -1)
[[ -n $gid ]] || { echo 'attach gave no group id' >&2; exit 1; }
as cccc actor add "$seat" --runtime custom --command bash --group "$gid"
grep -q "^$gid " /etc/cccc-wg/groups || printf '%s %s\n' "$gid" "$name" >> /etc/cccc-wg/groups
as cccc group start --group "$gid"
echo "$gid"
