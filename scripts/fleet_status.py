#!/usr/bin/python3 -I
"""fleet_status: read-only READY/NOT table for every fleet host.

Reads /etc/hostops/fleet.toml (see etc/fleet.toml in the repo) and probes each
non-skipped host in parallel over the ssh routes already in use (the tool
must run as root and delegates ssh to `sudo -u agent`). Local host
(route "local") is probed in-process.

Per host it reports: pending updates and the security count, reboot-required,
uptime and kernel, disk, the inventory check_units state, how the host
returns (route + console), and READY/NOT with the reason.

Read-only: every remote command is a status query; nothing is installed,
restarted or written. Exit 0 always — the table is the answer, NOT rows are
data, not tool failure.

  fleet_status.py [--toml FILE] [--timeout SEC]

Stdlib only.
"""

import concurrent.futures
import re
import subprocess
import sys
import time
import tomllib

FLEET_TOML = "/etc/hostops/fleet.toml"
SSH = ["sudo", "-u", "agent", "ssh", "-o", "BatchMode=yes",
       "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5",
       "-o", "ServerAliveCountMax=1"]

# One POSIX sh probe; prints key=value lines. Read-only on every pkg manager.
PROBE = r"""
echo "KERNEL=$(uname -r)"
echo "UPTIME_S=$(cut -d' ' -f1 /proc/uptime | cut -d. -f1)"
echo "DISK_FREE_G=$(df -BG --output=avail / 2>/dev/null | tail -1 | tr -dc '0-9')"
echo "DISK_PCT=$(df -P / | awk 'NR==2{gsub(/%/,"",$5);print $5}')"
if command -v apt-get >/dev/null 2>&1; then
  _up=$(apt list --upgradable 2>/dev/null | tail -n +2)
  echo "UPDATES=$(printf '%s\n' "$_up" | grep -c .)"
  echo "SECURITY=$(printf '%s\n' "$_up" | grep -c 'security')"
  [ -f /var/run/reboot-required ] && echo "REBOOT_REQUIRED=1" || echo "REBOOT_REQUIRED=0"
else
  echo "UPDATES=?"; echo "SECURITY=?"; echo "REBOOT_REQUIRED=?"
fi
for u in $CHECK_UNITS; do
  en=$(systemctl is-enabled "$u" 2>/dev/null || echo unknown)
  ac=$(systemctl is-active "$u" 2>/dev/null || echo unknown)
  echo "UNIT_$(echo "$u" | tr '.@-' '___')=${en}:${ac}"
done
"""


def load_hosts(path):
    with open(path, "rb") as f:
        return tomllib.load(f).get("host", [])


