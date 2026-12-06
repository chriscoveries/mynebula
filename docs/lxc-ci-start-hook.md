# CI guests: tenant antispoof before guest init

On a tenant-isolated LXC host, the bridge drops each guest port's frames until that port's antispoof rules exist. A periodic reconcile (every 15 s) builds the rules from the live bridge ports and their LXC configs.

A CI guest boots in about a second, and its bootstrap made its first request to GARM about three seconds after network-up. Those packets were dropped, so the bootstrap failed with a transport error. That was measured on 6 Dec: the bridge drop counter rose and the GARM forwarder's DNAT counter did not.

## Fix

An LXC `start-host` hook runs on the host, in the host network namespace, after the veth is attached and before the guest's init starts. It runs the reconcile and confirms that the port has its accept rule.

- `scripts/lxc-start-host-antispoof.sh` is installed as `/usr/local/sbin/mynebula-lxc-start-host`.
  - It is idempotent and retries for up to about 3 s.
  - It never fails the container start; the periodic timer stays as the backstop.
  - It logs to the journal with tag `mynebula-lxc-start-host`.
- `scripts/lxc-profile-ci_runner` is installed on the frontend as `/var/lib/one/remotes/etc/vmm/lxc/profiles/ci_runner`, then pushed with `onehost sync <host> --force`.
- The CI template sets `LXC_PROFILES="ci_runner"`. `LXC_PROFILES` is a restricted attribute (see `docs/frontend-ci-bounds.md`), so only admin templates can select it.

## Why a profile and not RAW

The OpenNebula 7.4.1 LXC driver's RAW parser accepts only keys matching `lxc.(word.)*word`, where a word has no hyphen. So `lxc.hook.start-host` written in RAW is silently dropped. The driver also overrides RAW `lxc.include` and `lxc.mount.entry` with its own values. A profile file is included verbatim.

## Verified

On a disposable guest using the CI envelope, with the real GARM origin and a dummy token:

- The hook logged `antispoof ready for one-<id>-0` 2 s before the bootstrap's `lease-verified`.
- The first metadata request reached GARM: the DNAT counter went up by 1, the bridge drop counter didn't move, and GARM answered 401 for the dummy token.
