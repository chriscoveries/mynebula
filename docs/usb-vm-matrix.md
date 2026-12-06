# Disposable VM matrix for the USB installer

How the installer artifact is qualified on disposable OpenNebula VMs before any physical media is written. This is the process used on 6 Dec 2026 for candidates 0336ae4 and 7abf151. It found two default-boot defects (BIOS and UEFI) that hosted CI had missed.

Placeholders: `FRONTEND` is the OpenNebula front end, `KVM_HOST` the KVM host that runs the disposable VMs, `ART_ID` the CI artifact ID. Keep real addresses, keys, serials and screenshots in the private operator receipt, never in this repository.

## Rules

- **Hosts are runners only.** The VMs are disposable guests, and nothing runs on a serving host except the console helpers below.
- **The artifact goes straight from CI to the VM platform.** Never route it through a workstation or seat host. Verify the ZIP and ISO SHA-256 against the CI run before using it.
- **No physical media write** until the matrix passes and the owner authorizes that exact artifact.
- **Tailnet rows need the tailnet admin** (device approval, a test key, approve/deny/deauthorize/revoke). Prepare everything else first, then send one batched request.

## 1. Media

The ISO carries an empty FAT partition labelled `MYNEBCFG` (partition 3). Build two media images on the front end:

| Image | Contents | Used for |
|---|---|---|
| seeded | ISO copy with `private.json` written into partition 3 (admin and front-end public keys only for local rows; no Tailscale key) | confirm-install, declined, wrong phrase, default boot |
| blank | the pristine ISO as a disk | blank-seed refusal |

Use [`scripts/matrix-seed-media.sh`](../scripts/matrix-seed-media.sh). It never modifies the pristine ISO; it works on a copy through a partition-scanned loop device.

**Gotcha:** wait for `udevadm settle` and for `${LOOP}p3` to appear before `blkid` or `mount`, or the script races and exits silently under `set -e`.

Register both copies as non-persistent OS-type images with `DEV_PREFIX="sd"`, so they attach like a USB disk. CDROM-type images don't expose the GPT partitions, so the seed can't be seen. Make the files readable by `oneadmin` before `oneimage create`.

## 2. VMs

One UEFI VM (OVMF, q35) and one BIOS VM (SeaBIOS, q35):

```
DISK=[ TYPE="fs", SIZE="20480", FORMAT="raw", DEV_PREFIX="vd", SERIAL="MXTEST<A|B><short-sha>" ]
DISK=[ IMAGE_ID="<seeded>", DEV_PREFIX="sd" ]
OS=[ MACHINE="q35", BOOT="disk1,disk0" ]     # media first, like a stick in the boot order
```