def parse_probe(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def probe_local(units, timeout):
    env_units = " ".join(units)
    script = "CHECK_UNITS='" + env_units + "'\n" + PROBE
    try:
        p = subprocess.run(["bash", "-c", script], capture_output=True,
                           text=True, timeout=timeout)
        return parse_probe(p.stdout), None
    except Exception as exc:  # noqa: BLE001 - any failure is a NOT row
        return {}, str(exc)


def probe_remote(route, units, timeout):
    env_units = " ".join(units)
    script = "CHECK_UNITS='" + env_units + "'\n" + PROBE
    argv = SSH + [route, "bash", "-s"]
    try:
        p = subprocess.run(argv, input=script, capture_output=True,
                           text=True, timeout=timeout)
        if p.returncode != 0:
            return {}, "ssh rc=%d %s" % (p.returncode, p.stderr.strip()[:120])
        return parse_probe(p.stdout), None
    except subprocess.TimeoutExpired:
        return {}, "ssh timeout"
    except Exception as exc:  # noqa: BLE001
        return {}, str(exc)


def verdict(host, probe, err):
    """-> (READY|NOT|SKIP, reason). READY means the press can act on it."""
    if host.get("skip"):
        return "SKIP", host.get("skip_reason", "")
    if host.get("press", True) is False:
        upd = probe.get("UPDATES", "?")
        sec = probe.get("SECURITY", "?")
        detail = "; %s updates (%s security)" % (upd, sec) \
            if upd != "?" else ""
        return "NOT", "no sudo route (hyper@ status-only)" + detail
    if err:
        return "NOT", "unreachable via %s (%s)" % (host.get("route"), err)
    bits = []
    upd = probe.get("UPDATES", "?")
    sec = probe.get("SECURITY", "?")
    if upd != "?":
        bits.append("%s updates (%s security)" % (upd, sec))
    if probe.get("REBOOT_REQUIRED") == "1":
        bits.append("reboot-required")
    rr = "; ".join(bits) if bits else "current"
    # A host whose route cannot sudo cannot be upgraded by the press.
    if host.get("route", "").startswith("hyper@"):
        rr += "; no passwordless sudo (status only)"
    return "READY", rr


def fmt_uptime(seconds):
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return "?"
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    return "%dd%dh" % (d, h) if d else "%dh%02dm" % (h, s // 60)


def main(argv):
    t0 = time.time()
    toml_path = FLEET_TOML
    timeout = 25
    if "--toml" in argv:
        toml_path = argv[argv.index("--toml") + 1]
    if "--timeout" in argv:
        timeout = int(argv[argv.index("--timeout") + 1])
    try:
        hosts = sorted(load_hosts(toml_path), key=lambda h: h.get("order", 99))
    except Exception as exc:
        print("fleet_status: cannot read %s: %s" % (toml_path, exc))
        return 2

    results = {}
    live = [h for h in hosts if not h.get("skip")]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {}
        for h in live:
            if h.get("route") == "local":
                futs[ex.submit(probe_local, h.get("check_units", []), timeout)] = h
            elif h.get("route") and h["route"] != "none":
                futs[ex.submit(probe_remote, h["route"],
                               h.get("check_units", []), timeout)] = h
        for fut in concurrent.futures.as_completed(futs):
            results[futs[fut]["name"]] = fut.result()

    cols = ("HOST", "ROLE", "VERDICT", "UPDATES", "SEC", "REBOOT", "UPTIME",
            "KERNEL", "DISK", "UNITS", "RETURNS", "REASON")
    rows = []
    for h in hosts:
        name = h.get("name", "?")
        if h.get("skip"):
            rows.append([name, h.get("role", ""), "SKIP", "-", "-", "-", "-",
                         "-", "-", "-", h.get("console", "-"),
                         h.get("skip_reason", "")])
            continue
        probe, err = results.get(name, ({}, "no probe"))
        v, reason = verdict(h, probe, err)
        units = "; ".join(
            "%s=%s" % (k[5:].replace("___", "."), v)
            for k, v in sorted(probe.items()) if k.startswith("UNIT_")) or "-"
        rows.append([name, h.get("role", ""), v,
                     probe.get("UPDATES", "?"), probe.get("SECURITY", "?"),
                     probe.get("REBOOT_REQUIRED", "?"),
                     fmt_uptime(probe.get("UPTIME_S", "")),
                     probe.get("KERNEL", "?"),
                     (probe.get("DISK_PCT", "?") + "%") if probe.get("DISK_PCT") else "?",
                     units,
                     "%s via %s; console: %s" % (
                         "local" if h.get("route") == "local" else h.get("route"),
                         "ssh" if h.get("route") != "local" else "-",
                         h.get("console", "?")),
                     reason])

    widths = [max(len(str(r[i])) for r in [cols] + rows) for i in range(len(cols))]
    line = "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(cols))
    print(line)
    print("-" * len(line))
    for r in rows:
        print("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip())
    n_ready = sum(1 for r in rows if r[2] == "READY")
    print("\nfleet_status: %d READY, %d NOT, %d SKIP (read-only, %d probed in %.1fs)"
          % (n_ready, sum(1 for r in rows if r[2] == "NOT"),
             sum(1 for r in rows if r[2] == "SKIP"), len(live),
             time.time() - t0))
    return 0


if __name__ == "__main__":
    main(sys.argv[1:])
