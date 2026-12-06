# CI guests reach GARM through the node

GARM runners fetch their metadata and post callbacks to a single global URL. GARM controls that URL for every runner, so a node does not change it. Instead, each node that hosts CI guests forwards the URL's address to the GARM host over the tailnet. The existing Incus runner hosts already work this way with a oneshot unit.

## Node standard

- `scripts/garm-forward.sh` is installed as `/usr/local/sbin/mynebula-garm-forward`, mode 0755.
- `scripts/mynebula-garm-forward.service` is installed in `/etc/systemd/system/` and enabled.
- `/etc/mynebula/garm-forward.env` holds the node config: root-owned, mode 0644, not secret. It is **never** committed.

```sh
GARM_VIP=192.0.2.1          # address in GARM's metadata/callback URL (example only)
GARM_PORT=9997
GARM_TARGET=198.51.100.10   # GARM host's tailnet address (example only)
CI_BRIDGE=ci-br0            # bridge the CI guests use
CI_SUBNET=203.0.113.0/24    # CI guests' subnet (example only)
# GARM_TARGET_PORT defaults to GARM_PORT; TAILNET_IF defaults to tailscale0
```

The example addresses are documentation ranges (RFC 5737). Real values come from the CI seat and stay on the node.

## What it does

The unit replaces one nftables table, `ip mynebula_garm_forward`, atomically:

- **prerouting:** traffic arriving on `CI_BRIDGE` for `GARM_VIP:GARM_PORT` is DNATed to `GARM_TARGET:GARM_TARGET_PORT`.
- **postrouting:** traffic from `CI_SUBNET` leaving `TAILNET_IF` for that one target is masqueraded.

The masquerade covers only GARM, not the whole tailnet.

`apply` refuses to run if `net.ipv4.ip_forward` is 0. `remove` (ExecStop) deletes only this table. `print` renders the ruleset without touching the kernel.

## Nodes that already filter forwarding

nftables evaluates every base chain on a hook, and a drop in any of them is final. A node with fail-closed tenant isolation therefore needs one rule in its own forward chain, ahead of its drop:

```
iifname "<CI_BRIDGE>" oifname "<TAILNET_IF>" ct status dnat ip daddr <GARM_TARGET> tcp dport <GARM_TARGET_PORT> accept
```

It also needs the matching established/related return path, if the chain doesn't already allow it. That rule belongs to the node's isolation config, not to this unit.

## Verify

```sh
sudo mynebula-garm-forward print
systemctl status mynebula-garm-forward
sudo nft list table ip mynebula_garm_forward    # counters rise when a guest connects
```

From a CI guest: `timeout 5 bash -c '</dev/tcp/<GARM_VIP>/<GARM_PORT>'` succeeds.
