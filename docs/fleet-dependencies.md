# Fleet dependency decision: native interfaces first

Decision 2026-12-04. Retain the existing native Tailscale, OpenSSH and OpenNebula CLI integration. Do not install a second SSH/configuration engine for enrolment.

| Approach | Evidence | Decision |
| --- | --- | --- |
| Existing native CLI | Tailscale status --json; OpenNebula onehost list --json; OpenSSH BatchMode and host-key verification; existing frontend-autoregister.py on feat/ventoy-26.04-node | Selected: zero additional packages or credentials |
| pyinfra 3.11.2 (MIT) | Controller trial CI run [47180555210](https://github.com/chriscoveries/mynebula/actions/runs/47180555210) passed at 1e4f9124ffa42ff0fc4fcbf0776d7ac3281c2e85. Published 2026-11-20, 358.6 kB wheel excluding dependencies; separate SSH connector. | Remove trial requirements and workflow: no existing production code retired, no demonstrated net saving |
| Ansible core (GPL-3.0-or-later) | Native OpenSSH by default; Python modules on targets; maintenance proposal #7 | Defer adoption for maintenance until concrete playbook replaces existing host operations |

Sources: [Tailscale CLI](https://tailscale.com/docs/reference/tailscale-cli) (JSON format subject to change), [OpenNebula 7.4 host management](https://docs.opennebula.io/7.4/product/cluster_configuration/hosts_and_clusters/hosts/), [OpenSSH configuration](https://man.openbsd.org/man5/ssh_config.5), [pyinfra source](https://github.com/pyinfra-dev/pyinfra), [3.11.2 release](https://pypi.org/project/pyinfra/3.11.2/), [Ansible connection methods](https://docs.ansible.com/projects/ansible/latest/inventory_guide/connection_details.html), [Ansible source and license](https://github.com/ansible/ansible).

## Ownership and next implementation

Reuse the existing Ubuntu 26.04 universal installer and frontend registration path (#8, #12); do not fork it. Current main and the qualified installer branch differ, so enrollment changes must target the actual installer branch. Ubuntu 26.10 remains experimental. Keep Hostops optional. No new monitoring agent or custom scheduler.

The live USB must offer DHCP, tagged Tailscale and key-only SSH before explicitly approved disk writes; existing installed-node proof does not demonstrate this. Keep credentials off Git, refuse ambiguous disk identity, and verify SSH again after reboot. Tagged discovery alone cannot authorize disk writes. Bootstrap identity/host-key trust and real credentials require the owner-approved security boundary.

After verified OpenNebula host readiness, provision an explicitly sized CI guest with a name distinct from its physical host. OpenNebula owns capacity; CIFast owns runner admission, GARM/Incus, shared S3 and drain. Use [CIFast #957](https://github.com/chriscoveriesorg/cifast/issues/957) rather than a second onboarding engine. Require one real job and idempotent second invocation before calling that integration complete.

Reopen the framework question only with a measured replacement that removes existing code, includes full dependency footprint, and preserves refusal and rollback behavior. No production changes authorized by this decision.
