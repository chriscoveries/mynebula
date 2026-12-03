# Universal Ubuntu 26.04 node installer

The direct-write amd64 image starts Ubuntu autoinstall and provisions an OpenNebula 7.4.1 KVM node. It carries Ubuntu's BIOS and UEFI boot entries and an empty writable FAT partition named `MYNEBCFG`. A missing, ambiguous or already used private volume aborts installation before disk selection.

## OpenNebula package pin

The Ubuntu 26.04 Community repository ships `opennebula-node-kvm=7.4.1-1` with `opennebula-common=7.4.1-1` and `opennebula-rubygems=7.4.1-1`. Firstboot uses the versioned repository and selects its signing fingerprint `0B2D385C7C9304B11A0367B905A05927906DC27C`. [Ubuntu 26.04 package repository](https://downloads.opennebula.io/repo/7.4.1/Ubuntu/26.04/dists/stable/)

OpenNebula 7.4.2 is an Enterprise maintenance release. It requires a coordinated front-end and node upgrade, including `onecfg upgrade` on the front end. OpenNebula's platform notes also require the same OS version within a zone. A disposable guest proving local installation and libvirt access does not qualify a mixed-OS cluster. [7.4.2 release notes](https://docs.opennebula.io/7.4/software/release_information/release_notes/resolved_issues_742/) · [Platform notes](https://docs.opennebula.io/7.4/software/release_information/release_notes/platform_notes/)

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

## New-host checklist

- The qualified OpenNebula `7.4.1-1` ISO came from hosted run `47185070388` at source `b3e4fc186617a891e8145dae29edf95607af453e`. Its archive SHA-256 is `0cde73d91d3d25eacd723a991fdd389e15940936ac8e52d372233b7470e3186e`. Verify the extracted or operator-retained ISO has SHA-256 `8fece4ee7e9db8abc838d0bcefcbc3ff0c9a97e81a84e547f8ae4c5ea56a2d3e`. The disposable guest booted and passed local verification with tagged enrollment pending. [Hosted artifact](https://github.com/chriscoveries/mynebula/actions/runs/47185070388/artifacts/15764976957) · [Guest proof](https://github.com/chriscoveries/mynebula/issues/9#issuecomment-7391671119)
- After the operator authorizes the write, identify the stick by serial, write the verified ISO, and seed `MYNEBCFG` with the approved install disk serial and public keys.
- Boot the new host once from USB and then from the installed disk. Keep the private volume attached. Read the local verification report and run `sudo /usr/local/sbin/mynebula-verify-node.sh --report /var/lib/mynebula/verification.json` after supplying the authorized tagged key.
- Use the node's DHCP lease by MAC to find its address before enrollment. Use its tailnet name after enrollment. In a proof VM, the guest DHCP lease can differ from the address recorded by OpenNebula.
- Firstboot can report services deferred by `needrestart`. This is expected with the manual-restart policy. Check the firstboot exit status and the verifier result when assessing the install.
- Wait for `verified: true`, confirm front-end SSH as `oneadmin`, and register the node in its dedicated cluster. Confirm host monitor state `on` and use distinct names for the host and its guests.
- If the install fails, stop and retain the report. The operator retains the previous registered image from source `a25f4db64d9324ee4e30b9f24f26c79de4a49db8`. Verify its ISO SHA-256 `bd8f450ebfb0e67d81b95aefe92e9569cc4e8fc25ede0366fbf2323f8a03093d` before using it. Re-arm only the approved target after the operator authorizes a fresh install.

The supplied admin public key logs in as `hyper`. SSH password authentication stays disabled, and `hyper` can run `sudo -n` for recovery even if firstboot has not completed. Use a dedicated administrator key.

## Disk selection decision

Use the existing Subiquity early-command and native udev/lsblk checks. Subiquity supports a native largest-disk selector, but its size heuristic cannot establish operator approval; multiple native match candidates may be chosen arbitrarily. Retain the existing uniqueness check and render both the exact serial and device path. The Ubuntu 26.04 installer already ships these facilities; no new package or Python dependency. Canonical maintains Subiquity (GPL-3 license file; [release history](https://github.com/canonical/subiquity/releases), [source](https://github.com/canonical/subiquity), [storage and early-command contracts](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html)). The image still needs an independent disposable boot proof before release; this check alone does not provide live SSH or Tailscale before installation.

## Enrollment pending

Firstboot installs OpenNebula, authorizes the frontend oneadmin key and applies the host policy before attempting Tailscale enrollment. If the private volume has no key, firstboot exits successfully after local verification. Its report at `/var/lib/mynebula/verification.json` shows `local_verified: true`, `tailscale: "pending"` and `verified: false`. The frontend waits for a fully verified report.

Keep the private volume attached while enrollment is pending. Add an authorized one-use tagged key to its `private.json` and run `sudo systemctl start mynebula-firstboot.service`. If you have already enrolled the node with an authorized `tailscale up`, the same command verifies the tag, consumes the private file and reruns verification. For an independent post-reboot check, run `sudo /usr/local/sbin/mynebula-verify-node.sh --report /var/lib/mynebula/verification.json`.

## Disposable proof

1. Use the approved disposable template with UEFI, a wired NIC and nested KVM. Download the selected CI artifact directly to the operator's staging route and record its source commit. Verify the artifact archive SHA-256 and then verify `installer.sha256` against the extracted ISO. Keep the previous registered ISO available for rollback.
2. Attach the ISO read-only, one empty disposable system disk, and a separate writable FAT volume labelled `MYNEBCFG`. Seed `private.json` with the disposable system disk's native serial and the two public keys. Leave enrollment open until the operator supplies an authorized key.
3. Boot the ISO once, then boot the installed system disk with `MYNEBCFG` still attached. Wait for the firstboot oneshot to exit. Require `Result=success`, `ExecMainStatus=0` and an exit timestamp from this boot. The unit can become inactive after success. Run the node verifier in pending-enrollment mode.

   ```sh
   sudo systemctl show mynebula-firstboot.service --property=Result,ExecMainStatus,ExecMainExitTimestamp
   dpkg-query -W opennebula-node-kvm opennebula-common opennebula-rubygems
   sudo /usr/local/sbin/mynebula-verify-node.sh --pending --report /var/lib/mynebula/verification.json
   ```

4. Require the exact `7.4.1-1` package set, working `/dev/kvm` and oneadmin's system libvirt connection. With the public-keys-only seed, require `local_verified: true`, `tailscale: "pending"` and `verified: false`. Save the ISO digest, firstboot results and redacted verifier report. This completes the local guest proof.
5. In a separately authorized enrollment proof, supply the tagged key, run the verifier again after reboot, then run `frontend-autoregister.py --only-node` with the exact generated proof hostname on the approved front end. Check media consumption, `verified: true`, the dedicated test cluster and monitor state `on`. Complete a separate legacy boot when legacy firmware coverage is required.

Retain the build digest and a redacted proof record. Terminate the proof VM and remove its private setup disk through the approved operator route. For an enrolled proof, also remove its registered proof host, empty dedicated cluster and proof tailnet device.
