# CCCC working groups on lxc-7550: runbook

How to start, run, back up and tear down a CCCC working group in its own LXC container on lxc-7550. Each working group gets its own container on the isolated tenant network. Follow it from zero.

First proven 2026-11-30 (T135):
- `wg-test-1` (VM 29, group `g_b550aa6a0038`) is left running as the reference.
- `wg-test-2` (VM 30) was built with the final scripts, rebooted, backed up, restored and terminated.

Scripts: `scripts/cccc-wg/`.

## 1. Layout

```
nebula-7550 (KVM node, webclip front end)
└── lxc-7550           KVM VM 5, 4 vCPU / 16 GB, OpenNebula LXC host (lxc-host-vm.md)
    ├── tenant-br0     10.20.0.0/24, nft fail-closed isolation (lxc-host-vm.md §7)
    └── one-<id>       one container per working group, template `cccc-wg` (id 9)
        ├── /usr/local/bin/cccc      pinned release, sha-checked
        ├── user cccc                 runs the daemon and every actor; not root
        ├── /var/lib/cccc/home        CCCC_HOME (groups, ledgers, secrets/)
        ├── /srv/wg/<name>            the group's scope (project root)
        ├── /etc/cccc-wg/groups       "<group_id> <name>" per line; started at boot
        └── /var/backups/cccc-wg      daily consistent tarballs, keep 7
```

**Why one container per working group:**
- A group's actors, credentials and scope share a uid and a filesystem.
- A container boundary keeps one group from reading another's ledger or tokens.

## 2. Sizing, beside ci-2604 and the GPU container

**Host budget.** lxc-7550 is a fixed 16 GB, 4 vCPU VM on the 7550.
- Working groups live inside that allocation, so adding one never touches ci-2604 (8–12 GB) or the T132 GPU container (32 GB cap, on the host itself).
- The 7550 host budget changes only if lxc-7550 is resized.

**Per group** (template `cccc-wg`):

| Setting | Value | Notes |
|---|---|---|
| `MEMORY` | 2048 | Raise to 4096 for 3+ real model actors |
| CPU | 1 | |
| Disk | 2.5 GB image | |
| `LXC_UNPRIVILEGED` | yes | |
| `AUTOSTART` | YES | |

- **Measured on wg-test-1 (2026-11-30):**
  - The cccc daemon with one idle group and a stub seat uses 24 MB RSS.
  - The whole container cgroup uses 342 MiB, including page cache.
- **Estimated, not measured here:** model CLIs (Claude, Codex) at about 0.5–1 GB each while working.

**Capacity:** about 6 groups at 2 GB, or 3 at 4 GB. That leaves about 3 GB for lxc-7550 itself. OpenNebula enforces `MEMORY` as cgroup `memory.max`; check `onehost show lxc-7550` ALLOCATED_MEM before adding.

**Disk:** lxc-7550's root holds every container, 52 GB free on 2026-11-30. Watch it when a scope holds a large repo.

## 3. Access path

```
firestar → ssh root@webclip → ssh root@lxc-7550 → lxc-attach -n one-<id>
```

- `ssh -J` does not work: lxc-7550 trusts webclip's key, not firestar's.
- OpenNebula commands run on webclip as `su - oneadmin`.
- Nothing inside a container listens beyond sshd and DNS. The CCCC Web UI binds 127.0.0.1 only, and the tenant network has no inbound path.

## 4. Start a working group (about 10 minutes)

**4.1 Stage the release once on lxc-7550.** Copy it from firestar's verified copy:

```
cat /srv/CWF/work/cccc-upgrade-0460/cccc-v0.4.60-x86_64-unknown-linux-gnu.tar.gz |
  ssh root@webclip 'ssh root@lxc-7550 "cat > /root/cccc-v0.4.60-x86_64.tar.gz"'
```

- Tarball sha256: `2a6ebaf9…c1c5b`.
- Binary sha256: `35203d86be1fc8e6ed45ab8df222c01fab62fd46f19826908a62054c7e60d202`.

**4.2 Create the container.** On webclip, as oneadmin. The name is opaque: no matter or person names.

```
onetemplate instantiate cccc-wg --name wg-<name>
onevm list --filter NAME=wg-<name>        # wait for runn; note the ID
```

**4.3 Install.** On lxc-7550, with C=one-<id>:

```
lxc-attach -n $C -- install -d -m 0700 /root/wg-stage
tar -C <repo>/scripts/cccc-wg -cf - wg-install.sh wg-backup.sh wg-group-create.sh |
  lxc-attach -n $C -- tar -xf - -C /root/wg-stage
lxc-attach -n $C -- sh -c 'cat > /root/wg-stage/cccc.tgz' < /root/cccc-v0.4.60-x86_64.tar.gz
X="lxc-attach -n $C --clear-env -- env PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
$X bash /root/wg-stage/wg-install.sh /root/wg-stage/cccc.tgz <binary-sha256>
$X bash /root/wg-stage/wg-group-create.sh <name> <seat-id>
```

