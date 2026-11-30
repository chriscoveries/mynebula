# Server updates and reboot windows

This runbook covers four servers. Firestar runs the coordination services, claw runs the GARM controller and local CI, webclip runs CI and the OpenNebula frontend, and nebula-7550 runs the hypervisor. Check the CI and LXC guests during their parent’s validation. The CI guest has no independently approved maintenance and recovery route in this runbook. The separate exit and archive host is outside this service chain. Add a fifth server when an ops owner, a separate window and a tested recovery route are recorded for it.

## Live baseline, 30 November 2026

Readings came from `apt-config dump`, unit state, installed package metadata, `uname -r`, the reboot-required marker and list-only `needrestart`. Refresh them for each window. The `needrestart` service counts below are counts of reported entries. The nebula-7550 check was kernel-only because the read account lacked noninteractive elevation.

| Server | APT and unattended upgrades | Kernel and `needrestart` |
| --- | --- | --- |
| firestar | Ubuntu 24.04.5. Package auto-upgrades are off by owner order. Package-list refresh is configured on. `apt-daily-upgrade.timer` is disabled and inactive. | Running `6.8.0-139-generic`, with `6.8.0-151-generic` installed and reported as expected. Reboot marker present. `needrestart` 3.6 reported `KSTA=3` and 28 service entries. The package audit reported missing metadata for three installed packages. |
| claw | Debian 13. Package auto-upgrades are off by owner order. Both APT timers are active. The `unattended-upgrades` package and service are absent. | Running and expected `6.12.101+deb13-cloud-amd64`. No reboot marker. `needrestart` 3.11 reported `KSTA=1` and nine service entries. |
| webclip | Ubuntu 24.04.3. Periodic unattended upgrades are configured, and the shutdown helper service is active. Both APT timers are disabled and inactive. The last unattended-upgrade completion stamp was 9 January. | Running and expected `6.8.0-94-generic`. No reboot marker. `needrestart` 3.6 reported `KSTA=1` and five service entries. |
| nebula-7550 | Ubuntu 26.04.1. Periodic unattended upgrades are enabled and both APT timers are active. The last completion stamp was 29 November at 19:18 UTC. The release and security origins are configured, with no package blocklist or automatic-reboot override observed. | Running and expected release string `7.0.0-44-generic`. No reboot marker. The kernel-only `needrestart` 3.11 read returned `KSTA=2`, which flags an ABI-compatible upgrade pending even when the release strings match. Ops must run the privileged list-only service check in the window. |

