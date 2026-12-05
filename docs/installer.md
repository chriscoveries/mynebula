# Universal Ubuntu 26.04 node installer

The direct-write amd64 image starts Ubuntu autoinstall and provisions an OpenNebula 7.4.1 KVM node. It carries Ubuntu's BIOS and UEFI boot entries and an empty writable FAT partition named `MYNEBCFG`. A missing, ambiguous or already used private volume aborts installation before disk selection.

## Build the image

Use an Ubuntu 26.04 amd64 build VM or the hosted installer workflow. Obtain the official Ubuntu Server 26.04 LTS ISO and verify the signed checksum. Install `xorriso`, `dosfstools`, `fdisk`, `jq`, `python3-yaml`, `systemd`, `cloud-init` and `sudo` in the build VM and refresh the signed Ubuntu apt lists. The build captures WPA supplicant with its dependencies for first boot on a Wi-Fi-only node. [Ubuntu ISO verification](https://ubuntu.com/tutorials/how-to-verify-ubuntu)

```sh
bash scripts/build-iso.sh --universal ubuntu-26.04.1-live-server-amd64.iso \
  build/nebula-universal-AUTO-WIPES.iso --yes-i-understand-disks-will-be-erased
```

Retain the printed SHA-256. The build verifies the enabled shipped systemd units against the Ubuntu 26.04 unit graph, checks both El Torito platforms, and reads back the FAT label and GPT basic-data partition type. The installer verifies the enabled units again in the actual target root before reboot. Use an actual boot to verify either firmware mode.

## Prepare a server

1. Obtain approval for the exact installation disk using its native udev `ID_SERIAL`. The installer refuses a missing, malformed or ambiguous serial; it never falls back to disk size. Installer media and the private volume are excluded along with USB, removable and mounted disks. Supply the approved exact serial for every installation, including disposable proofs.
2. Verify the artifact checksum and identify the intended USB stick by device serial. Write the image to that approved device with a raw image writer. This overwrites the entire USB. Reconnect it and mount its `MYNEBCFG` partition.
3. Put `private.json` at the partition root. Obtain a short-lived, one-use tagged auth key and the two public keys. Strip public key comments. Enter values on the private volume.

```json
{
  "disk_serial": "EXACT_UDEV_ID_SERIAL",
  "admin_public_key": "OPENSSH_PUBLIC_KEY_WITHOUT_COMMENT",
  "frontend_oneadmin_public_key": "FRONTEND_PUBLIC_KEY_WITHOUT_COMMENT",
  "tailscale_auth_key": "ONE_USE_TAGGED_AUTH_KEY",
  "wifi": {"ssid": "OPTIONAL_NETWORK", "psk": "OPTIONAL_WPA_PASSPHRASE"}
}
```

The same private-seed validation runs before storage selection and at first boot. Duplicate JSON keys (including nested Wi-Fi fields), malformed optional credentials and configured Wi-Fi without detected hardware stop before selecting a disk. A missing Tailscale key is still supported for pending enrollment. The two public keys must also parse successfully with OpenSSH's native `ssh-keygen -l -f` before disk selection. A syntactically valid Tailscale token still needs server-side acceptance. Key parsing does not prove possession or live SSH reachability.

For SSH key parsing, reuse the OpenSSH client already shipped with Ubuntu Server and required by openssh-server. Ubuntu 26.04's maintained OpenSSH package is 10.2p1 with distribution security updates; the signed image controls the live version. Its upstream licence is principally BSD. A Python cryptography parser would add a direct library and CFFI dependency on CPython; a handwritten SSH wire decoder would duplicate the server's parser. The native CLI is the smaller choice. The minimal CI build container explicitly installs openssh-client for the real-parser tests. [OpenSSH source and licence](https://github.com/openssh/openssh-portable) · [Ubuntu package](https://packages.ubuntu.com/resolute/openssh-client) · [ssh-keygen contract](https://man.openbsd.org/ssh-keygen) · [cryptography alternatives](https://github.com/pyca/cryptography/blob/main/pyproject.toml).

Keep the existing Python standard-library decoder (`object_pairs_hook` detects duplicate keys) and shared field checks. Ubuntu 26.04 ships Python 3.14. The alternative MIT-licensed jsonschema 4.26.0 supports Python 3.10+ but adds attrs, referencing, jsonschema-specifications and rpds-py, and still needs a duplicate-aware decoder and hardware checks. For five seed fields that dependency tree provides no demonstrated deletion. [Python JSON API](https://docs.python.org/3.14/library/json.html) · [Ubuntu package](https://packages.ubuntu.com/resolute/python3) · [jsonschema release](https://pypi.org/project/jsonschema/4.26.0/) · [dependencies](https://github.com/python-jsonschema/jsonschema/blob/main/pyproject.toml).

Omit `wifi` on wired systems. The installer discovers Ethernet devices by type and configures optional DHCP, with wired paths preferred over Wi-Fi. Before installation, it assigns a `nebula-` hostname derived from a permanent NIC MAC or the DMI serial. The installed node reads optional Wi-Fi credentials from the FAT volume and stores its persistent Netplan configuration with mode 0600. A tagged key can be supplied after local provisioning.

4. Cleanly unmount the volume and select the USB for a one-time boot. At reboot the installed disk must take priority while the private partition stays attached. The installer marks the volume after staging the installed system. A second boot from the same armed USB then stops before any storage action.
5. Check the firstboot verification report and frontend enrollment. The node verifies the tagged tailnet connection, OpenNebula 7.4.1, oneadmin SSH and libvirt, `/dev/kvm`, the battery-gated host policy and the update policy. The frontend reads the report over SSH and registers the node in its dedicated cluster. Remove the USB after the private file has been consumed.
6. To prepare the same stick for a separately approved install, clear its `install-complete` marker and provide a fresh private file and one-use key.

The supplied admin public key logs in as `hyper`. SSH password authentication stays disabled, and `hyper` can run `sudo -n` for recovery even if firstboot has not completed. Use a dedicated administrator key.

## Disk selection decision

Use the existing Subiquity early-command and native udev/lsblk checks. Subiquity supports a native largest-disk selector, but its size heuristic cannot establish operator approval; multiple native match candidates may be chosen arbitrarily. Retain the existing uniqueness check and render both the exact serial and device path. The Ubuntu 26.04 installer already ships these facilities; no new package or Python dependency. Canonical maintains Subiquity (GPL-3 license file; [release history](https://github.com/canonical/subiquity/releases), [source](https://github.com/canonical/subiquity), [storage and early-command contracts](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html)). The image still needs an independent disposable boot proof before release; this check alone does not provide live SSH or Tailscale before installation.

## Wired discovery-only boot (experimental)

Use an unarmed private volume with only the administrator key:

```json
{
  "discovery_only": true,
  "admin_public_key": "OPENSSH_PUBLIC_KEY_WITHOUT_COMMENT"
}
```

The early command validates this seed, requires a detected wired interface, configures the live ISO's existing SSH service for public-key authentication as `ubuntu` only, and holds the installer indefinitely before disk selection. It does not change the target configuration or mark the volume installed. The discovery branch explicitly requests DHCP on every detected wired port in a live-only `/run/netplan/99-mynebula-live.yaml`, using the same route-metric helper as the installed config. After validating and starting key-only SSH, it applies the DHCP configuration and waits for any selected wired interface to have routable IPv4 using native systemd-networkd-wait-online. Unplugged ports do not block an online port; no DHCP means the installer stays held. This is local interface readiness, not a proof of remote SSH reachability or a DHCP lease. Key-only SSH activation must succeed before MyNebula applies additional DHCP configuration; validation, restart or active-state failure stops discovery before that apply. Existing live ISO networking or pre-hook SSH exposure remains a separate VM qualification concern. Test actual addressing and authenticated SSH in a disposable boot, including two wired NICs with only one connected and late cable connection. A discovery seed cannot include a disk serial, Wi-Fi credentials, frontend key or enrollment token, and cannot be used by installed firstboot. There is no remote resume trigger. To install, shut down and rearm with a fresh explicitly approved serial and the normal installation seed. Do not use this experimental image on physical hardware before review.

Decision: reuse the Ubuntu Server 26.04 ISO's existing OpenSSH service (10.2p1, principally BSD licensed; amd64 package 608 kB download / 2.8 MB installed, already in the image). No extra runtime package. Subiquity's `ssh` section configures the **target** only; a live cloud-init NoCloud seed could also configure the ephemeral user, but would require a second seed integration and coordination with the existing private FAT reader. Use the existing Subiquity early-command hook and native `sshd -t -f` instead. The standalone live configuration avoids include precedence and disables password, keyboard-interactive and root login. [Canonical security overview](https://github.com/canonical/subiquity/blob/main/doc/explanation/security-overview.rst), [cloud-init interaction](https://canonical-subiquity.readthedocs-hosted.com/en/latest/explanation/cloudinit-autoinstall-interaction.html), [OpenSSH source](https://github.com/openssh/openssh-portable), [Ubuntu package](https://packages.ubuntu.com/resolute/openssh-server), [sshd_config](https://man.openbsd.org/sshd_config).

DHCP decision: Canonical documents that Subiquity early commands precede its own network probing, and cloud-init fallback normally picks one interface. Reuse distro Netplan (GPL-3.0; upstream v1.2.2, Ubuntu 24.04 updates 1.1.2 and 26.04 updates 1.2) and networkd (LGPL-2.1-or-later wait-online unit; stable upstream v262.2, Ubuntu 24.04 v255 and 26.04 v259). Netplan 24.04 amd64 CLI is about 68 kB/342 kB installed plus existing libraries/bindings; no added package or daemon. A separate DHCP client or custom `ip -j` polling loop would duplicate the live network stack and link-state waiting. Netplan merges identical device IDs, while networkd selects the first matching generated .network file in lexical order. Discovery uses distinct 00-mynebula-prefixed IDs with literal name matches so ordinary cloud-init interface-name or alias definitions remain intact and sort later. This avoids inheriting their match/route settings; native compilation checks both kinds of fallback. Earlier arbitrary networkd files, existing rename rules, and actual live link ownership remain exact-ISO qualification concerns. See [Netplan IDs](https://netplan.readthedocs.io/en/stable/structure-id/) and [networkd matching](https://manpages.ubuntu.com/manpages/resolute/man5/systemd.network.5.html). Use the native per-interface `routable`, `--any`, `--ipv4`, `--timeout=0` contract. No network apply occurs in the normal installation branch. [Early commands](https://github.com/canonical/subiquity/blob/main/doc/reference/autoinstall-reference.rst) · [cloud-init fallback](https://docs.cloud-init.io/en/23.2.2/reference/network-config.html) · [Netplan source and license](https://github.com/canonical/netplan) · [releases](https://github.com/canonical/netplan/releases) · [configuration precedence](https://netplan.readthedocs.io/en/stable/structure-id/) · [Ubuntu example](https://ubuntu.com/server/docs/configuring-networks/) · [24.04 package](https://packages.ubuntu.com/noble-updates/netplan.io) · [26.04 package](https://packages.ubuntu.com/resolute-updates/netplan.io) · [systemd releases](https://github.com/systemd/systemd/releases) · [native unit/license](https://github.com/systemd/systemd/blob/main/units/systemd-networkd-wait-online.service.in) · [26.04 wait-online contract](https://manpages.ubuntu.com/manpages/resolute/man8/systemd-networkd-wait-online.8.html).

Cold-start SSH decision (5 Dec): prepare the root-owned mode-0755 `/run/sshd` privilege-separation directory with the existing coreutils `install -d` before standalone `sshd -t`. Socket activation may defer service runtime-directory creation until startup; starting the service first would reverse the validation ordering. No extra packages or persistent unit changes. CI now removes its fixture-only empty runtime directory and replays this exact command before native syntax validation and both authentication modes. [OpenSSH privilege separation setup](https://github.com/openssh/openssh-portable/blob/master/README.privsep) · [Ubuntu OpenSSH versions](https://documentation.ubuntu.com/release-notes/26.04/summary-for-lts-users/) · [Ubuntu socket activation](https://discourse.ubuntu.com/t/sshd-now-uses-socket-based-activation-ubuntu-22-10-and-later/30189/1) · [GNU coreutils install](https://www.gnu.org/software/coreutils/manual/html_node/install-invocation.html) · [Ubuntu 26.04 Rust coreutils](https://packages.ubuntu.com/resolute/rust-coreutils) (existing MIT implementation, 0.8.0 base; Ubuntu 24.04 GNU coreutils 9.4 GPL-3+). The native fixture is a cold-start prerequisite test, not proof of the exact ISO boot or service unit lifecycle.

Tailscale live enrollment is still separate work. A memory-state ephemeral device avoids copying node credentials across reboot, but needs a separately scoped bootstrap key and owner-approved tag/ACL. Do not consume the installed node's one-use key in live discovery. [Tailscale ephemeral nodes](https://tailscale.com/docs/features/ephemeral-nodes). Verify trusted host identity before connecting over LAN; a live SSH host-key trust policy is required before unattended remote control.

Acceptance gate: disposable VM with two disks (including an approved-looking fixture disk) and Ethernet. Prove DHCP, key login, password and wrong-key rejection, no writes to either disk, no storage selection, and no install after interrupting the hold. Prove normal installation mode still works in a separate disposable boot. The live user has sudo on the installer ISO: this feature is for authorized administrators only. Unit tests use mocks and cannot establish these live properties.

## Enrollment pending

Firstboot installs OpenNebula, authorizes the frontend oneadmin key and applies the host policy before attempting Tailscale enrollment. If the private volume has no key, firstboot exits successfully after local verification. Its report at `/var/lib/mynebula/verification.json` shows `local_verified: true`, `tailscale: "pending"` and `verified: false`. The frontend waits for a fully verified report.

Keep the private volume attached while enrollment is pending. Add an authorized one-use tagged key to its `private.json` and run `sudo systemctl start mynebula-firstboot.service`. If you have already enrolled the node with an authorized `tailscale up`, the same command verifies the tag, consumes the private file and reruns verification. For an independent post-reboot check, run `sudo /usr/local/sbin/mynebula-verify-node.sh --report /var/lib/mynebula/verification.json`.

## Disposable proof

Boot the ISO once as a UEFI VM's CD with an empty disposable system disk, a wired NIC and nested KVM. Attach a second writable FAT disk with label `MYNEBCFG` as the private partition equivalent. Boot the installed disk with the private volume still attached. Run `frontend-autoregister.py --only-node` with the exact generated proof hostname on the approved frontend. Confirm unattended installation, tagged enrollment, media consumption, verifier success, a dedicated frontend cluster and host monitor state `on`. Run the verifier again after reboot. Complete a legacy boot separately when legacy firmware coverage is required.

Retain the build digest and a redacted proof record. Delete only the disposable proof host and its empty dedicated cluster, terminate the proof VM, remove the private setup disk and remove the proof tailnet device through the approved operator route.
