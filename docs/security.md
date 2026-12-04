# Safety and security policy

## Most important: physical disk destruction

The universal image defaults to booting an existing Ubuntu installation. Its install entry starts Subiquity with `autoinstall`, and MyNebula requires an exact `disk_serial` in the private file and a typed `ERASE <serial>` on the local console before enabling storage changes. The console displays the model, size, serial and path of the matched disk before the operator selects and confirms it. An empty, missing or already marked private volume refuses before storage selection. No automated agent may run the image against real disks without explicit approval.

## Credential handling

- Git: public docs and generic scripts only. Never commit a password, private key, Tailscale auth key, full rendered ISO/config or backups that contain them.
- Populate the writable FAT partition after verifying and writing the universal ISO. Keep the one-use tagged Tailscale key and optional Wi-Fi passphrase in its private file. The universal image, generated autoinstall document and build artifact contain neither credential.
- The node reads the key from a root-only file in `/run`. After a verified tagged join, it overwrites and removes the private file on the matched volume. Flash wear leveling can retain old blocks. Keep custody of the stick and use a one-use key. The installed node keeps its mode 0600 Netplan configuration for later Wi-Fi connections.
- Restrict SSH to keys. Keep emergency console access and a local recovery password.
- Keep a known working management network and out-of-band path for NIC bridge, firewall, firmware and VFIO work.
- Audit cloud-init logs for accidental credentials before collecting reports; avoid pasting unredacted outputs.

## Dependency and update policy

Official Ubuntu ISO with checksum verification, normal signed Ubuntu repositories and official Tailscale signed repository. Any unsupported OpenNebula host packages, external DKMS drivers or firmware changes require separate testing and explicit approval.

The universal image limits unattended upgrades to the Ubuntu security origin, excludes kernel and hypervisor packages, and disables automatic reboot. The needrestart policy lists services for a planned restart. Run the node verifier after a reboot.
