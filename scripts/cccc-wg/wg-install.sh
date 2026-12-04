#!/usr/bin/env bash
# Run as root INSIDE a fresh tenant-lxc container. Installs one pinned cccc,
# a non-root service user, and two units: the daemon, and group autostart.
# Needs wg-backup.sh beside it.
# Usage: bash wg-install.sh /path/to/cccc-vX-x86_64-unknown-linux-gnu.tar.gz SHA256_OF_BINARY
set -Eeuo pipefail
tarball=$1; want=$2
[[ $EUID == 0 ]] || { echo 'run as root in the container' >&2; exit 1; }
work=$(mktemp -d); trap 'rm -rf -- "$work"' EXIT
# Guard, a no-op on images fixed by scripts/lxc-image/fix-ubuntu-lxc-image.sh.
# Unfixed image 4 (ubuntu-26.10-lxc) ships dbus and one-context unpacked but not
# configured, and one-context-reconfigure-delayed enabled in multi-user, which
# makes a boot ordering cycle (boot never finishes, hostname stays LXCNAME).
DEBIAN_FRONTEND=noninteractive dpkg --configure -a
systemctl disable one-context-reconfigure-delayed.service 2>/dev/null || true
tar -xzf "$tarball" -C "$work" --strip-components=1
got=$(sha256sum "$work/cccc" | cut -d' ' -f1)
[[ $got == "$want" ]] || { echo "binary sha mismatch: $got" >&2; exit 1; }
install -m 0755 -o root -g root "$work/cccc" /usr/local/bin/cccc
# No sudo-capable login users besides root (eagle #209): the image ships "ubuntu" in sudo.
if id ubuntu >/dev/null 2>&1; then gpasswd -d ubuntu sudo >/dev/null 2>&1 || true; usermod -L -s /usr/sbin/nologin ubuntu; fi
id cccc >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/cccc --shell /bin/bash cccc
install -d -m 0750 -o cccc -g cccc /var/lib/cccc/home /srv/wg
install -d -m 0755 /etc/cccc-wg
[[ -f /etc/cccc-wg/groups ]] || install -m 0644 /dev/null /etc/cccc-wg/groups
cat > /etc/systemd/system/cccc.service <<'UNIT'
[Unit]
Description=CCCC daemon (working groups)
After=network.target

[Service]
User=cccc
Group=cccc
Environment=CCCC_HOME=/var/lib/cccc/home
Environment=HOME=/var/lib/cccc
WorkingDirectory=/var/lib/cccc
ExecStart=/usr/local/bin/cccc daemon run --host 127.0.0.1 --port 8848
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/var/lib/cccc /srv/wg /tmp

[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/cccc-groups.service <<'UNIT'
[Unit]
Description=Start the CCCC groups listed in /etc/cccc-wg/groups
After=cccc.service
Requires=cccc.service

[Service]
Type=oneshot
RemainAfterExit=yes
User=cccc
Group=cccc
Environment=CCCC_HOME=/var/lib/cccc/home
Environment=HOME=/var/lib/cccc
ExecStart=/bin/bash -c 'for i in $(seq 60); do cccc daemon status 2>/dev/null | grep -qi running && break; sleep 1; done; rc=0; while read -r g _; do [[ -z $g || $g == \#* ]] && continue; cccc group start --group "$g" || rc=1; done < /etc/cccc-wg/groups; exit $rc'

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
install -m 0750 -o root -g root "$(dirname "$0")/wg-backup.sh" /usr/local/sbin/wg-backup.sh
cat > /etc/systemd/system/cccc-wg-backup.service <<'UNIT'
[Unit]
Description=Daily consistent backup of CCCC working-group state
[Service]
Type=oneshot
ExecStart=/bin/bash /usr/local/sbin/wg-backup.sh
UNIT
cat > /etc/systemd/system/cccc-wg-backup.timer <<'UNIT'
[Unit]
Description=Daily CCCC working-group backup
[Timer]
OnCalendar=*-*-* 17:30:00 UTC
RandomizedDelaySec=10m
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable cccc.service cccc-groups.service cccc-wg-backup.timer
systemctl start cccc.service cccc-wg-backup.timer
/usr/local/bin/cccc --version
