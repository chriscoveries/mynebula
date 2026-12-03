# Server maintenance and updates

The initial scope is larry, nebula-7550, webclip, claw and firestar. It covers the native CI worker, the hypervisor, the virtualization frontend, the CI controller and the coordination server. The named servers explain the initial order. Each run resolves the actual targets from the OpenNebula host pool and private service inventory.

## Inventory and rolling order

Read the whole OpenNebula host pool with `onehost list -j` as the hypervisor inventory. Cluster membership describes placement and migration eligibility. At the start of a window, record the selected IDs, cluster, roles and eligible migration peers in the private run record. Outside OpenNebula, use the existing private service inventory for the frontend, controller, native runner and coordination roles. Derive runner sets and configured capacity from the approved CI inventory and verify them against the controller. [OpenNebula host inventory](https://docs.opennebula.io/7.4/product/cluster_configuration/hosts_and_clusters/hosts/)

The USB installer enrolls each new node in its own cluster. Once the node appears in the host pool, the next discovery includes it without a runbook or playbook edit. The enrollment profile supplies its role and management route. The maintained USB image ships security-origin unattended-upgrades, excludes kernel and hypervisor packages, and disables automatic reboots. Enrollment includes this policy, so adding a node needs no separate policy setup. Each window verifies host identity, transport, recovery route and approvals as part of normal discovery. An unreachable enrolled node stays visible in the record as deferred.

Start with **larry → nebula-7550 and other eligible hypervisors → webclip → claw → firestar**. Run one host at a time and finish its recovery or acceptance before moving on. Keep the virtualization frontend and CI controller available during hypervisor maintenance. Restore the frontend and runner host before touching the controller. Keep firestar available for coordination, captures and receipts until the end. The owner can approve a different order for an urgent security issue.

## Three update classes

| Class | Apply | Verify |
| --- | --- | --- |
| Security updates | Apply only approved security packages. On firestar and claw, an ops actor stages and applies them and keeps unattended package upgrades off. On other nodes, use unattended userspace security updates only where approved origins, package exclusions and service restart policy are verified. | Record the advisories and installed versions privately. Check the transaction, service health and whether a restart or reboot must be scheduled. |
| Full upgrade | Review a simulation of the full package upgrade within the current distribution release. Inspect proposed adds, removals and service or dependency changes and apply only the reviewed transaction. A distribution release upgrade has its own plan and approval. | Repeat the package audit and compare actual package and service results with the plan. Use the server acceptance checks below. |
| Kernel upgrade | Stage approved images, modules, headers and metapackages. Review bootloader, initramfs, microcode, hypervisor and driver dependencies and retain the known-good boot entry. Use the approved reboot window. | Confirm the new boot ID, exact selected kernel, module and service health, plus the role-specific workload checks below. |

Read effective APT settings, periodic timer state, the last completed unattended run, installed kernel packages, `uname -r` and the reboot-required marker. Run `needrestart -b -r l` with enough privilege for the service scan. Record a missing tool or unavailable result and corroborate kernel and service state from the host. `KSTA` values `0`, `1`, `2` and `3` mean unknown, no pending kernel upgrade, ABI-compatible upgrade pending and version upgrade pending, respectively. [needrestart options](https://dyn.manpages.debian.org/trixie/needrestart/needrestart.1.en.html) · [Batch output](https://sources.debian.org/src/needrestart/3.11-1/README.batch.md/)

Refresh package metadata inside the staging window. Simulate under the same configuration and privilege as the real transaction. Check package origins, available root and boot space, failed units, package audit and concurrent package writers. Use `NEEDRESTART_MODE=l` for the staged APT transaction and review required service restarts. Package maintainer scripts can still restart services, so account for those effects in the approval. Keep automatic reboot disabled. [APT simulation](https://manpages.debian.org/trixie/apt/apt-get.8.en.html) · [Ubuntu service-restart behavior](https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671)

## OpenNebula maintenance sequence

1. Read the host state, current guests, migration constraints and eligible peer capacity. Verify cluster, datastore, network and device compatibility. Record the original scheduling state. Park affected CI sets through the approved CIFAST operation, retain their controls, and confirm job and runner drain.
2. For an empty host, use `onehost disable <host-id>` to stop scheduler placement. On a cluster with eligible peers, use `onehost flush <host-id>` only after checking the configured action is the approved migration or rescheduling action. `flush` also disables scheduling. Verify each actual migration and that the original host has no remaining workloads. `disable` alone leaves running guests in place. [Host maintenance operations](https://docs.opennebula.io/7.4/product/cluster_configuration/hosts_and_clusters/hosts/#host-operations)
3. A single-node outage is the default for USB-enrolled nodes. If no eligible migration peer exists, use `disable` and an approved outage. Gracefully power off the affected guests after their backups have been verified. Record which guests were running and wait for their actual stopped state. Avoid accepting a flush configured for delete and recreate. [VM power operations](https://docs.opennebula.io/7.4/product/virtual_machines_operation/virtual_machines/vm_instances/)
4. Apply the selected update, reboot when approved and verify host health from the management path. Run the enrolled image’s `scripts/verify-node.sh` for its KVM, libvirt and management checks. Confirm its kernel-family check matches the approved target and verify the exact booted kernel and remaining workload checks separately. Keep placement disabled on a failed check. After health checks, use `onehost enable <host-id>` for a host originally enabled and confirm current monitoring. Restore the intended guest states. Stage and validate the CI guest’s own OS updates as a separate transaction within its parent’s window, with its CI sets still parked. Verify host and guest boots separately.
5. Restore the recorded CI controls after validating the host and guest. Verify a first Running runner and successful ordinary or set-specific proof job on each restored set.

## Recovery and workload checks

Confirm the recorded recovery point and console path before applying a package transaction. A missed reachability deadline, wrong kernel, failed required service or failed runner stops progression. Boot the proven previous kernel for a kernel regression. Restore a verified backup or snapshot for package or data failures under the approved recovery plan, with any database writes reconciled before restore. Verify the same workload checks after rollback.

| Server or role | Approval and recovery to establish | Post-reboot checks |
| --- | --- | --- |
| larry / native runner | Approver pending with the owner. Ops waits for the native runner to become idle and verifies console recovery, fallback kernel and runner configuration backup. Record the actual recovery point privately. | Management access, expected kernel, native ARM64 runner online and one successful job on its existing route. Confirm network services used by ops. |
| nebula-7550 / hypervisor | Approver pending with the owner. Verify the recorded console route and fallback kernel. Establish current host configuration and guest or datastore recovery points. Record the original guest and CI set state. | Management SSH, expected kernel, storage mounts, KVM/libvirt and OpenNebula monitor health. Verify expected guest autostart, watchdog, power and turbo policy, exporter, KSM and PCI filter against the deployment checklist. Restore CI capacity and verify the first runner and a job per set. [Deployment checklist](deployment-status.md#next-reboot-checklist-nebula-7550-needs-a-time-agreed-with-cifast) |
| webclip / frontend and runners | Approver pending with the owner. Establish a verified OpenNebula database and configuration backup, boot fallback and CI storage recovery. Arrange the dependent guest and CI drain and record scheduled operations. | Frontend, FireEdge, OneGate and monitors return. Confirm host and guest inventory, node health, Incus and storage. Verify the expected GARM sets at recorded capacity, then the first Running runner and a successful job on each. |
| claw / GARM controller and runners | Approver pending with the owner. Verify a consistent GARM database and configuration backup and boot fallback. Record the controller epoch, set table and provider state. Confirm a quiet controller window with no open serving-set transition journal. | Incus and storage return. GARM service and API respond, full set table and capacity match the preflight, the local sets each produce a Running runner and successful job, and peers and M3 recover. |
| firestar / coordination | Only the owner initiates the reboot, after confirming live seats and capture writers are clear. Ops may stage packages and verify the console and fallback kernel. Establish a restorable coordination-state backup and record active work and captures privately. | Console and SSH, expected kernel, coordination daemon and web service, seats and capture recovery, the GitHub gate, merge loop and a healthy M3 pass. Reconcile outstanding work before acceptance. |

## Tool assessment and recommendation

| Tool | Fit for this process |
| --- | --- |
| OpenNebula host maintenance | Native `disable`, `flush` and `enable` provide scheduling and evacuation controls and report actual host and guest state. OS package transactions still run on the target host. [Host Management](https://docs.opennebula.io/7.4/product/cluster_configuration/hosts_and_clusters/hosts/) |
| OpenNebula hooks and OneFlow | Host state and API hooks can report enrollment and maintenance transitions. A hook event does not establish an approved window or a completed drain. OneFlow coordinates multi-VM services and their roles. It does not patch hypervisor packages. [Hooks](https://docs.opennebula.io/7.4/product/integration_references/system_interfaces/hook_driver/) · [OneFlow services](https://docs.opennebula.io/7.4/product/virtual_machines_operation/multi-vm_workflows/appflow_use_cli/) |
| Ansible and OpenNebula collections | OpenNebula’s `one-deploy` is a cloud deployment collection. The `community.general.opennebula` inventory and `one_vm` module describe VM inventory and lifecycle. Discover physical host membership from the OpenNebula host pool, then use serial host tasks for APT, reboot and verification. Keep the firestar reboot outside automated Ansible tasks. [one-deploy](https://github.com/OpenNebula/one-deploy) · [VM inventory](https://docs.ansible.com/projects/ansible/latest/collections/community/general/opennebula_inventory.html) · [VM module](https://docs.ansible.com/projects/ansible/latest/collections/community/general/one_vm_module.html) |
| Landscape, unattended-upgrades and Livepatch | Landscape schedules security-only or general upgrades for enrolled Ubuntu systems. Local unattended-upgrades can apply approved security packages by origin. Livepatch reduces immediate reboot pressure for eligible running Ubuntu kernels. The standard free personal Ubuntu Pro allowance for Landscape and Livepatch is up to five physical machines under Canonical’s terms. Check coverage for each host and its guests and the subscription terms as the fleet grows. Claw runs Debian and keeps its staged APT path. Retain scheduled full and kernel upgrades and the approval gates. [Landscape patching](https://documentation.ubuntu.com/landscape/how-to-guides/security/apply-security-updates/) · [Ubuntu Pro allowance](https://discourse.ubuntu.com/t/ubuntu-pro-faq/34042) · [Unattended upgrades](https://ubuntu.com/server/docs/how-to/software/automatic-updates/) · [Livepatch support](https://documentation.ubuntu.com/pro-client/en/latest/howtoguides/enable_livepatch/) |

**Recommendation.** Use the OpenNebula host commands for placement changes and one serial Ansible maintenance playbook driven by the discovered host and service inventory. Keep the playbook in mynebula, with its path to be decided when it is added. Rehearse the sequence on one approved node before adopting it. Keep approvals, single-node outage handling, and workload readback explicit. The same inventory and acceptance contract then covers every newly enrolled node. [Ansible rolling execution](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_strategies.html#setting-the-batch-size-with-serial)

## Calendar and private run record

| Cadence | Work |
| --- | --- |
| Wednesdays at 09:00 UTC | The CI seat’s ops lane reviews security advisories, unattended results, service restart debt and kernel debt for each discovered node and records proposed updates. |
| First Wednesday of each month | Review proposed full and kernel transactions, then reserve serial windows in the dependency order. Obtain approval per window. |
| First windows | Set `<first-security-catchup-utc>` and `<first-owner-kernel-utc>` in the private record. Complete recovery and approval checks before executing. |
| After each window | Record acceptance, rollback or deferral and the next owner. |

Use the access-restricted `server-updates/` run-record directory identified in private ops inventory as `<private-run-record-dir>`. Store detailed fleet and package readings there. Populate one copy per target and redact any summary shared outside that directory.

```text
Target <host-id> / cluster <cluster-id> / role <role> / window <utc-range>
Update class <security|full|kernel> / change <reference> / approver <role and UTC go>
Operator <ops-role> / reboot executor <role> / reachability deadline <utc>
Effective update policy <origins and timers> / last unattended run <utc or unknown>
Preflight kernel <running> / <installed-selected> / reboot marker <state>
needrestart <kernel status and service count> / package audit <result>
Reviewed transaction <package-version digest> / unrelated effects <review result>
Recovery <snapshot-or-backup-ref and check> / fallback <kernel-entry> / console <result>
Scheduling <original-state, migration plan or single-node outage> / guests <prior states>
CI sets <set IDs, original controls, observed drain> / journal <preflight result>
Postflight <boot ID, kernel, package audit, services, host and guest results>
CI acceptance <set ID, restored controls, first runner, job and result> per set
Outcome <passed|deferred|rolled-back> / reason <summary> / next owner <role>
```
