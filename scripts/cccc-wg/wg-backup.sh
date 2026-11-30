#!/usr/bin/env bash
# Run as root INSIDE the container (cccc-wg-backup.timer, daily). Stops the
# daemon for a consistent copy (seconds), tars CCCC_HOME and the scopes,
# restarts, keeps 7. Copy-out to an off-host target is a separate, owner-set step.
set -Eeuo pipefail
umask 077
dest=/var/backups/cccc-wg; install -d -m 0700 "$dest"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
trap 'systemctl start cccc.service cccc-groups.service' EXIT
systemctl stop cccc-groups.service cccc.service
tar -C / -czf "$dest/cccc-wg-$stamp.tgz" var/lib/cccc/home srv/wg etc/cccc-wg
sha256sum "$dest/cccc-wg-$stamp.tgz" > "$dest/cccc-wg-$stamp.tgz.sha256"
ls -1t "$dest"/cccc-wg-*.tgz | tail -n +8 | while read -r old; do rm -f -- "$old" "$old.sha256"; done
echo "$dest/cccc-wg-$stamp.tgz"
