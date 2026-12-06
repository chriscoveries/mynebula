#!/bin/sh
# Apply mynebula host policy (docs/host-policy.md) on a node. Idempotent; run as root.
# CPU_CAP_W: optional laptop override, default 30 W when a battery is present.
set -eu
log(){ echo "apply-host-policy: $*"; }
is_laptop(){ grep -qxF Battery /sys/class/power_supply/*/type 2>/dev/null; }
# The new confirmed-install path skips VM-specific KSM setup.
native_lxc=false
case "${1:-}" in
  --native-lxc) native_lxc=true ;;
  "") ;;
  *) echo 'Usage: apply-host-policy.sh [--native-lxc]' >&2; exit 2 ;;
esac
# Per-host overrides (e.g. CPU_CAP_W=20); laptop defaults below still apply when unset
[ -f /etc/mynebula/host.env ] && . /etc/mynebula/host.env

# 1. Power cap applies only with a battery.
if is_laptop; then
  CPU_CAP_W=${CPU_CAP_W:-30}
  case "$CPU_CAP_W" in ''|*[!0-9]*) log "CPU cap must be numeric"; exit 1;; esac
  cat > /usr/local/sbin/mynebula-cpu-cap <<'S'
#!/bin/sh
# Re-applied by timer: thermald/firmware rewrite RAPL limits after boot. Logs only on drift.
W=${CPU_CAP_W:-30}; U=$((W*1000000))
for z in /sys/class/powercap/intel-rapl:0; do
  [ -w $z/constraint_0_power_limit_uw ] || continue
  for c in 0 1; do
    cur=$(cat $z/constraint_${c}_power_limit_uw)
    if [ "$cur" != "$U" ]; then
      echo $U > $z/constraint_${c}_power_limit_uw
      logger -t mynebula-cpu-cap "$z c$c was $((cur/1000000))W -> ${W}W"
    fi
  done
done
S
  chmod 0755 /usr/local/sbin/mynebula-cpu-cap
  printf '[Unit]\nDescription=MyNebula CPU package power cap (RAPL)\nAfter=thermald.service\n[Service]\nType=oneshot\nEnvironment=CPU_CAP_W=%s\nExecStart=/usr/local/sbin/mynebula-cpu-cap\n' "$CPU_CAP_W" > /etc/systemd/system/mynebula-cpu-cap.service
  printf '[Unit]\nDescription=Re-apply MyNebula CPU power cap every minute\n[Timer]\nOnBootSec=20s\nOnCalendar=*:*:00\nAccuracySec=5s\n[Install]\nWantedBy=timers.target\n' > /etc/systemd/system/mynebula-cpu-cap.timer
  systemctl daemon-reload
  systemctl stop mynebula-cpu-cap.service 2>/dev/null || true
  systemctl enable --now mynebula-cpu-cap.timer
  TIMERS=$(systemctl list-timers mynebula-cpu-cap.timer --no-pager 2>&1 || true)
  printf '%s\n' "$TIMERS"
  if ! printf '%s\n' "$TIMERS" | awk '$0 ~ /mynebula-cpu-cap\.timer/ && $1 !~ /^[-]+$/ && $1 != "n/a" {ok=1} END{exit !ok}'; then
    echo "apply-host-policy: mynebula-cpu-cap.timer has no NEXT" >&2
    exit 1
  fi
  log "CPU cap ${CPU_CAP_W} W (timer)"
else
  log "no battery: no laptop CPU cap"
fi

# 1b. No turbo on laptops (owner policy: quiet over fast; runtime value + tmpfiles persistence)
if is_laptop && [ -w /sys/devices/system/cpu/intel_pstate/no_turbo ]; then
  printf 'w /sys/devices/system/cpu/intel_pstate/no_turbo - - - - 1\n' > /etc/tmpfiles.d/mynebula-no-turbo.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/mynebula-no-turbo.conf || log "no_turbo tmpfiles unsupported"
  log "no_turbo=$(cat /sys/devices/system/cpu/intel_pstate/no_turbo)"
elif is_laptop && [ -w /sys/devices/system/cpu/cpufreq/boost ]; then
  printf 'w /sys/devices/system/cpu/cpufreq/boost - - - - 0\n' > /etc/tmpfiles.d/mynebula-no-turbo.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/mynebula-no-turbo.conf
fi

if is_laptop && [ -w /sys/firmware/acpi/platform_profile ] &&
   grep -qw quiet /sys/firmware/acpi/platform_profile_choices; then
  printf 'w /sys/firmware/acpi/platform_profile - - - - quiet\n' > /etc/tmpfiles.d/mynebula-quiet.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/mynebula-quiet.conf
fi

# 1c. energy_performance_preference=balance_power on laptops (gentler freq ramps, fewer fan starts)
if is_laptop && [ -e /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference ]; then
  printf 'w /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference - - - - balance_power\n' > /etc/tmpfiles.d/mynebula-epp.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/mynebula-epp.conf || log "EPP tmpfiles unsupported"
  log "EPP=$(cat /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference)"
fi

# 2. RAPL energy readable for the Prometheus node exporter
echo 'SUBSYSTEM=="powercap", ACTION=="add", RUN+="/bin/chmod 0444 /sys%p/energy_uj"' > /etc/udev/rules.d/60-rapl-readable.rules
chmod 0444 /sys/class/powercap/intel-rapl*/energy_uj /sys/class/powercap/intel-rapl*/intel-rapl*/energy_uj 2>/dev/null || true

# 3. KSM is legacy KVM policy; do not enable it on a fresh native LXC host.
if ! "$native_lxc"; then
if is_laptop; then
  cat > /etc/tmpfiles.d/mynebula-ksm.conf <<'K'
w /sys/kernel/mm/ksm/run - - - - 1
w /sys/kernel/mm/ksm/advisor_mode - - - - none
w /sys/kernel/mm/ksm/pages_to_scan - - - - 100
w /sys/kernel/mm/ksm/sleep_millisecs - - - - 200
w /sys/kernel/mm/ksm/use_zero_pages - - - - 1
K
else
  cat > /etc/tmpfiles.d/mynebula-ksm.conf <<'K'
w /sys/kernel/mm/ksm/run - - - - 1
w /sys/kernel/mm/ksm/advisor_mode - - - - scan-time
w /sys/kernel/mm/ksm/advisor_max_cpu - - - - 10
w /sys/kernel/mm/ksm/advisor_target_scan_time - - - - 200
w /sys/kernel/mm/ksm/use_zero_pages - - - - 1
w /sys/kernel/mm/ksm/smart_scan - - - - 1
K
fi
systemd-tmpfiles --create /etc/tmpfiles.d/mynebula-ksm.conf || log "KSM advisor unsupported by this kernel (needs 6.9+)"
log "KSM: run=$(cat /sys/kernel/mm/ksm/run) advisor=$(cat /sys/kernel/mm/ksm/advisor_mode 2>/dev/null || echo n/a)"
fi

# 4. Frontend name over the tailnet (FRONTEND_NAME / FRONTEND_TS_IP)
if [ -n "${FRONTEND_TS_IP:-}" ]; then
  N=${FRONTEND_NAME:?Set FRONTEND_NAME when FRONTEND_TS_IP is configured}
  grep -q " $N\b" /etc/hosts || echo "$FRONTEND_TS_IP $N # mynebula frontend (tailnet)" >> /etc/hosts
  log "hosts: $N -> $FRONTEND_TS_IP"
fi

# 5. Base-image dir on root (datastore symlink is created per datastore id by the frontend step)
if [ -n "${BASE_IMAGE_DIRECTORY:-}" ]; then
  install -d -o oneadmin -g oneadmin -m 0750 "$BASE_IMAGE_DIRECTORY"
fi
# 6. Whole-platform power (RAPL psys) for Prometheus via the node_exporter textfile collector
install -d -m 0755 /var/lib/node_exporter/textfile
cat > /usr/local/sbin/mynebula-psys-prom <<'Q'
#!/bin/sh
D=/var/lib/node_exporter/textfile; Z=$(grep -l "^psys$" /sys/class/powercap/intel-rapl:*/name 2>/dev/null | head -1)
[ -n "$Z" ] || exit 0
E=$(cat $(dirname $Z)/energy_uj)
printf "# HELP mynebula_rapl_psys_joules_total RAPL psys (whole platform) energy.\n# TYPE mynebula_rapl_psys_joules_total counter\nmynebula_rapl_psys_joules_total %s\n" $(awk -v e=$E 'BEGIN{printf "%.6f", e/1000000}') > $D/psys.prom.$$ && mv $D/psys.prom.$$ $D/psys.prom
Q
chmod 0755 /usr/local/sbin/mynebula-psys-prom
printf '[Unit]\nDescription=MyNebula psys energy for node_exporter\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/mynebula-psys-prom\n' > /etc/systemd/system/mynebula-psys-prom.service
printf '[Unit]\nDescription=MyNebula psys energy every 15s\n[Timer]\nOnBootSec=10s\nOnUnitActiveSec=15s\nAccuracySec=1s\n[Install]\nWantedBy=timers.target\n' > /etc/systemd/system/mynebula-psys-prom.timer
if systemctl list-unit-files opennebula-node-exporter.service >/dev/null 2>&1; then
  mkdir -p /etc/systemd/system/opennebula-node-exporter.service.d
  printf '[Service]\nExecStart=\nExecStart=/usr/bin/node_exporter --collector.textfile.directory=/var/lib/node_exporter/textfile\n' > /etc/systemd/system/opennebula-node-exporter.service.d/textfile.conf
fi
systemctl daemon-reload; systemctl enable --now mynebula-psys-prom.timer
systemctl try-restart opennebula-node-exporter.service || true
log "psys exporter: mynebula_rapl_psys_joules_total"

# 7. Fan start/on-time counters for hosts with dell_smm hwmon (quiet-host proof metric;
#    2 s poll -> node_exporter textfile; Prometheus side: increase(mynebula_fan_starts_total[1h]))
if grep -l '^dell_smm$' /sys/class/hwmon/hwmon*/name >/dev/null 2>&1; then
  install -d -m 0755 /var/lib/mynebula-fan-counter
  cat > /usr/local/sbin/mynebula-fan-counter <<'F'
#!/bin/sh
# mynebula-fan-counter: poll dell_smm fan RPM every ~2 s and expose monotonic
# counters via the node_exporter textfile collector:
#   mynebula_fan_starts_total{fan}      off->on transitions
#   mynebula_fan_on_seconds_total{fan}  seconds with rpm > 0
# Counters persist in /var/lib/mynebula-fan-counter so they survive restarts.
D=/var/lib/node_exporter/textfile
S=/var/lib/mynebula-fan-counter
H=$(grep -l '^dell_smm$' /sys/class/hwmon/hwmon*/name 2>/dev/null | head -1 | xargs -r dirname)
[ -n "$H" ] || { echo "mynebula-fan-counter: no dell_smm hwmon" >&2; exit 1; }
mkdir -p "$S"

last=0
while :; do
  now=$(date +%s)
  dt=$((now - last)); last=$now
  [ "$dt" -lt 1 ] && dt=1
  [ "$dt" -gt 10 ] && dt=2
  out=$D/fan.prom.$$
  {
    echo '# HELP mynebula_fan_starts_total Fan off->on transitions (dell_smm).'
    echo '# TYPE mynebula_fan_starts_total counter'
    echo '# HELP mynebula_fan_on_seconds_total Seconds with fan rpm > 0 (dell_smm).'
    echo '# TYPE mynebula_fan_on_seconds_total counter'
    for f in "$H"/fan*_input; do
      [ -r "$f" ] || continue
      fan=$(basename "$f" _input)
      rpm=$(cat "$f" 2>/dev/null); case $rpm in ''|*[!0-9]*) rpm=0;; esac
      prev=$(cat "$S/$fan.prev" 2>/dev/null); case $prev in ''|*[!0-9]*) prev=-1;; esac
      starts=$(cat "$S/$fan.starts" 2>/dev/null); case $starts in ''|*[!0-9]*) starts=0;; esac
      onsec=$(cat "$S/$fan.onsec" 2>/dev/null); case $onsec in ''|*[!0-9]*) onsec=0;; esac
      [ "$prev" = 0 ] && [ "$rpm" -gt 0 ] && starts=$((starts+1))
      [ "$rpm" -gt 0 ] && onsec=$((onsec+dt))
      echo "$rpm" > "$S/$fan.prev"
      echo "$starts" > "$S/$fan.starts"
      echo "$onsec" > "$S/$fan.onsec"
      echo "mynebula_fan_starts_total{fan=\"$fan\"} $starts"
      echo "mynebula_fan_on_seconds_total{fan=\"$fan\"} $onsec"
    done
  } > "$out" && mv "$out" "$D/fan.prom" || rm -f "$out"
  sleep 2
done
F
  chmod 0755 /usr/local/sbin/mynebula-fan-counter
  printf '[Unit]\nDescription=MyNebula fan start/on-time counters for node_exporter\n[Service]\nType=simple\nExecStart=/usr/local/sbin/mynebula-fan-counter\nRestart=always\nRestartSec=5\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/mynebula-fan-counter.service
  systemctl daemon-reload
  systemctl enable --now mynebula-fan-counter.service
  log "fan counters: mynebula_fan_starts_total mynebula_fan_on_seconds_total"
else
  log "no dell_smm hwmon: no fan counters"
fi
log "done"
