# Safety and security policy

## Most important: physical disk destruction

The universal image defaults to booting an existing Ubuntu installation. Its install entry starts Subiquity with `autoinstall`, and MyNebula requires an exact local disk identity and a typed `ERASE <serial>` on the local console before enabling storage changes. The console displays the model, size, serial and path of the matched disk before the operator selects and confirms it. An empty, missing or ambiguous private volume refuses before storage selection. No automated agent may run the image against real disks without explicit approval.

## Credential handling

- Git: public docs and generic scripts only. Never commit a password, private key, Tailscale auth key, full rendered ISO/config or backups that contain them.
- Seed the private FAT volume after verifying the universal ISO. Store the reusable tagged auth key with preapproval disabled and the optional Wi-Fi passphrase there. Runtime mounts the volume read-only. Keep custody of the stick and revoke its reusable key if lost.
- Firstboot reads the auth key from a root-only file in `/run` and removes that installed-system copy after the join attempt. The persistent Netplan configuration is mode 0600.
- Tailnet device approval is independent of disk confirmation. Enter the ED25519 fingerprint from the local console in a root-owned approval record. The frontend verifies the current peer and route, then uses a strict pinned SSH handshake to the approved tailnet address. Keep the operator approval records under root custody on the frontend.
- Restrict SSH to keys. Keep emergency console access and a local recovery password.
- Keep a known working management network and out-of-band path for NIC bridge, firewall, firmware and VFIO work.
- Audit cloud-init logs for accidental credentials before collecting reports; avoid pasting unredacted outputs.

## Dependency and update policy

Official Ubuntu ISO with checksum verification, normal signed Ubuntu repositories and official Tailscale signed repository. Any unsupported OpenNebula host packages, external DKMS drivers or firmware changes require separate testing and explicit approval.

The universal image limits unattended upgrades to the Ubuntu security origin, excludes kernel and hypervisor packages, and disables automatic reboot. The needrestart policy lists services for a planned restart. Run the node verifier after a reboot.
