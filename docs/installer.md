# Universal Ubuntu 26.04 node installer

The direct-write amd64 image defaults to **Boot existing disk** after 10 seconds. This entry looks for the installed Ubuntu boot loader and leaves the menu open if it cannot boot it. Select **MyNebula install: review the target disk** to start a separate local-console confirmation. After confirmation, Ubuntu autoinstall provisions an OpenNebula 7.4.1 native LXC node unattended. The image carries BIOS and UEFI boot entries and an empty writable FAT partition named `MYNEBCFG`. A blank, missing, ambiguous or already used private volume aborts installation before disk selection.

## OpenNebula package pin

The signed-package QEMU gate at [2004f3f](https://github.com/chriscoveries/mynebula/actions/runs/47636746240) passed Ubuntu 26.04 package configuration, cgroup v2 and explicit activation of `lxcfs.service`, including the `fuse.lxcfs` mount and virtual meminfo readback. Firstboot now enables and starts that unit, retries readiness before enrollment even on resumed installation, and the node verifier independently checks the enabled, active and readable filesystem. This is a local prerequisite, not a proof of an OpenNebula-managed container or post-reboot recovery.

The candidate targets `opennebula-node-lxc=7.4.1-1` on the existing Ubuntu 26.04 Community repository. Require signed APT metadata, package availability and dependency resolution on a fresh disposable install before physical deployment. Existing KVM proof does not establish LXC package installation. Firstboot uses the versioned repository and selects its signing fingerprint `0B2D385C7C9304B11A0367B905A05927906DC27C`. [Ubuntu 26.04 package repository](https://downloads.opennebula.io/repo/7.4.1/Ubuntu/26.04/dists/stable/)

OpenNebula 7.4.2 is an Enterprise maintenance release. It requires a coordinated front-end and node upgrade, including `onecfg upgrade` on the front end. OpenNebula's platform notes also require the same OS version within a zone. A disposable guest proving local LXC installation does not qualify a mixed-OS cluster. [7.4.2 release notes](https://docs.opennebula.io/7.4/software/release_information/release_notes/resolved_issues_742/) · [Platform notes](https://docs.opennebula.io/7.4/software/release_information/release_notes/platform_notes/)

## Build the image

Use an Ubuntu 26.04 amd64 build VM or the hosted installer workflow. Obtain the official Ubuntu Server 26.04 LTS ISO and verify the signed checksum. Install `xorriso`, `dosfstools`, `fdisk`, `jq`, `python3-yaml`, `systemd`, `cloud-init`, `sudo` and `grub-common` in the build VM and refresh the signed Ubuntu apt lists. The build captures WPA supplicant with its dependencies for first boot on a Wi-Fi-only node. [Ubuntu ISO verification](https://ubuntu.com/tutorials/how-to-verify-ubuntu)

```sh
bash scripts/build-iso.sh --universal ubuntu-26.04.1-live-server-amd64.iso \
  build/nebula-universal-confirm-install.iso --yes-i-understand-disks-will-be-erased
```

Retain the printed SHA-256. The build validates the GRUB script, verifies the enabled shipped systemd units against the Ubuntu 26.04 unit graph, checks both El Torito platforms, and reads back the FAT label and GPT basic-data partition type. The installer verifies the enabled units again in the actual target root before reboot. Use an actual boot to verify either firmware mode.

### CI repeatability gate

CI derives `SOURCE_DATE_EPOCH` from its exact source commit and records it in the receipt. The existing xorriso and dosfstools binaries normalize staged timestamps, ISO/GPT identifiers and the empty FAT seed. The original Ubuntu image is still verified against Canonical's signed checksum. Two builds from fresh staging directories must produce the same SHA-256 before upload. This is a same-builder repeatability gate, not independent-runner or boot qualification. Private per-host mode is unchanged.

Decision: retain the distro tools (both GPL-3.0-or-later). Ubuntu 26.04 packages [xorriso 1.5.6](https://packages.ubuntu.com/resolute/xorriso) and [dosfstools 4.2](https://packages.ubuntu.com/resolute/dosfstools); their direct package dependencies are libc/libisoburn and libc respectively, already installed by CI. The [GNU xorriso project](https://www.gnu.org/software/xorriso/), [xorriso manual](https://manpages.debian.org/bookworm/xorriso/xorriso.1.en.html), and [dosfstools releases](https://github.com/dosfstools/dosfstools/releases) document these native features. [Reproducible Builds guidance](https://reproducible-builds.org/docs/system-images/) and the [Debian live-build implementation](https://salsa.debian.org/live-team/live-build/-/merge_requests/218) demonstrate the epoch approach; adopting the entire live-build framework would replace the existing signed-ISO patch path and add a separate image pipeline. No added packages or services. Identical clones intentionally share media identifiers; continue to require exactly one eligible private volume and qualify BIOS/UEFI boots separately.

## Private seed validation

Port the already qualified parser from #16 into the confirmation/reproducibility stack. The same bounded JSON decoder and native `ssh-keygen -l -f` validate both install and firstboot credentials. Reject duplicate fields at any depth, malformed public keys or optional credentials, and requested Wi-Fi without detected hardware before disk selection or confirmation. Retain the exact serial, local ERASE confirmation and post-confirmation identity checks. The parser uses existing PSF-licensed Python `json` and OpenSSH (BSD-style); Ubuntu 24.04 and 26.04 provide both. A separate jsonschema 4.26.0 (MIT, Python >=3.10) dependency requires attrs, referencing, jsonschema-specifications and rpds-py and cannot recover duplicate fields discarded by ordinary decoding. No runtime packages added; the pinned CI builder explicitly installs openssh-client for native parser tests. [Python JSON API](https://docs.python.org/3.14/library/json.html) · [OpenSSH contract](https://man.openbsd.org/ssh-keygen) · [jsonschema release](https://pypi.org/project/jsonschema/4.26.0/) · [Subiquity early-command contract](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html). This does not change the default boot entry or authorize unattended discovery; #24 remains separate.

The installer resolves the exact `/cdrom` major/minor in the existing `lsblk --json --tree` inventory. Every occurrence must descend from a disk or optical-device root; file-backed loops or unresolved mapper roots fail closed before confirmation. Native util-linux (2.39.3 on Ubuntu 24.04, 2.41.3 on 26.04) is already installed. Resolving arbitrary loop backing files using `losetup` and `findmnt --target` would require proving nested filesystem and mapper ancestry; defer that to separately qualified media. Ventoy documents its native device-mapper path; this guard permits mapped media with identifiable disk roots, but actual Ventoy boot remains unqualified. [lsblk contract](https://manpages.ubuntu.com/manpages/resolute/man8/lsblk.8.html) · [losetup contract](https://www.man7.org/linux/man-pages/man8/losetup.8.html) · [Ventoy mapping](https://ventoy.net/en/doc_compatible_mount.html) · [util-linux releases](https://www.kernel.org/pub/linux/utils/util-linux/v2.42/).

## Prepare a server

1. Obtain approval for the exact installation disk using its native udev `ID_SERIAL`. Supply that serial in the private file. The installer requires a unique eligible match. Installer media and the private volume are excluded along with USB, removable and mounted disks.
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

Omit `wifi` on wired systems. The installer discovers Ethernet devices by type and configures optional DHCP, with wired paths preferred over Wi-Fi. Before installation, it assigns a `nebula-` hostname derived from a permanent NIC MAC or the DMI serial. The installed node reads optional Wi-Fi credentials from the FAT volume and stores its persistent Netplan configuration with mode 0600. A tagged key can be supplied after local provisioning.

4. Cleanly unmount the volume and select the USB for a one-time boot. At the GRUB menu choose **MyNebula install: review the target disk**. At the local console, verify the displayed model, size, serial and path and enter `1`. The console repeats that identity. Type the displayed `ERASE <serial>` phrase to authorize the wipe. Any other response cancels. At reboot the installed disk must take priority while the private partition stays attached. The installer marks the volume after staging the installed system. The marked media refuses another install attempt before disk selection.
5. Check the firstboot verification report and frontend enrollment. The node verifies the tagged tailnet connection, OpenNebula 7.4.1, oneadmin SSH, native LXC tools, cgroup v2 and user namespace availability, the battery-gated host policy and the update policy. For the 7551 pilot, the frontend uses an independently verified SSH host key and explicit `--only-node` to register in its dedicated LXC cluster. A legacy KVM host is never converted. Remove the USB after the private file has been consumed.
6. To prepare the same stick for a separately approved install, clear its `install-complete` marker and provide a fresh private file and one-use key.

## New-host checklist

- Use the `confirm-install` artifact and its recorded archive and ISO hashes after it passes the four guest checks below. The earlier proof only established local provisioning and remains historical. [Guest proof and artifact tracking](https://github.com/chriscoveries/mynebula/issues/9)
- After the operator authorizes the write, identify the stick by serial, write the verified ISO, and seed `MYNEBCFG` with the approved install disk serial and public keys.
- Boot the new host once from USB, choose the install entry and confirm the exact disk, then reboot from the installed disk. Keep the private volume attached. Read the local verification report and run `sudo /usr/local/sbin/mynebula-verify-node.sh --report /var/lib/mynebula/verification.json` after supplying the authorized tagged key.
- Use the node's DHCP lease by MAC to find its address before enrollment. Use its tailnet name after enrollment. In a proof VM, the guest DHCP lease can differ from the address recorded by OpenNebula.
- Firstboot can report services deferred by `needrestart`. This is expected with the manual-restart policy. Check the firstboot exit status and the verifier result when assessing the install.
- Wait for `verified: true`, confirm front-end SSH as `oneadmin`, and register the node in its dedicated cluster. Confirm host monitor state `on` and use distinct names for the host and its guests.
- If the install fails, stop and retain the report. The earlier unattended image remains retained for recovery evidence. Re-arm only the approved target after the operator authorizes a fresh install.

The supplied admin public key logs in as `hyper`. SSH password authentication stays disabled, and `hyper` can run `sudo -n` for recovery even if firstboot has not completed. Use a dedicated administrator key.

## Enrollment pending

Firstboot installs OpenNebula, authorizes the frontend oneadmin key and applies the host policy before attempting Tailscale enrollment. If the private volume has no key, firstboot exits successfully after local verification. Its report at `/var/lib/mynebula/verification.json` shows `local_verified: true`, `tailscale: "pending"` and `verified: false`. The frontend waits for a fully verified report.

Keep the private volume attached while enrollment is pending. Add an authorized one-use tagged key to its `private.json` and run `sudo systemctl start mynebula-firstboot.service`. If you have already enrolled the node with an authorized `tailscale up`, the same command verifies the tag, consumes the private file and reruns verification. For an independent post-reboot check, run `sudo /usr/local/sbin/mynebula-verify-node.sh --report /var/lib/mynebula/verification.json`.

## Disposable proof

Run these four checks against the same candidate ISO before a physical USB write. Use an installed test system that can boot without modifying its disk for the checksum comparison.

| Operator action | Required result |
| --- | --- |
| Let the 10-second timer expire with an armed private volume | The existing Ubuntu disk boots and its hash is unchanged |
| Choose install and type the confirmation shown for the exact disk | Installation and firstboot complete with the verification results below |
| Choose install, select the displayed disk and decline the erase | The installer stops and the target disk hash is unchanged |
| Choose install with an empty `MYNEBCFG` | The installer stops before disk selection and the target disk hash is unchanged |

1. Use the approved disposable template with UEFI and a wired NIC. Nested KVM is unnecessary for native LXC. Download the selected CI artifact directly to the operator's staging route and record its source commit. Verify the artifact archive SHA-256 and then verify `installer.sha256` against the extracted ISO. Keep the previous registered ISO available for rollback.
2. Attach the ISO read-only, one empty disposable system disk, and a separate writable FAT volume labelled `MYNEBCFG`. Seed `private.json` with the disposable system disk's native serial and the two public keys. Leave enrollment open until the operator supplies an authorized key.
3. Boot the ISO and confirm the disposable target from its local console. Boot the installed system disk with `MYNEBCFG` still attached. Wait for the firstboot oneshot to exit. Require `Result=success`, `ExecMainStatus=0` and an exit timestamp from this boot. The unit can become inactive after success. Run the node verifier in pending-enrollment mode.

   ```sh
   sudo systemctl show mynebula-firstboot.service --property=Result,ExecMainStatus,ExecMainExitTimestamp
   dpkg-query -W opennebula-node-lxc opennebula-common opennebula-rubygems
   sudo /usr/local/sbin/mynebula-verify-node.sh --pending --report /var/lib/mynebula/verification.json
   ```

4. Require the exact reviewed LXC node package version, LXC CLI, cgroup v2, user namespaces and oneadmin account. These are preconditions rather than proof of a running container. With the public-keys-only seed, require `local_verified: true`, `tailscale: "pending"` and `verified: false`. Save the ISO digest, firstboot results and redacted verifier report. This completes the local guest proof.
5. In a separately authorized enrollment proof, supply the tagged key, run the verifier again after reboot, then run `frontend-autoregister.py --only-node` with the exact generated proof hostname on the approved front end. Check media consumption, `verified: true`, `driver: lxc`, the dedicated test cluster, both LXC driver fields and monitor state `on`. Import a filesystem-based image and launch an explicitly unprivileged container with contextualized SSH, enforced CPU/memory limits, isolated network, restart/recreate and persistent data recovery. Run a trusted CIFast build. Separately qualify GPU device access if needed. Never weaken host-wide AppArmor or use privileged containers as a workaround. Complete a separate legacy boot when legacy firmware coverage is required.

Retain the build digest and a redacted proof record. Terminate the proof VM and remove its private setup disk through the approved operator route. For an enrolled proof, also remove its registered proof host, empty dedicated cluster and proof tailnet device.

## Native LXC pilot

Owner direction 6 December 2026: 7551 first; existing 7550 workloads stay on their current stack. The confirmed-install path is native LXC; the older per-host and Ventoy renderers are retained as legacy KVM paths pending separate retirement. The installer must not be used to convert an already provisioned KVM node. Keep prior artifacts and CI-only builds. Do not install the pilot registrar as a timer; require verified host keys and explicitly selected node. The `lxc` verification flag means local prerequisites passed, not that a container booted. See [LXC node installation](https://docs.opennebula.io/7.4/software/installation_process/cluster_installation/lxc_node_installation/) and [LXC driver limitations](https://docs.opennebula.io/7.4/product/operation_references/hypervisor_configuration/lxc_driver/).
