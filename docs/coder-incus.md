# Coder / Incus workspace trial

Status: approved to integrate for a disposable proof; production adoption
and installation are pending the qualification gates below. Related:
[Eagle hosting](https://github.com/chriscoveriesorg/eagle/blob/main/docs/dependencies/hosting.md),
[MyNebula #27](https://github.com/chriscoveries/mynebula/pull/27),
[Hostops](https://github.com/chriscoveriesorg/hostops).

Use a shared Coder control plane and its native Incus Terraform provider;
the workspace agent runs inside each LXC. MyNebula provides the substrate,
Hostops keeps privileged host operations, Campaign Manager owns matter
lifecycle, and CCCC owns agent coordination. Do not introduce another
scheduler, wrapper daemon or copy of the provider.

## Reproducible input

The staging helper fetches the official [Incus example at a pinned
commit](https://github.com/coder/coder/tree/88d9ce57e1c2e5255bcd4767faeb7bed27852437/examples/templates/incus)
and checks both Git blob IDs before writing a new directory. It neither
installs Coder nor contacts a Coder server. Requires Bash, curl and Git.

```sh
bash scripts/stage-coder-incus.sh /tmp/mynebula-coder-lab
cd /tmp/mynebula-coder-lab
terraform init -backend=false
terraform validate
```

The upstream example is for developer workspaces: its cloud-init installs
packages, enables sudo and nested containers, adds an IDE module and uses a
mutable image alias. Use only a disposable Incus project and fixture data;
never import it unchanged into a customer project. Before a shared trial,
remove unnecessary modules, sudo and nesting, pin the base image fingerprint
and exact provider/module versions, retain the generated Terraform lock file,
and cap CPU, RAM and disk. Inspect all plans for volume deletion. A template
push or workspace creation requires a separately approved test endpoint and
provisioner scope. See [Coder's dependency guidance](https://coder.com/docs/templates/managing-templates/dependencies).

## Trial acceptance

- Run one isolated test workspace using the native provider. No production
  credentials, customer records or host root socket inside it.
- Measure Coder server and provisioner footprint separately from the Incus
  container agent. Measure start/stop, disk space and image sharing.
- Start/stop/restart a fake background CCCC job and show a live job cannot
  be stopped by idle detection. Leave auto-stop disabled until this passes.
- Replace the software environment twice, retaining fixture state and
  proving rollback. Preserve a separately verified state copy before any
  destructive plan. Record actual exclusive disk consumption and reclaim.
- Compare the native lifecycle primitives against existing Hostops helpers
  and record which source and tests can be retired. Keep existing callers
  until equivalent safeguards and recovery have passed.

Coder's licensing, control-plane database and resource cost, and a single
authority for lifecycle transitions with Campaign Manager remain open before
production adoption. No production rollout follows from staging the example.