- **Give the target a `SERIAL`.** The installer refuses a disk without a udev `ID_SERIAL`, and the ERASE phrase uses that serial.
- **Boot media first.** With `disk0,disk1` and an empty target disk, SeaBIOS stops at "No bootable device" and never tries the media.
- **Read-only media is required** to qualify the media part of the proof, as [installer.md](installer.md#disposable-proof) states. Check that the deployed libvirt XML has `<readonly/>` on the media disk before running the rows. In the 6 Dec runs, `READONLY="yes"` on the media DISK did **not** reach the libvirt XML. Hashing the VM's non-persistent clone (`datastores/<system>/<vm>/disk.1`) before and after showed equality for those runs only. That is a recorded limitation, not a read-only proof.
- **Re-run `onevm updateconf <vm>` with `OS=[BOOT=...]` after any disk detach/attach.** A swapped disk loses its boot order: the new disk attaches on the SCSI bus with no `<boot order>`, and the firmware boots the installed disk instead of the media.

## 3. Driving the console

As `oneadmin` from the front end, through `KVM_HOST`, using [`scripts/matrix-console.sh`](../scripts/matrix-console.sh). The script refuses VM IDs outside the matrix list.

- `matrix-console.sh shot <vm> out.png` captures `virsh screenshot`.
- `matrix-console.sh keys <vm> KEY_DOWN KEY_ENTER` sends keys; `KEY_LEFTSHIFT+KEY_E` is a chord.
- `matrix-console.sh type <vm> "ERASE MXTESTA0336"` turns text into key events.
  - It preserves spaces. An early version dropped them, typed `ERASEMXTESTA0336`, and so accidentally exercised the wrong-phrase row.
- Wait for each screen before sending keys. GRUB needs about 10 s; the live installer needs about 100 s to reach the disk prompt.
- Typing in the GRUB menu: `e` opens the entry editor and `c` the console. Press `c` first, or your text starts an edit.
- GRUB console probes that diagnosed the defects: `ls`, `search --no-floppy --file /boot/grub/grubenv`, `insmod part_gpt`, `configfile`.

## 4. Rows

For every disk-safety row: power off, `sha256sum` the target disk and the media clone on `KVM_HOST`, run the row, power off with the installer's own `POWER OFF`, and hash again. Equal hashes are the proof. An all-zero target can also be shown with `cmp disk.0 /dev/zero` (EOF at the full size).

| Row | Expected |
|---|---|
| Blank disk, default entry | Menu stays open; nothing boots or installs |
| Install entry → `1` → exact `ERASE <serial>` (UEFI and BIOS) | Unattended install completes, then reboot |
| Wrong ERASE phrase | "installation stopped… Type POWER OFF"; target and media unchanged |
| Enter alone at the disk prompt (installed disk) | Same stop; installed disk byte-identical |
| Blank seed media, install entry | Stops **before** any disk prompt; disk and media unchanged |
| Default boot, installed disk, media first, **no keys** | GRUB counts down and boots the installed system on both firmwares |
| Firstboot readback (SSH through the KVM host's NAT, with the seeded admin key) | Distinct hostname and ed25519 key per VM; the tty1 banner fingerprint equals the sshd key; `lxcfs` active; `fuse.lxcfs` mounted; cgroup2; `opennebula-node-lxc` installed; all unchanged after reboot |
| Tailnet rows (pending unreachable, approve/deny, wrong fingerprint, SSH policy and monitor wrong-key, revoke, timed deauthorize) | See [installer.md](installer.md#disposable-proof); needs the tailnet admin |

Without a Tailscale key, `mynebula-firstboot` exits 1 ("tailnet device is unavailable") and `verify-node --pending` writes no report. That is expected, and it doesn't stand in for the pending-device rows.

Record the Secure Boot state. Stock OVMF in this setup is non-secure (`secure='no'`; mokutil reports no Secure Boot support), so Secure Boot is not covered.

## 5. Defects this matrix found (fixed in 7abf151)

- **BIOS:** the media's "Boot existing disk" searched for `grubenv` before loading `part_gpt`/`ext2`, so it could never find an installed disk.
- **UEFI:** chainloading the installed `shimx64.efi` from the media GRUB failed ("Failed to find fs: Unsupported", `start_image() returned Unsupported`). The fix uses `configfile` on the installed ESP's `/EFI/ubuntu/grub.cfg` stub.

Both now need a CI assertion: **default boot to an installed disk, on each firmware.**

## 6. Teardown

Delete the matrix VMs and the seeded and blank images (seeded images hold keys once a Tailscale key is added), plus any host, cluster, SSH block or pin created for tailnet rows. Ask the tailnet admin to remove the test devices. Bring back only hashes and screenshots, to the private receipt.

## Ventoy/YUMI sticks (open)

Adding the ISO to an existing Ventoy-based stick, with `ventoy.json` setting `VTOY_MENU_TIMEOUT` 10 and `VTOY_DEFAULT_IMAGE`, avoids wiping the stick. It is unqualified, because the seed partition inside the ISO may not be visible when Ventoy maps the file. Qualify it with a file-backed Ventoy disk image in the same matrix before relying on it.

## Actor prompt

> Qualify mynebula artifact `<head>` (CI run `<run>`, artifact `<id>`, ZIP and ISO SHA-256 given) on disposable VMs only, following docs/usb-vm-matrix.md.
> - Download it straight to the front end and verify both hashes.
> - Build seeded and blank media, then create one UEFI and one BIOS VM with serial-bearing target disks and media first.
> - Run the local rows in order: confirm-install, wrong phrase, declined, blank seed, timer-only default boot, firstboot readback. Hash disks before and after each safety row.
> - Write a private receipt with screenshots and hashes. Return one PASS/FAIL table to the requester.
> - Stop and report, without working around it, if console key injection or any step is refused.
> - Don't write physical media. Don't touch serving VMs. Don't put addresses or keys in the repository.
