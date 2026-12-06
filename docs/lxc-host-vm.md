# LXC host VM runbook

> Legacy recovery guide for existing KVM-hosted LXC deployments, including 7550. New 7551 uses direct bare-metal OpenNebula LXC. Do not delete or migrate existing workloads until the pilot is qualified.

The LXC host VM puts trusted Linux services in LXC containers on a KVM node. `opennebula-node-lxc` conflicts with `opennebula-node-kvm`, so LXC runs inside one OpenNebula-managed KVM VM. That VM is enrolled as a second OpenNebula host in its **own cluster**.

First built 2026-11-23 on nebula-7550 as `lxc-7550`.

## 1. Clusters first
Shared-TM datastores are node-local paths, so each host gets a cluster holding only its own datastores and networks:
```
onecluster create <node>          # node + base-images + system-<node> + NAT vnet
onecluster create lxc-<node>      # LXC host + lxc-images + lxc-system + lxcbr0 vnet
```

## 2. The VM (OpenNebula template `lxc-host`)
- **Size:** Ubuntu 24.04 cloud image (a supported OpenNebula node OS), 4 vCPU, 16 GB, 60 GB thin qcow2.
- **Network:** NIC on the node's NAT vnet.
- **Template:** `AUTOSTART=YES`, free-page-reporting RAW, zram via cloud-init (see host-policy.md).

## 3. Inside the VM (as root)
1. Join Tailscale with `--hostname lxc-<node> --accept-dns=false`, using a key file that is shredded after use.
2. Add the OpenNebula 7.4 apt repo for Ubuntu 24.04 (same keyring as the node), then `apt-get install opennebula-node-lxc opennebula-prometheus-kvm`.
3. Install the frontend's oneadmin public key into `/var/lib/one/.ssh/authorized_keys`, and add a `/etc/hosts` line for the frontend's tailnet IP.
4. `/etc/default/lxc-net`: `LXC_DHCP_RANGE="10.0.3.2,10.0.3.99"`, `LXC_DHCP_MAX="98"`. This keeps DHCP out of the OpenNebula address range (10.0.3.100-199); otherwise leases collide.
5. Pre-create `/var/lib/one/datastores/<image-ds-id>` and `<system-ds-id>` (owner oneadmin, mode 0775) BEFORE `onedatastore create`.

## 4. Frontend (as oneadmin)
```
onehost create lxc-<node>.<tailnet> -i lxc -v lxc --cluster lxc-<node>
onedatastore create (IMAGE_DS fs, TM_MAD=shared, BRIDGE_LIST=lxc-<node>.<tailnet>) --cluster lxc-<node>
onedatastore create (SYSTEM_DS, TM_MAD=shared, BRIDGE_LIST=...) --cluster lxc-<node>
onevnet create (VN_MAD=dummy, BRIDGE=lxcbr0, AR 10.0.3.100/100, GW+DNS 10.0.3.1) --cluster lxc-<node>
onemarket enable 1                                  # Linux Containers
onemarketapp export <app> <name> -d <lxc image ds>
```

## 5. Container defaults
- **Unprivileged:** the Linux Containers marketplace templates set `LXC_UNPRIVILEGED="false"` (privileged). Set `LXC_UNPRIVILEGED="yes"` on every exported template.
  - Unprivileged works on Ubuntu 24.04 with `kernel.apparmor_restrict_unprivileged_userns=1`, because root starts the container (uid_map `0 600100001 65536`).
- **Limits:** OpenNebula `MEMORY`/`CPU` are enforced as cgroup v2 `memory.max` and `cpu.weight`. `free` inside a container shows the host VM's memory (no lxcfs); that's display only.
- **Known cosmetic issue:** `netplan-configure.service` fails inside containers (udev reload), so `systemctl is-system-running` reports `degraded`.

## 6. Per-customer containers: what was measured (T114, 2026-11-24, lxc-7550)
Trial containers on a test bridge, then removed. Raw logs: SYSTEMS `research/mynebula/lxc-trial/RESULTS.md`.

- **Security groups are not enforced as built** (`bridge`/`dummy` vnets; `fw`, the one driver the SG code binds to, is untested for LXC NICs).
  - `SGDriver` binds only `VN_MAD='fw'` (`vnm/sg_driver.rb:27`, `vnm/fw/post:43-51`), and `bridge/update_sg` is `exit 0`.
  - The SG rules use `-m physdev`, which needs `br_netfilter`. The driver never loads it, and it is not loaded on lxc-7550.
  - The SGs are recorded on the NIC, but no firewall state is created.
