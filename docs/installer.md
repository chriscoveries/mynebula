# Universal Ubuntu 26.04 node installer

The direct-write amd64 image defaults to **Boot existing disk** after 10 seconds. This entry looks for the installed Ubuntu boot loader and leaves the menu open if it cannot boot it. Select **MyNebula install: review the target disk** to start a separate local-console confirmation. After confirmation, Ubuntu autoinstall provisions an OpenNebula 7.4.1 native LXC node unattended. The image carries BIOS and UEFI boot entries and an empty writable FAT partition named `MYNEBCFG`. A blank, missing or ambiguous private volume aborts installation before disk selection.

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

Port the already qualified parser from #16 into the confirmation/reproducibility stack. The same bounded JSON decoder and native `ssh-keygen -l -f` validate both install and firstboot credentials. Reject duplicate fields at any depth, malformed public keys or optional credentials, before disk selection or confirmation. Retain the exact selected disk serial, local ERASE confirmation and post-confirmation identity checks. The parser uses existing PSF-licensed Python `json` and OpenSSH (BSD-style); Ubuntu 24.04 and 26.04 provide both. A separate jsonschema 4.26.0 (MIT, Python >=3.10) dependency requires attrs, referencing, jsonschema-specifications and rpds-py and cannot recover duplicate fields discarded by ordinary decoding. No runtime packages added; the pinned CI builder explicitly installs openssh-client for native parser tests. [Python JSON API](https://docs.python.org/3.14/library/json.html) · [OpenSSH contract](https://man.openbsd.org/ssh-keygen) · [jsonschema release](https://pypi.org/project/jsonschema/4.26.0/) · [Subiquity early-command contract](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html). The default boot entry stays on the existing disk.

