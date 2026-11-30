# Server updates and reboot windows

This runbook covers five servers, each with an independently bootable OS and a serving role. Firestar runs coordination services, claw runs the GARM controller and local CI, webclip runs CI and the OpenNebula frontend, nebula-7550 runs the hypervisor, and larry runs a native ARM64 CI runner. Ops stages and verifies `ci-2604` OS patches as a separate guest transaction inside nebula-7550’s approved window while its sets are parked. Verify the hypervisor boot and the guest boot separately. Check LXC guest autostart as part of the hypervisor’s acceptance.

## Reading update state

For each window, record effective APT settings with `apt-config dump`, `apt-daily` and `apt-daily-upgrade` timer state, the last completed unattended run, installed kernel package metadata, `uname -r`, and the `/run/reboot-required` marker. Collect `needrestart -b -r l` with enough privilege for the service scan. If `needrestart` is absent, compare the running and installed kernel packages and review service restart evidence separately. Record any unobserved check and refresh it before the relevant change. Store the readings in the private record.

`KSTA=0` means the result is unknown, `1` means no pending kernel upgrade, `2` flags an ABI-compatible upgrade and `3` flags a version upgrade. Keep both the kernel status and reboot marker in the record. [needrestart batch output](https://github.com/liske/needrestart/blob/master/README.batch.md)

## Update policy

| Server | Routine security updates | Kernel and reboot approval |
| --- | --- | --- |
| firestar | An ops actor reviews and applies explicit security package versions in a staged window. Keep package auto-upgrades off. | Ops may stage the approved kernel. Only the owner may initiate a reboot, after checking that live seats and capture writers are clear. No unattended reboot or delegated reboot. |
| claw | An ops actor reviews and applies explicit security package versions. Keep package auto-upgrades off. Treat service restarts as controller maintenance. | Approver: OPEN DECISION (owner or CI seat), see PR body. The CI seat coordinates the controller-wide window. Ops executes the staged change and reboot. |
| webclip | Ops stages security packages. A switch to unattended security updates requires an approved APT policy and an observed first run. | Approver: OPEN DECISION (owner or CI seat), see PR body. CI and OpenNebula ops confirm runner and guest drain, then execute. |
| nebula-7550 | Use unattended updates for approved userspace security packages. Ops verifies the allowed security origins, package exclusions, service restart behavior and a dry run before relying on the split. Ops stages updates to the CI guest during the same window. | Approver: OPEN DECISION (owner or CI seat), see PR body. CI and VM operators confirm drain and console recovery. Ops executes the staged change and reboot. |
| larry | Use unattended updates for approved userspace security packages after verifying origins, exclusions and the dry run. Stage runner-affecting changes with the native CI operator. | Approver: OPEN DECISION (owner or CI seat), see PR body. Ops confirms the native runner is idle and a management path is available, then executes the staged change and reboot. |

Keep kernel images, modules, headers and meta-packages, bootloader, initramfs, microcode and DKMS or GPU driver changes in the staged plan. Review related dependency changes as part of the same transaction. For any host using unattended updates, require automatic reboot to be off and verify that critical services cannot restart outside their approved window. An approved periodic policy must show these bounds in effective APT settings and `unattended-upgrade --dry-run` output. No OS release upgrade belongs in this process. [Ubuntu automatic updates](https://documentation.ubuntu.com/server/how-to/software/automatic-updates/)

## Order and calendar

Use **larry → nebula-7550 → webclip → claw → firestar**, one server at a time. Verify the independently routed ARM64 runner before touching shared CI infrastructure. Leave webclip and claw available to verify nebula-7550. Bring webclip and its runners back before touching the GARM controller. Leave firestar available for receipts and coordination until every other server is accepted. Stop the sequence if a host fails acceptance. An urgent security fix can change the order with the owner’s approval and a recorded reason.

| When, UTC | Work |
| --- | --- |
| Wednesdays at 09:00 | Ops reviews security advisories, recent unattended results, installed and running kernels, and reboot or service-restart debt. Refresh the live baseline and record any proposed package transaction. |
| First Wednesday each month | Review the staged kernel list. Reserve five sequential windows in the order above and obtain approval for each. A server with no approved change skips its window. |
| 2 December 2026, 11:00–12:00 proposed | Review and stage webclip’s security updates. Its unattended upgrades have not run since early January. Use the private record for package details and confirm recovery and approval before applying. |
| 2 December 2026, 14:00–15:00 proposed | Address firestar’s pending kernel reboot after the preceding windows are accepted or skipped. The owner chooses the time and initiates the reboot after checking seats and captures. |
| After each approved window | Close the record with package and kernel readback, service and runner evidence, and any carryover. |

## Per-server recovery and acceptance

Before changing packages, establish the recovery points below and retain the last proven kernel and its boot entry. Verify the selected backup or snapshot and the console fallback for the declared change. Keep snapshots and application dumps in private storage. Record references and hashes in the maintenance record.

| Server | Recovery point before the change | Post-reboot acceptance |
| --- | --- | --- |
| larry | A previous kernel is installed. Provider snapshot and tested console fallback are unknown. Establish the recovery point, confirm management access and capture the native runner’s service configuration before the update. | Verify management access, expected kernel, native ARM64 runner online and one successful ordinary job on its established route. Confirm the network service and any recovery access used by ops. |
| nebula-7550 | The deployment was reboot-tested. Current console fallback and guest recovery points are unknown. Establish them for the window and save boot, networking, host policy and libvirt configuration. Record the controls for sets 32 and 33, use the approved CIFAST operation to park both, and verify runner and job drain before updating the host or guest. | Verify management SSH, expected kernel, data mount, `/dev/kvm`, libvirt and OpenNebula `ON` from webclip. Confirm CI and LXC guest autostart. Check the cap watchdog’s next run, 30 W cap, turbo off, quiet profile, readable RAPL energy, the `psys` exporter timer, KSM and PCI filter. Verify `ci-2604` package and kernel readback. Unpark sets 32 and 33 at their recorded controls, then verify a first Running runner and a successful job on each. [Deployment checklist](deployment-status.md#next-reboot-checklist-nebula-7550-needs-a-time-agreed-with-cifast) |
| webclip | A previous kernel is installed. Provider snapshot and verified OpenNebula recovery point are unknown. Establish the console fallback, database and configuration backup, and CI storage recovery. Drain or migrate dependent guests and jobs as coordinated. | Verify SSH and the expected kernel, frontend, FireEdge, OneGate and monitors. Confirm the node and expected guest inventory return. Check Incus storage and provider health. Confirm GARM sets 26 (`webclip-org`) and 31 (`webclip-small`) return at their prior controls and verify the first Running runner and successful ordinary job on each. |
| claw | A digest-checked GARM database export is retained. Boot fallback and verified database restore for this OS window are unknown. Establish them and save GARM configuration. Record the controller activation, set table, provider versions and CI storage state. Require a quiet controller window under the current CIFAST ruling and confirm there is no open set 29 transition journal. | Verify SSH, kernel, local Incus and storage, GARM service and API. Compare the full set table and enablement with the preflight, including other boxes. Verify the first Running runner and successful ordinary job on each of 25 (`claw-org`) and 29 (`claw-small`). Confirm peers remain healthy and M3 sees the new controller epoch without a persistent blind pass. |
| firestar | A bootable-kernel fallback must be verified from the owner’s console. Provider snapshot and restorable coordination-state backup for this window are unknown. Establish them, record live seats, outstanding runs and captures, and reconcile them with the owner before the reboot. | Verify the owner’s console and SSH, expected kernel, coordination daemon and web service, seat and capture recovery, the GitHub gate, merge loop and one healthy M3 timer pass. Reconcile outstanding work against the preflight before accepting. |

For GARM acceptance, record the native set ID, flavor, runner name, state and job result. Use a reviewed ordinary job or an approved set-specific proof when ordinary routing cannot exercise a set in the window. An idle controller API alone does not prove runner boot. Stop for the approver if the window expires without the required readback.

## Operator steps

1. **Read and plan.** Open a run record. Capture effective APT policy and timers, package audit, running and expected kernels, reboot marker, free root and boot space, failed units and the server-specific baseline. Verify the rollback reference, the operator and the approved window. Refresh APT metadata only inside the authorized staging scope. Run the APT simulation as ops against the same package source and privilege as the real transaction. Review package names, versions, origins, removals, dependencies and service or guest impact. [APT simulation](https://manpages.debian.org/trixie/apt/apt-get.8.en.html)
2. **Apply one transaction.** Confirm that no other package writer holds the lock. Run the reviewed package and version list with `NEEDRESTART_MODE=l` for a staged APT transaction. Package maintainer scripts can still restart services, so include those effects in the approved window. Recheck package state and run `needrestart -b -r l` before deciding which service restarts belong in the window. `dpkg --audit` warnings require disposition, and failures in an acceptance-critical service require recovery. [needrestart options](https://dyn.manpages.debian.org/trixie/needrestart/needrestart.1.en.html) · [Ubuntu service-restart behavior](https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671)
3. **Reboot when due.** Confirm the target and fallback entries, preserve the recovery point, and record the UTC go and the person executing. Firestar waits for the owner to initiate the reboot. Wait for the approved reachability deadline, verify a changed boot ID and the exact intended kernel, and do the host checks above. For userspace-only changes, verify the approved service restarts, the original boot ID and no unexpected reboot.
4. **Recover or close.** On loss of management access, wrong kernel, failed service or failed runner, stop before the next server. Use the agreed console and boot the last proven kernel for a kernel regression. For package or data failures, use the verified recovery point under the approved recovery plan. Coordinate rollback of database writes with their owner before restoring a snapshot. Rerun the same acceptance checks and close the record. Carry failed or skipped checks and the next owner in the handoff.

## Per-run record

Use `/srv/CIFAST/evidence/server-updates/` as the private run-record directory until fsca selects the permanent location. Restrict the directory to the ops account. Copy this template for each server and keep raw readings with the private record. Publish only the maintenance procedure and approved summaries.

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