**What `wg-install.sh` does:**
1. Runs the image-4 repair as a guard (§9). It does nothing on the fixed image.
2. Checks the binary sha and installs it.
3. Creates the `cccc` system user and the directories.
4. Writes and enables three units:
   - `cccc.service`: `cccc daemon run` as `cccc`, hardened (`ProtectSystem=strict`, `NoNewPrivileges`);
   - `cccc-groups.service`: starts every group in `/etc/cccc-wg/groups` after the daemon is up;
   - `cccc-wg-backup.timer`: daily at 17:30 UTC.

**What `wg-group-create.sh` does:** attaches `/srv/wg/<name>` as the scope, adds a stub custom seat (`bash`), registers the group for autostart and starts it. It prints the group id.

**4.4 Verify.**

```
$X runuser -u cccc -- env CCCC_HOME=/var/lib/cccc/home HOME=/var/lib/cccc cccc status
```

Expect `Daemon: running` and the group `[running]`. Then reboot once (`onevm reboot <id>` on webclip) and check the same again.

## 5. Real actors and credentials

- **Install the model runtimes as the `cccc` user.** The image has none. Use the vendor installers for Claude Code and Codex, then `cccc runtime` to confirm.
- **Credentials are entered by the owner, never copied.** The owner logs in interactively as `cccc` inside the container (`claude` / `codex login`). No agent copies tokens between hosts or containers.
- Add actors with `cccc actor add … --group <id>` as `cccc`, then remove the stub seat.

## 6. Networking and isolation

The container sits on `tenant-net` (VN_MAD=dummy, `tenant-br0`) and inherits T117's fail-closed nft (lxc-host-vm.md §7).

**Checked from wg-test-1 on 2026-11-30:**

| Destination | Result |
|---|---|
| Internet (HTTPS to github.com) | allowed, 200 |
| webclip on the tailnet | blocked |
| The 7550's NAT net (192.168.122.1) | blocked |
| lxc-7550's own sshd (10.20.0.1:22) | blocked |
| Another container | blocked by bridge forward drop and anti-spoof |

**Consequence:** a group here cannot reach firestar's groups or any tailnet service. Linking it to the fleet would need a CCCC membership or `cccc direct` path, which is not designed yet. Until then each group is self-contained and talks only to its model APIs.

## 7. Backup and restore

**Backup** (`wg-backup.sh`, daily via the timer, or by hand):
- Stops `cccc-groups` and `cccc` for a few seconds, for a consistent copy.
- Tars `var/lib/cccc/home`, `srv/wg` and `etc/cccc-wg`, writes a `.sha256`, and restarts.
- Keeps 7, at mode 0600 in a 0700 directory.
- The tarball includes `CCCC_HOME/secrets/`.

**Off-host copy:** pull the newest tarball through the access path. Store it only on an encrypted, onshore target. The target is the owner's restic decision (deployment-status.md).

**Restore** (tested on wg-test-2):

```
cd /var/backups/cccc-wg && sha256sum -c <file>.sha256
systemctl stop cccc-groups.service cccc.service
mv /var/lib/cccc/home /var/lib/cccc/home.old; mv /srv/wg /srv/wg.old
tar -C / -xzpf <file>
systemctl start cccc.service cccc-groups.service
```

**To move a group to a fresh container:** run §4.2 and §4.3 without `wg-group-create.sh`, then restore.

## 8. Teardown

1. Run one last backup and copy it off-host (§7).
2. On webclip: `onevm terminate --hard <id>`.
3. Check:
   - `onevm list` no longer shows it;
   - on lxc-7550, `lxc-ls -f` and `/var/lib/lxc` have no `one-<id>`;
   - the anti-spoof entry is gone (the timer removes it within 15 s).

Verified on wg-test-2 (VM 30).

## 9. Known issues

- **Image 4 (`ubuntu-26.10-lxc`, marketplace app 192) was half-configured. Fixed in the image on 2026-11-30.**
  - **What was wrong:**
    - `dbus` and `one-context` were unpacked but not configured.
    - On first boot, systemd's `preset-all` enabled `one-context-reconfigure-delayed`, `-reconfigure` and `-force` in `multi-user.target`. All three are `After=one-context.service`, and one-context is itself `After=multi-user.target`, so that made ordering cycles.
    - The delayed unit's cycle never resolved: boot never finished, the hostname stayed `LXCNAME`, and any unit start failed with `Transaction order is cyclic`.
  - **The fix:** `scripts/lxc-image/fix-ubuntu-lxc-image.sh`, run on lxc-7550 against the image file.
    - It configures the packages in a chroot, with `policy-rc.d` stopping any service start.
    - It ships `/etc/systemd/system-preset/10-one-context-delayed.preset`, which keeps those three units out of multi-user.
    - It keeps a sparse `.prev-<UTC>` copy of the original beside the image: `datastores/103/f102…e3d.prev-20261130T141151Z`.
  - **Proof:** img-test-2 (VM 32) was built from the fixed image with no per-container steps.
    - Boot finished with no jobs pending and zero `ordering cycle` lines in the journal.
    - The hostname was set, `dpkg --audit` was empty, and one-context and dbus were active.
    - The VM was then terminated.
  - `wg-install.sh` still runs the same repair as a guard. It does nothing on the fixed image.
  - **Re-run the fix script on any LXC marketplace image imported later.**