The installer resolves the exact `/cdrom` major/minor in the existing `lsblk --json --tree` inventory. Every occurrence must descend from a disk or optical-device root; file-backed loops or unresolved mapper roots fail closed before confirmation. Native util-linux (2.39.3 on Ubuntu 24.04, 2.41.3 on 26.04) is already installed. Resolving arbitrary loop backing files using `losetup` and `findmnt --target` would require proving nested filesystem and mapper ancestry; defer that to separately qualified media. Ventoy documents its native device-mapper path; this guard permits mapped media with identifiable disk roots, but actual Ventoy boot remains unqualified. [lsblk contract](https://manpages.ubuntu.com/manpages/resolute/man8/lsblk.8.html) · [losetup contract](https://www.man7.org/linux/man-pages/man8/losetup.8.html) · [Ventoy mapping](https://ventoy.net/en/doc_compatible_mount.html) · [util-linux releases](https://www.kernel.org/pub/linux/utils/util-linux/v2.42/).

## Prepare reusable media

Use the reviewed hosted artifact and [handoff verifier](../scripts/verify-installer-handoff.py) before preparing media. The operator writes physical media only after the disposable matrix passes and the owner authorizes that exact artifact. Populate the private FAT partition separately, then cleanly unmount it.

In the tailnet admin console enable device approval and create a **reusable**, tagged `tag:nebula-node` auth key with **Pre-approved** off. Place it in `private.json` on the private partition along with both OpenSSH public keys without comments and the optional Wi-Fi configuration.

```json
{
  "admin_public_key": "OPENSSH_PUBLIC_KEY_WITHOUT_COMMENT",
  "frontend_oneadmin_public_key": "FRONTEND_PUBLIC_KEY_WITHOUT_COMMENT",
  "tailscale_auth_key": "REUSABLE_NON_PREAPPROVED_TAGGED_KEY",
  "wifi": {"ssid": "OPTIONAL_NETWORK", "psk": "OPTIONAL_WPA_PASSPHRASE"}
}
```

Omit `disk_serial` to reuse the same seed across machines with one eligible disk each. With several eligible disks, supply one exact udev `ID_SERIAL` and repeat the local confirmation. Installation excludes the installer and private media devices and all USB, removable, mounted or read-only disks. The installed system keeps a private reference to the seed verified during confirmation. It reads the media without changing it.

Choose **MyNebula install: review the target disk** at the boot menu. Verify the model, size, serial and path and enter `1`. Verify the repeated identity and type the displayed `ERASE <serial>` phrase. Any other input cancels. Device approval never authorizes disk erasure.

Boot from the installed disk with the seed attached until the first join. The installed node uses Ethernet DHCP with lower netplan route metrics than Wi-Fi. On hosts with a radio it writes the optional Wi-Fi profile mode 0600. The installed node creates its own SSH host key and shows the ED25519 SHA-256 fingerprint on the local tty1 login banner. The reusable key is used from a root-only file under `/run` for the one join attempt. After submission, keep the same tailscaled state across reboot. The stick stays unchanged.

## Approve and reconcile

In the tailnet admin console confirm the intended device is waiting for approval. Match its generated name against the local console before approving it. Enter the ED25519 SHA-256 fingerprint independently from that console. Create a root-owned JSON record on the frontend with its generated name, stable tailnet node ID, approved tailnet IPv4 address, approval state and console fingerprint. Keep the record in a directory writable only by root.

```json
{
  "node": "GENERATED_NODE_NAME",
  "node_id": "STABLE_TAILNET_NODE_ID",
  "state": "approved",
  "fingerprint": "CONSOLE_SHA256_FINGERPRINT",
  "tailnet_address": "APPROVED_TAILNET_IPV4"
}
```

The frontend joins the approval record to the current tagged peer by its stable node ID (the peer's `ID` field), generated name and literal tailnet address. It verifies the route uses `tailscale0`, checks the console fingerprint, then reads current LXCFS readiness and the provisioning report over strictly pinned SSH as oneadmin. It rechecks the peer, route, native SSH and approval record before each create. OpenNebula gets the same literal address and verified host key. The generated node name names its dedicated cluster. This pilot uses device approval and the pinned data-plane handshake without a Tailscale API credential. [Tailscale device approval](https://tailscale.com/docs/features/access-control/device-management/device-approval)

Set the effective native OpenNebula SSH policy for this approved address in oneadmin's private SSH configuration. Place the address-specific block before broader defaults. The program checks the effective destination, port, interface, pin file and strict policy using the same SSH user and address as the native driver. It checks the stored pin and opens a native SSH session again even on a replay. [OpenNebula driver SSH](https://github.com/OpenNebula/one/blob/108d8922c2073b0950281bc3f8ed86782e527fff/src/mad/ruby/CommandManager.rb#L265-L273) · [OpenNebula SSH configuration](https://docs.opennebula.io/7.4/product/control_plane_configuration/large-scale_deployment/advanced_ssh_usage/)

```sshconfig
Host APPROVED_TAILNET_IPV4
    User oneadmin
    Port 22
    BindInterface tailscale0
    HostKeyAlgorithms ssh-ed25519
    StrictHostKeyChecking yes
    UpdateHostKeys no
    VerifyHostKeyDNS no
    UserKnownHostsFile ~/.ssh/known_hosts
    GlobalKnownHostsFile /dev/null
    ProxyCommand none
    ProxyJump none
    ControlMaster no
    ControlPath none
```

```sh
sudo python3 scripts/frontend-autoregister.py \
  --only-node "$APPROVED_NODE" --approved-record "$APPROVAL_FILE"
```

The initial pending report records `local_verified: true`, `tailscale: "pending"` and `verified: false`. After approval, the pinned SSH handshake and local readiness report allow reconciliation before the node refreshes its report. An approved node can refresh it on reboot or by running the firstboot service. If a node is already enrolled when its device is deauthorized, withdraw and drain that host through normal OpenNebula operations. Revoke the reusable key to retire the stick and deauthorize each unwanted device independently.

The older per-host and Ventoy renderers remain legacy paths. The confirmed-install route is a fresh Ubuntu 26.04 native LXC install. Existing KVM nodes stay on their current driver.

## Disposable proof

The operator downloads the CI artifact directly to the disposable VM platform and verifies the archive and ISO hashes. Use the same image and reusable seed in both fresh VMs. Keep ISO and seed media read-only during runtime. Preserve both console fingerprints and distinct stable device IDs in the private proof receipt.

| Case | Required result |
| --- | --- |
| Boot both disposable PCs | Distinct devices and console keys, both waiting for approval. Both refuse frontend enrollment. |
| Probe a pending device from the frontend | The recorded tailnet address cannot complete pinned SSH while approval is pending. Exercise the connection separately from checking whether an approval record exists. |
| Approve one and deny the other | Only the approved, fingerprint-matched device can register in a dedicated native LXC cluster. |
| Use the wrong console fingerprint | Refusal before SSH login or OpenNebula writes. |
| Change the effective native SSH settings in the disposable frontend context | Conflicting destination, proxy, host-key enforcement or mux settings refuse even when the independent pinned probe succeeds. Restore the scoped settings and verify native monitoring uses the approved address. |
| Reboot while waiting for approval | The same device and host key resume from the installed system. Check that a prior readiness report cannot admit a rebooted node until the new boot has an active LXCFS service and readable FUSE mount. |
| Revoke the reusable key and deauthorize the device | A fresh join with the revoked key fails. Record elapsed time from deauthorization to the frontend's first failed pinned SSH probe and verify reconciliation refuses with the prior approval record still present. |
| Decline the disk | Local installer holds. Compare the powered-off disposable disks and retain the console refusal. |

Also prove the default boot path and a blank private partition refusal. The optional [disk-equality test utility](../scripts/prove-disk-equality.py) compares guest-visible sectors and virtual size of trusted, powered-off disposable disk images. A matching result establishes endpoint equality.

If the pending device is reachable or the deauthorized device remains reachable, stop the pilot and return the evidence to the approver before using the media.

For the accepted node, retain signed package and LXCFS readback, both native LXC driver fields and OpenNebula monitor state ON. Run the separate unprivileged container and trusted build checks under their existing approvals. Retain the artifact digest, redacted matrix, boot modes and teardown. Keep the prior verified artifact as rollback until this candidate passes.
