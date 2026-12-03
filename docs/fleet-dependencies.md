# Dependency-first fleet design

Status: proposed integration contract, 2026-12-04. Existing owner requirements: USB + Ethernet + power, automatic Tailscale and SSH public-key access, then centrally managed OpenNebula and CIFast capacity. The controller already runs on webclip (7.4.1 per #9). Keep host bootstrap independent of Hostops.

## Use existing tools

| Dependency | Stage | Boundary / status |
| --- | --- | --- |
| Ubuntu Server, Subiquity, cloud-init, xorriso | USB | Retain the existing installer and CI image pipeline from [#8](https://github.com/chriscoveries/mynebula/pull/8); qualify changes on that path. |
| Tailscale + OpenSSH | USB and installed node | Required. Establish restricted, key-only access before any storage mutation; retain access through OS transition. |
| util-linux, pciutils, iproute2, rdma-core, ethtool, smartmontools, nvme-cli | Host inventory | Prefer existing Linux probes and structured output where available; do not write a new inventory agent. Check package availability on the qualified Ubuntu release. |
| OpenNebula CLI/API, KVM/QEMU/libvirt | webclip and host | Required. Use native registration and capacity APIs. No controller upgrade in #9. |
| CIFast + GARM/Incus + existing S3/sccache tier | CI workload | Direct integration through CIFast's host-generic onboarding contract, [cifast#957](https://github.com/chriscoveriesorg/cifast/issues/957). |
| pyinfra 3.11.2 | Controller-only trial | Pinned candidate for SSH facts, declarative package/service changes and dry runs. Compare against PR #7's Ansible maintenance proposal; choose one engine before production. |
| Beszel | Monitoring candidate | Existing small hub/agent for hardware and service health; test resource cost and API reuse before making required. |
| Hostops | Optional privileged maintenance adapter | No repository-wide dependency, no imported code tree and no boot prerequisite. Use only an approved, bounded, versioned command with documented inputs/outputs, after its owning repository resolves drift. |
| SystemRescue / sysrescue-customize | Recovery candidate | Evaluate only if the existing Ubuntu live boot cannot deliver early SSH/Tailscale and a non-destructive recovery mode; avoid two installer stacks by default. |

Primary sources: [Subiquity](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html), [Tailscale auth keys](https://tailscale.com/docs/features/access-control/auth-keys), [device API scopes](https://tailscale.com/docs/reference/trust-credentials), [OpenNebula host management](https://docs.opennebula.io/7.4/product/cluster_configuration/hosts_and_clusters/hosts/), [pyinfra](https://docs.pyinfra.com/en/3.x/facts.html), [pyinfra 3.11.2 release](https://pypi.org/project/pyinfra/3.11.2/), [Beszel](https://www.beszel.dev/guide/what-is-beszel), [SystemRescue autorun](https://www.system-rescue.org/manual/Run_your_own_scripts_with_autorun/).

## P0: boot access

Use a single qualified reusable USB recipe with private per-install configuration. Boot into RAM with DHCP, unique host identity, Tailscale and OpenSSH before an installer may touch internal storage. The administrator public key is an explicit input; never put a private SSH key, password, Tailscale auth key or reusable enrollment secret in Git or a public ISO. Supply a short-lived tagged bootstrap credential privately (one-use by default), or qualify a constrained enrollment broker separately. Avoid cloning Tailscale node state or SSH host private keys. Scope bootstrap access to trusted administrators/controller, verify host identity and host key, fail closed on ambiguous hardware or target disk, and retain an SSH-accessible recovery state. Only a pre-approved exact disk identity may be erased; absence of approval leaves the host in discovery. Reboot into the installed OS without reinstall loops and verify reachability again. No local keyboard, monitor or login required once BIOS boot order and private credentials are prepared.

## P1: direct fleet integration

Webclip reconciles eligible discovered Tailscale nodes against the private approved inventory. Use Tailscale device API with read-only scope for discovery; polling is sufficient initially. A webhook is an optional accelerator, never a grant of install authority. Match stable identity rather than hostname alone. Persist the verified OpenNebula host ID and role assignment in the shared inventory; avoid a second scheduler. Use native OpenNebula host registration only after verified node readiness. Provision CI capacity as an explicitly sized guest (distinct guest name, provider endpoint, CPU/RAM/disk limits), and hand off to CIFast #957's host-generic plan/up path. CIFast owns GARM admission, runner images, proof jobs, cache and drain. It must not schedule directly against capacity already assigned by OpenNebula. Do not write CIFast config or invoke a hypothetical add-box command without the owning contract. Prefer one explicit desired-state row with a machine-readable receipt; rerunning must cause no change.

## P2: maintenance, without Hostops drift

Inventory-driven maintenance is a MyNebula concern for managed physical hosts; use a single qualified SSH executor. OpenNebula and CIFast own their respective drain/resume gates, with per-host approval and recorded rollback. No unattended production reboot or guest eviction. Keep optional Hostops operations outside the bootstrap and convergence graph. Shared monitoring is read-only; never treat metrics as an authoritative allocation ledger. Keep custom glue small and testable; no separate dashboard, scheduler, package manager or persistent management agent unless an upstream gap is demonstrated.

## Initial qualification

Install the controller-only trial in an isolated environment:

```sh
python3 -m venv .venv-fleet
.venv-fleet/bin/python -m pip install -r requirements-fleet.txt
.venv-fleet/bin/python -m pip check
.venv-fleet/bin/pyinfra @local fact server.Hostname server.Arch server.Kernel
```

The companion CI workflow executes only read-only facts on a hosted disposable runner. The direct pin is a trial, not a production lock: resolve and hash-pin transitive dependencies, review licences/provenance and measure installed size, memory, runtime, idempotence and SSH host-key enforcement before adoption. Compare with existing PR #7 without running both engines in production. No live machine changes are authorized.

Release gates: BIOS and UEFI boot; verified key-only SSH while live media is running; approved tagged Tailscale join; unchanged internal disks during discovery; authorized install with no manual intervention; persistent OS reachability; OpenNebula host ON; CIFast CI guest handoff and one green cache-enabled job; second run no duplicate registration; drain/reboot/recovery proof. Retain receipts and image digests.

## Reconciliation with current work

PR #8 reports a 26.04 LTS universal image and VM proof. Issue #9 is the current 7551 USB qualification task, including no stick write before owner approval, no frontend upgrade, and CI-only image builds. Earlier README/installer text describes 26.10 per-node media; reconcile against the actual release tree and CI receipts before editing those paths. 26.10 remains experimental until its OpenNebula compatibility gate passes. This proposal supplements #9 and CIFast #957 rather than starting a competing installer. Owner decisions: pyinfra vs PR #7's Ansible, monitoring adoption, restricted USB credential lifecycle, and maintenance approval policy.