- **`netplan-configure.service` fails inside containers.** It is cosmetic (lxc-host-vm.md §5), so `is-system-running` says `degraded`.
- **`onevm reboot` does not regenerate the LXC config.** Use undeploy plus resume after a template change.
- **The CCCC Web UI is not started.** `daemon run` serves the API only. Use the CLI over the access path.

## 10. Upgrading cccc

1. Stage the new tarball on lxc-7550 after checking its SHA256SUMS.
2. In each container: run a backup, then `systemctl stop cccc-groups cccc`.
3. Install the new binary (`wg-install.sh` with the new tarball and sha is idempotent).
4. `systemctl start cccc cccc-groups`, then `cccc status`.

Upgrade one group first, then the rest.

## 11. v2: own quota volume, no sudo (eagle #209 Fix 1)

**Group volume disk.** `lxc-7550` has a dedicated 400 GB disk, `vdb`: a volatile disk on DS 102, hot-attached on 2026-11-30.
- Formatted btrfs, labelled `wgvol`.
- Mounted at `/srv/wgvol` with `compress=zstd:3,noatime,user_subvol_rm_allowed,nofail`, persistent through fstab.
- Quotas (qgroups) are enabled.
- No root on the 7550 host is involved.
- It lives as long as the VM does. Group state is still backed up per §7.

**Per group:** `scripts/cccc-wg/wg-volume.sh <vm-id> <name> <limit>`, run as root on webclip.
- It creates `/srv/wgvol/<name>`, owned by the container's mapped root (host uid 600100001), with a qgroup limit.
- It writes the LXC profile `wg_<name>`, which bind-mounts it at `/srv/wg`. The target is relative, `srv/wg`, because absolute targets are silently ignored.
- It syncs the profile to the host, sets `LXC_PROFILES` and redeploys.
- Two gotchas:
  - A RAW `lxc.mount.entry` is dropped, because the driver's own `lxc.mount.entry` key wins the merge in `opennebula_vm.rb`.
  - `onevm reboot` doesn't regenerate the config, so the script uses undeploy plus resume.
- Move any existing `/srv/wg` content first: stop cccc, tar it out, and extract it again after the redeploy.

**Proven on wg-test-1 (2026-11-30 21:46Z):**
- `/srv/wg` is `/dev/vdb[/wg-test-1]` (btrfs).
- The cccc user writing random data hit `Disk quota exceeded` at exactly 2 GiB. The limit is now 5 GiB.
- `sudo -n` as cccc is refused.
- The group was restored from its tarball and is `[running]`.

**Still open for v2:**
- Done: the image's `ubuntu` user is removed from `sudo` and locked with a nologin shell by `wg-install.sh`. Also applied to wg-test-1.
- Done (21:55Z): `lxc.apparmor.profile=generated` replaces `unconfined`. The `cccc-wg` template (id 9) and wg-test-1 now run under LXC's generated per-container profile, in **enforce** mode. Boot, the `/srv/wg` bind mount, the cccc daemon and the group all work, and the only failed unit is the known cosmetic netplan one. `tenant-lxc` (id 7) still has `unconfined`: that's T117's design, changed only with that owner.
- Coordination path to firestar's cccc: one port-scoped allow rule in `lxc-7550`'s nft.
- Resize `lxc-7550` (it's 16 GB / 4 vCPU today) before real groups arrive.
- Harness sign-in: the owner's question A.

## Version record

| Date (UTC) | Container | Change |
|---|---|---|
| 2026-11-30 15:32 | wg-test-1 | v0.4.60 (`35203d86…`) to fork v0.4.62 `7a680d78` (`f9b2506a…`). The binary came from webclip's installed copy and was sha-checked at each hop. Rollback binary at `/usr/local/lib/cccc-rollback/`. Group resumed. |

The fleet's current x86-64 pin is fork v0.4.62, binary sha256 `f9b2506aa3b1f0c7c0fbcf886a206f7b28d3066cdc2f6f574cc2ff59df9e4133`. Stage that binary with §4.1. It comes from the private candidate release or from webclip's installed copy, never through firestar. §4's v0.4.60 tarball is the original proof.

## Proof record

| Date (UTC) | Container | Result |
|---|---|---|
| 2026-11-30 14:02 | wg-test-1, VM 29, g_b550aa6a0038 | Running. Survived a reboot. Backup timer next run 17:33Z. Isolation checks as §6. AUTOSTART=YES. Left running as the reference. |
| 2026-11-30 14:15 | img-test-2, VM 32 | Fixed image 4, with no per-container fixes. Clean boot: no cycles, no pending jobs, hostname set. Terminated. |
| 2026-11-30 14:07 | wg-test-2, VM 30, g_9efa55064008 | Built from zero with the final scripts. Reboot: hostname set, group running. Backup OK, restore OK. Terminated, and lxc-7550 is clean. |