- **Isolation that works: an nft bridge-family drop per tenant bridge.**
  - `table bridge iso { chain forward { type filter hook forward priority 0; meta ibrname "<bridge>" drop } }`
  - It blocks ICMP, TCP, ARP and IPv6 link-local in both directions.
  - **It is not anti-spoofing.** While A held B's IP and then B's MAC, A still couldn't reach B, but the host lost B (ARP conflict), so A can disrupt or hijack B's traffic to the gateway. Each veth needs an IP/MAC binding (nft bridge `ether saddr`/`ip saddr` per port); untested.
  - It survives a container reboot (veth replug) and covers a new container with no manual step.
  - The gateway, egress and DNS still work.
  - **It is runtime-only.** Persist it (nftables.conf or a unit) or it is gone after an LXC host VM reboot.
- **Outward reach is the real gap.** An isolated container still reaches:
  - everything on the LXC host VM (sshd 22, node_exporter 9100, rpcbind 111);
  - the node's NAT network 192.168.122.0/24;
  - **tailnet peers (firestar, ci-2604), as lxc-7550**, through its masquerade. The log records them as reachable but doesn't say which probe was used.

  This needs inet forward and input rules per tenant subnet before a real customer: allow the gateway's DNS/DHCP, deny the host VM's services, RFC1918 and 100.64.0.0/10, and allow the internet.
- **The UID range is shared.** Every unprivileged container maps to the same host range (`0 600100001 65536`, from lxcrc). Separation rests on mount and PID namespaces, not on UIDs. A per-tenant idmap would be firmer; it is untested.
- **The bridge driver gives no gateway or NAT.** The trial set them up by hand on lxc-7550.
- **btrfs per matter:**
  - **Setup:**
    - a btrfs filesystem made outside the container, mounted `user_subvol_rm_allowed`;
    - one subvolume per matter, chowned to the mapped root uid;
    - bound in through an `LXC_PROFILES` profile, never the top level.
  - **Two gotchas:**
    - with `lxc.rootfs.path = dir:`, the mount destination must be **relative** (`srv/matter-a`). An absolute path is silently ignored, with only a WARN in the trace log.
    - `onevm reboot` does not regenerate the LXC config. Use undeploy plus resume.
  - **What works inside:** subvolume create, snapshot, read-only snapshot and delete.
  - **What fails with EPERM** (needs CAP_SYS_ADMIN in the init userns): list, show, send and quota rescan. Backup (`send`) therefore runs on the host VM.
  - Deleting a read-only snapshot fails with `Read-only file system` (a different cause; `property set ro false` first may work, untested).
  - A qgroup limit set from the host is enforced (EDQUOT).
- **CCCC 0.4.60 runs in an unprivileged container.** The daemon, a group with a scope attached, and a custom seat all ran (`running: true`).
  - Nothing restarts after a container reboot. Production needs a unit or a context script for `cccc daemon start` plus `cccc group start`.

## 7. Tenant network for trusted users (T117, 2026-11-24, lxc-7550)
Evidence: SYSTEMS research/mynebula/lxc-tenant/RESULTS-NET.md.
### Tenant containers (trusted-user network)

Tenant LXC guests live on `tenant-br0` (10.20.0.0/24, gw .1) via vnet
`tenant-net` (VN_MAD=dummy, cluster 101) and template `tenant-lxc`.
Isolation is nftables-only and fail-closed:

- `tenant-nft.service` loads `/etc/tenant-nft/tenant.nft` (tables `inet
  tenant` + `bridge tenant`) BEFORE `lxc.service`; only then does it bring
  `tenant-br0` up with 10.20.0.1/24. If the unit fails, the bridge stays
  down and no tenant traffic can flow.
- `table bridge tenant`: forward drops everything on tenant-br0
  (container-to-container isolation); input jumps `antispoof` then drops
  the rest — a port with no anti-spoof entry gets nothing.
- `tenant-antispoof.timer` (15 s) rebuilds `antispoof` from
  `/var/lib/lxc/one-*/config`; OpenNebula lease MACs encode the IPv4
  (`02:00:<ip-hex>`), so MAC+IP are enforced per port (ether/ip/arp
  saddr). Entries vanish automatically when a container terminates.
- `inet tenant` input: only established/related + DNS :53 to 10.20.0.1;
  everything else from tenant-br0 dropped (v4+v6). Forward: established
  allowed; private/link-local/multicast/tailnet destinations denied;
  new tcp/udp/icmp allowed; masquerade only out `enp3s0`.
- DNS: systemd-resolved `DNSStubListenerExtra=10.20.0.1`; containers use
  static addressing from context (no DHCP on tenant-br0).
- Never enable `nftables.service` (`/etc/nftables.conf` flushes the whole
  ruleset) and never `flush ruleset` — Tailscale and lxc tables must stay.
- Caveat: a container that changes its MAC can briefly poison the bridge
  FDB for the victim's MAC (seconds, self-healing); its own traffic is
  still dropped by anti-spoof.

- Follow-up: close the 1–2 s MAC-spoof FDB flap by having the reconciler set `learning off` and a static FDB entry per tenant port.
