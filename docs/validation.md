# Validation and acceptance checklist

Run tests on a disposable VM before producing media for real hardware. Capture outputs in `build/` only; commit redacted conclusions to `docs/deployment-status.md`.

## Repo checks

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
bash -n scripts/*.sh
```

CI performs these non-destructive checks. They do not prove that the remastered ISO boots.

## Image tests

- Download Ubuntu 26.10 Server ISO, verify checksum.
- Render a test profile with a fake SSH key, crypt hash and disposable disk serial.
- Run the ISO builder. Inspect `/autoinstall.yaml` and `/boot/grub/grub.cfg` with xorriso.
- Boot a QEMU VM, with a **separate disposable disk whose serial exactly matches the test profile**. Observe full installation to the first boot and KVM/libvirt readiness. Use UEFI with OVMF; test legacy BIOS as applicable.
- Confirm a wrong disk serial causes safe failure, and malformed profiles are rejected by renderer.
- Confirm correct guest access and that the built image cannot start modifying another disk during normal testing.

## Per real host read-only checks

```bash
bash scripts/preflight.sh
sudo bash scripts/verify-node.sh
```

After deployment, verify actual kernel via `uname -r` (7.3 family), `timedatectl`, SSH key auth, service status, `virsh -c qemu:///system list --all`, `/dev/kvm` and `tailscale status`. Confirm data disks remain intact. Check logs: `journalctl -u mynebula` if present and `/var/log/cloud-init-output.log` after redacting possible keys.

## Hardware acceptance

- BIOS VT-d enabled and kernel IOMMU groups exist, with no unwanted shared groups for planned GPUs.
- Dedicated management link survives a reboot, if approved. Firmware/console recovery tested.
- NIC link speed and RDMA mode/driver verified on real hardware, without assuming RDMA works solely because packages are installed.
- Optional single GPU can be passed to a disposable VM and returned to the host; only after approved binding.
- Record idle wall-power and CPU package C-state before NIC addition, after boot and after pass-through changes.

## OpenNebula gate

One host successfully registered and `ON` in OpenNebula 7.4, with a guest VM launched, after separate host-package compatibility validation. This is explicitly out of scope for initial OS image completion.

Agent must validate non-root libvirt access separately for the oneadmin service identity, once created. On 26.10, polkit may deny socket access even if the user belongs to a libvirt group.

## Offline disposable disk equality receipt

For #9 refusal/default-boot checks, power off the disposable VM, retain a separate pre-boot baseline and compare two trusted standalone local image files:

```sh
python3 scripts/prove-disk-equality.py --before-format raw --after-format qcow2 baseline.raw result.qcow2
```

Use the actual formats (raw or qcow2). Never supply live devices, mounted images, shared/running disks or untrusted images. Export/flatten disposable overlays separately if needed, preserving the baseline. Do not alter production disks. The receipt means equal guest-visible sectors and equal virtual size at the two observed endpoints, not that no transient writes occurred, nor that the correct boot path was exercised. Retain the approved artifact digest, fixture identities and console evidence independently. QEMU errors, unequal size/content, backing files and same-inode comparisons fail without a success receipt.

Decision: use the existing proof operator's native qemu-img compare and JSON info (GPLv2 QEMU; upstream stable 11.1.4 released 28 Nov 2026; distro-maintained 8.2.2 on Ubuntu 24.04, 10.2.1 on 26.04). qemu-utils amd64 is approximately 2.17 MB/11 MB installed on 24.04, 2.31 MB/12.6 MB on 26.04, plus shared libraries; CI only, no new installer dependency. Native strict compare also rejects allocation differences, so explicitly compare virtual size and then normal guest-sector equality. Raw SHA-256/cmp cannot compare different image formats; virt-diff ignores boot sectors and unused sectors, and adds a guestfs appliance. Keep native QEMU and standard-library glue. [CLI contract](https://www.qemu.org/docs/master/tools/qemu-img.html) · [24.04 manpage](https://manpages.ubuntu.com/manpages/noble/man1/qemu-img.1.html) · [source and license](https://gitlab.com/qemu-project/qemu) · [releases](https://www.qemu.org/download/) · [24.04 package](https://packages.ubuntu.com/noble-updates/qemu-utils) · [26.04 package](https://packages.ubuntu.com/resolute-updates/qemu-utils) · [native tests](https://github.com/qemu/qemu/blob/master/docs/devel/testing/main.rst) · [virt-diff limitations](https://libguestfs.org/virt-diff.1.html).

Refinement: require whole 512-byte sectors and exact raw file length, and reject external QCOW2 data files even when their contents match. QEMU's existing JSON ImageInfo contract identifies `data-file` and `data-file-raw` (since 4.0); use that rather than a custom QCOW2 parser or libguestfs appliance. Real fixture tests exercise native `qemu-img create -o data_file=...,data_file_raw=on` and compare, including a matching external-data image that must be refused. [QAPI contract](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html) · [native CLI](https://www.qemu.org/docs/master/tools/qemu-img.html) · [upstream block tests](https://github.com/qemu/qemu/blob/master/docs/devel/testing/main.rst). Ubuntu 24.04/26.04 provide qemu-utils 8.2.2/10.2.1; upstream 11.1.4 is current stable as of 4 December 2026. No dependency changes. These checks still require trusted offline fixtures; they do not establish zero transient writes.
