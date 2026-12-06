# Frontend bounds for CI guests on native OpenNebula LXC

A CI service account must be able to start runner containers with per-job context, and must not be able to escape the admin-set envelope (CPU cap, memory, swap, AppArmor rule, unprivileged mode, placement). On OpenNebula 7.4.1, ACLs alone can't give both.

## Why ACLs are not enough (measured on 7.4.1)

1. Instantiating a template with **any** non-empty extra template (NAME, custom attributes or CONTEXT) needs `TEMPLATE CREATE`. A runner provider must pass per-job context, so it needs that right.
2. `TEMPLATE CREATE` lets the account write its own templates.
3. Instantiate checks `NET USE` but **not** `IMAGE USE`. A self-written template naming the CI image booted without any image ACL, and without the admin RAW envelope.
4. `onegroup create` adds broad default ACLs: HOST MANAGE, NET/* USE, DATASTORE/* USE, and CREATE on VM, IMAGE and TEMPLATE. Delete them for a service group.

## The bound: restricted attributes

The frontend's `oned.conf` adds these to `VM_RESTRICTED_ATTR`, which non-admin users can't set in templates, extra templates or updates:

```
DISK/IMAGE_ID  DISK/IMAGE  DISK/IMAGE_UNAME  DISK/IMAGE_UID  DISK/SOURCE
RAW  LXC_UNPRIVILEGED  LXC_PROFILES
SCHED_REQUIREMENTS  SCHED_DS_REQUIREMENTS
CPU  VCPU  MEMORY  CPU_MAX  VCPU_MAX  MEMORY_MAX
```

These sit alongside the stock list, which already covers `RAW/DATA`, `TOPOLOGY/PIN_POLICY`, `PCI` and the NIC filters.

- `LXC_PROFILES` must be restricted, because the LXC driver ships a `privileged` profile.
- Changing the list needs one `oned` restart. Keep a backup of `oned.conf`.

Only admin-owned templates can then name a disk or set the envelope. The CI account instantiates the shared admin template and adds context only.

## Service account shape

- Its own group, with the default ACLs removed.
- Rules in zone `#0`:
  - `VM/* CREATE`;
  - `TEMPLATE/* CREATE`, needed for per-job context and safe under the restricted list;
  - `TEMPLATE/#<ci> USE`;
  - `NET/#<ci-net> USE`;
  - `DATASTORE/#<ci-system-ds> USE`.
  - `HOST/#<ci-host> MANAGE`, one rule per CI host. The scheduler only dispatches a VM to a host on which the VM's owner holds HOST MANAGE; without it the VM stays PENDING with "User is not authorized to use any host". The `onegroup create` default grants this on every host, so delete that default and grant it per CI host only. Host enable, disable and offline need ADMIN, not MANAGE.
- User `UMASK="177"`.
- A VM quota sized to the slots: VMS, RUNNING_VMS, CPU, MEMORY and SYSTEM_DISK_SIZE.
- The credential stays on the frontend until it is staged straight into the provider host.

## Verification (all must hold)

Run as the CI account:

- **Must work:** instantiating the CI template with a context-only extra template, **and that VM reaching RUNNING**. Check RUNNING, not only that the instantiate call returned.
- **Must be refused:**
  - a template or `onevm create` of its own that names a disk, by ID or by name;
  - an extra template that sets `RAW`, `LXC_UNPRIVILEGED=no`, `LXC_PROFILES`, `CPU`/`MEMORY`, `SCHED_REQUIREMENTS`, or a different or extra `DISK`;
  - an instance beyond the quota;
  - an edit of a clone of the CI template that changes `RAW` or `LXC_UNPRIVILEGED` or drops the disk.

A clone keeps the admin envelope intact and can't be edited away from it.

Notes:

- An extra `DISK` identical to the template's own is accepted, because OpenNebula allows a restricted attribute whose value matches the template's.
- On cgroup v2 the LXC driver ignores `LXC_SWAP` and maps `CPU` only to `cpu.weight`. The admin template carries `lxc.cgroup2.cpu.max` and `lxc.cgroup2.memory.swap.max` in `RAW`.
- The driver's RAW parser keeps only the last value of a repeated key, so join multiple AppArmor rules into one `lxc.apparmor.raw` line.