`KSTA=1` means no pending kernel upgrade, `2` flags an ABI-compatible upgrade and `3` flags a version upgrade. Keep both the kernel status and reboot marker in the record. [needrestart batch output](https://github.com/liske/needrestart/blob/master/README.batch.md)

## Update policy

| Server | Routine security updates | Kernel and reboot approval |
| --- | --- | --- |
| firestar | An ops actor reviews and applies explicit security package versions in a staged window. Keep package auto-upgrades off. | Ops may stage the approved kernel. Only the owner may initiate a reboot, after checking that live seats and capture writers are clear. No unattended reboot or delegated reboot. |
| claw | An ops actor reviews and applies explicit security package versions. Keep package auto-upgrades off. Treat service restarts as controller maintenance. | The CI seat coordinates the controller-wide window and gives the go after the owner’s approval. Ops executes the staged change and reboot. |
| webclip | Ops stages security packages while the timers remain inactive. Any return to unattended security updates needs a separately approved APT policy and an observed first run. | The owner approves the window. CI and OpenNebula ops confirm runner and guest drain, then execute. |
| nebula-7550 | Keep unattended updates for approved userspace security packages. Before relying on the split, ops verifies the allowed security origins, package exclusions, service restart behavior and a dry run. Current readings do not establish those exclusions. | The owner approves the window, with CI and VM operators confirming drain and a tested console route. Ops stages the kernel, boot stack, KVM/libvirt or driver changes and executes the reboot. |

Keep kernel images, modules, headers and meta-packages, bootloader, initramfs, microcode and DKMS or GPU driver changes in the staged plan. Review related dependency changes as part of the same transaction. For any host using unattended updates, require automatic reboot to be off and verify that critical services cannot restart outside their approved window. An approved periodic policy must show these bounds in effective APT settings and `unattended-upgrade --dry-run` output. No OS release upgrade belongs in this process. [Ubuntu automatic updates](https://documentation.ubuntu.com/server/how-to/software/automatic-updates/)

## Order and calendar

Use **nebula-7550 → webclip → claw → firestar**, one server at a time. Leave webclip and claw available to verify nebula-7550. Bring webclip and its runners back before touching the GARM controller. Leave firestar available for receipts and coordination until every other server is accepted. Stop the sequence if a host fails acceptance. An urgent security fix can change the order with the owner’s approval and a recorded reason.

| When, UTC | Work |
| --- | --- |
| Wednesdays at 09:00 | Ops reviews security advisories, recent unattended results, installed and running kernels, and reboot or service-restart debt. Refresh the live baseline and record any proposed package transaction. |
| First Wednesday each month | Review the staged kernel list. Reserve four sequential windows in the order above and obtain approval for each. A server with no approved change skips its window. |
| 2 December 2026 | Review this baseline, confirm recovery routes and decide the first windows. This calendar does not authorize a reboot. |
| After each approved window | Close the record with package and kernel readback, service and runner evidence, and any carryover. |

## Per-server recovery and acceptance

Before changing packages, record and verify a recovery point and keep the last proven kernel and its boot entry. If a provider snapshot is unavailable, use a verified application backup and a tested previous-kernel console route for the declared change. Keep snapshots and application dumps in their approved storage. Record references and hashes in the maintenance record.

| Server | Recovery point before the change | Post-reboot acceptance |
| --- | --- | --- |
| nebula-7550 | Verify the local or out-of-band console and previous kernel. Save boot, networking, host policy and libvirt configuration, and verify backups of any drained guests or volumes in scope. Preserve the data mount. | Verify management SSH, expected kernel, data mount, `/dev/kvm`, libvirt and OpenNebula `ON` from webclip. Confirm CI and LXC guest autostart. Check the cap watchdog’s next run, 30 W cap, turbo off, quiet profile, readable RAPL energy, the `psys` exporter timer, KSM and PCI filter. [Deployment checklist](deployment-status.md#next-reboot-checklist-nebula-7550-needs-a-time-agreed-with-cifast) |
| webclip | Verify provider recovery point or previous-kernel console path, OpenNebula database and configuration backup, and CI storage recovery. Drain or migrate dependent guests and jobs as coordinated. | Verify SSH and the expected kernel, frontend, FireEdge, OneGate and monitors. Confirm the node and expected guest inventory return. Check Incus storage and provider health. Confirm GARM sets 26 (`webclip-org`) and 31 (`webclip-small`) return at their prior controls and verify the first Running runner and successful ordinary job on each. |
| claw | Verify provider recovery point or previous-kernel console path and a consistent GARM database and configuration backup. Record the controller activation, set table, provider versions and CI storage state. Require a quiet controller window under the current CIFAST ruling. | Verify SSH, kernel, local Incus and storage, GARM service and API. Compare the full set table and enablement with the preflight, including other boxes. Verify the first Running runner and successful ordinary job on each of 25 (`claw-org`) and 29 (`claw-small`). Confirm peers remain healthy and M3 sees the new controller epoch without a persistent blind pass. |
| firestar | Verify the provider recovery point or previous-kernel console path and a restorable coordination-state backup. Record live seats, outstanding runs and captures, and reconcile them with the owner before the reboot. Keep the running kernel for fallback even if a newer kernel is already staged. | Verify the owner’s console and SSH, expected kernel, coordination daemon and web service, seat and capture recovery, the GitHub gate, merge loop and one healthy M3 timer pass. Reconcile outstanding work against the preflight before accepting. |

For GARM acceptance, record the native set ID, flavor, runner name, state and job result. Use a reviewed ordinary job or an approved set-specific proof when ordinary routing cannot exercise a set in the window. An idle controller API alone does not prove runner boot. Stop for the approver if the window expires without the required readback.

## Operator steps

1. **Read and plan.** Open a run record. Capture effective APT policy and timers, package audit, running and expected kernels, reboot marker, free root and boot space, failed units and the server-specific baseline. Verify the rollback reference, the operator and the approved window. Refresh APT metadata only inside the authorized staging scope. Run the APT simulation as ops against the same package source and privilege as the real transaction. Review package names, versions, origins, removals, dependencies and service or guest impact. [APT simulation](https://manpages.debian.org/trixie/apt/apt-get.8.en.html)
2. **Apply one transaction.** Confirm that no other package writer holds the lock. Run the reviewed package and version list with `NEEDRESTART_MODE=l` for a staged APT transaction. Package maintainer scripts can still restart services, so include those effects in the approved window. Recheck package state and run `needrestart -b -r l` before deciding which service restarts belong in the window. `dpkg --audit` warnings require disposition, and failures in an acceptance-critical service require recovery. [needrestart options](https://dyn.manpages.debian.org/trixie/needrestart/needrestart.1.en.html) · [Ubuntu service-restart behavior](https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671)
3. **Reboot when due.** Confirm the target and fallback entries, preserve the recovery point, and record the UTC go and the person executing. Firestar waits for the owner to initiate the reboot. Wait for the approved reachability deadline, verify a changed boot ID and the exact intended kernel, and do the host checks above. For userspace-only changes, verify the approved service restarts, the original boot ID and no unexpected reboot.
4. **Recover or close.** On loss of management access, wrong kernel, failed service or failed runner, stop before the next server. Use the agreed console and boot the last proven kernel for a kernel regression. For package or data failures, use the verified recovery point under the approved recovery plan. Coordinate rollback of database writes with their owner before restoring a snapshot. Rerun the same acceptance checks and close the record. Carry failed or skipped checks and the next owner in the handoff.

## Per-run record

Copy this template to the approved operations record for each server. Keep raw outputs in the approved evidence store, with sanitized references in the record.

```text
Server / UTC slot / change reference
Ops actor / approver / explicit reboot executor / recovery deadline
Update class / APT origins / reviewed package and version list or digest
Preflight boot ID / running and expected kernels / reboot marker / needrestart
Preflight package audit / root and boot free / failed units / service and capacity checks
Recovery point and verification / previous kernel / console verified
Package transaction result / actual installed versions / service restarts
Postflight boot ID / running kernel / reboot marker / needrestart / failed units
Service, storage and guest results / GARM set, first runner and job results where applicable
PASS, DEFERRED or ROLLED BACK / reason / evidence references / next owner
```
