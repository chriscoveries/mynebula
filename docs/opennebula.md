# Deferred OpenNebula control plane and node integration

## Status

Frontend on `webclip` is deferred. Hypervisor host preparation can proceed independently with native Ubuntu 26.10 KVM/libvirt.

**OpenNebula 7.4 documents Ubuntu 24.04 and 26.04 LTS hosts, not Ubuntu 26.10.** The usual `opennebula-node-kvm` package may be incompatible with 26.10 library versions or OpenNebula packaging. Never point a live 26.10 machine at the 26.04 repository without a disposable compatibility test and approval.

## Experimental compatibility gate

1. Install Ubuntu 26.10 in a clean throwaway VM (nested virtualization if possible), and record `uname -r`, libvirt, QEMU, Python/Ruby package versions.
2. Enumerate the OpenNebula 7.4 package and dependencies for a **supported** Ubuntu 26.04 VM. Use `apt-get -s install opennebula-node-kvm`; record package conflicts.
3. If attempting 26.10 integration, perform it in a separate disposable VM. Record any custom build, package overrides and service/configuration differences.
4. Verify the installed `oneadmin` user, libvirt permissions, `virsh -c qemu:///system list`, remotes distribution and SSH.
5. Promote to one noncritical hardware node only after agent report and approval. Keep a rollback image, console and kernel pinning plan.

## When the frontend is ready

- Use the frontend `oneadmin` SSH public key for key-based access to each node's `oneadmin`, with verified known-host keys. Distribute no frontend private key.
- Ensure all required SSH directions work, including node-to-node delegated connections where applicable.
- Apply OpenNebula supported node configuration and verify OpenNebula agent/monitoring.
- On frontend as `oneadmin`: `onehost create hypervisor-1 -i kvm -v kvm`; inspect `onehost list`, host logs and scheduler status.
- Configure guest virtual networks, datastores and PCI device discovery on the frontend.
- Prove VM create/boot/shutdown and passthrough separately.

Reference: https://docs.opennebula.io/7.4/software/installation_process/cluster_installation/kvm_node_installation/

## Critical Ubuntu 26.10 libvirt difference

Ubuntu 26.10 libvirt 12.6 replaces legacy socket group access with polkit authorization. The published OpenNebula 7.4 Debian/Ubuntu procedure still describes granting oneadmin membership in libvirt to access the socket. Before any OpenNebula host install, prove that OpenNebula's unattended SSH-launched oneadmin operations can connect to qemu:///system, then document a narrowly scoped polkit or socket policy. See docs/compatibility.md. Do not add an unsafe blanket rule permitting all local users.

## Runner VM handoff to CIFast (#957)

After a separately approved VM provision, collect a narrow read-only receipt on
an authorized frontend account, using the reviewed IDs, names and minimum
configured resource envelope (example fixture values only):

```sh
python3 scripts/runner-vm-handoff.py --query --vm-id 8 --guest ci-guest \
  --host-id 5 --host fixture-host --min-vcpus 4 --min-memory-mib 8192
```

The native `onevm show ID --json` query must exit successfully before JSON is
published. The VM must be ACTIVE/RUNNING with the reviewed latest open KVM
history record and explicit VCPU/MEMORY at or above the floor. CPU scheduler
shares are not vCPUs. Every supplied history record must belong to the reviewed
VM; an earlier open record makes placement ambiguous and is refused. This is
a conservative receipt policy, not an assertion that the API always returns
complete history. OpenNebula 7.4.1 History.cc serializes OID, SEQ and ETIME
(initially zero); the upstream database guide identifies the largest SEQ as
latest: https://docs.opennebula.io/7.4/product/operation_references/opennebula_services_configuration/database/ .
The native CLI and standard-library checks retain the same receipt schema.
A timed-out CLI produces no receipt, even if it emitted valid JSON before
exiting (https://docs.python.org/3/library/subprocess.html). Stdin supports offline fixtures and emits a null query
completion timestamp. No raw templates, context, network addresses or secrets
are emitted. Retain the receipt privately and recheck after migrations or
resize; this is not a signed or atomic admission proof. CIFast still verifies
SSH/provider identity, guest reachability, actual Incus project CPU/RAM/disk
limits, cache and drain. No fleet row, VM provisioning, or controller mutation
is performed by this tool.

Decision: reuse the installed OpenNebula 7.4.1 CE CLI (Apache-2.0, Ubuntu
24.04/26.04 supported) and Python standard library. PyONE 7.3.80 is a 183.7 kB
wheel before dependencies; the exact 7.4.1 SDK source additionally requires
lxml, dict2xml, xmltodict, six, tblib, requests and grpcio. A second transport
adds no value here. No extra installed package. Exact release source:
https://github.com/OpenNebula/one/blob/release-7.4.1/src/cli/onevm ;
https://github.com/OpenNebula/one/blob/release-7.4.1/src/vm/History.cc ;
https://github.com/OpenNebula/one/blob/release-7.4.1/include/VirtualMachine.h ;
https://github.com/OpenNebula/one/blob/release-7.4.1/src/oca/python/setup.py ;
https://docs.opennebula.io/7.4/product/virtual_machines_operation/virtual_machines/vm_instances/ ;
https://docs.opennebula.io/7.4/software/release_information/release_notes/platform_notes/ ;
https://pypi.org/project/pyone/7.3.80/ . Redacted deployed VM JSON and coordinated
review remain required before this becomes part of the real handoff.
