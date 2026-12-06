import base64
import importlib.util
import json
import os
from contextlib import nullcontext
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render-autoinstall.py"
# RFC 8032 public test vector, in the SSH wire format; no private key.
PUBLIC_KEY = "ssh-ed25519 " + base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
    + bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
).decode("ascii")


def load_render():
    spec = importlib.util.spec_from_file_location("mynebula_render", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_media():
    spec = importlib.util.spec_from_file_location("mynebula_media", ROOT / "scripts/installer-media.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.module = load_render()
        self.key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA test@example"
        self.password_hash = "$6$saltsalt$" + "a" * 85

    def test_discovery_workflow_parses_and_fingerprint_gate_fails_closed(self):
        # Parse the actual workflow, not a copied shell fragment. A malformed
        # workflow can prevent the VM job from ever reaching its first step.
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/universal-installer.yml").read_text())
        steps = workflow["jobs"]["build"]["steps"]
        for name in ("Require fresh SSH host keys across independent boots",
                     "Preserve failed discovery VM screen"):
            self.assertEqual(sum(step.get("name") == name for step in steps), 1)
        gate = next(step for step in steps
                    if step.get("name") == "Require fresh SSH host keys across independent boots")
        self.assertEqual(gate["shell"], "bash")
        script = gate["run"]
        subprocess.run(["bash", "-n", "-c", script], check=True, timeout=10)
        # Execute only the fingerprint gate on synthetic receipts, never the
        # workflow's installer, VM, or privileged steps.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / f"discovery-host-keys-{mode}.txt"
                     for mode in ("bios", "uefi", "uefi-secure")]
            keys = [f"SHA256:{letter * 43}\n" for letter in "ABCDEFGHI"]
            env = {**os.environ, "RUNNER_TEMP": directory,
                   "GITHUB_STEP_SUMMARY": str(root / "summary")}
            for case in ("valid", "duplicate", "malformed", "missing", "extra"):
                with self.subTest(case=case):
                    for i, path in enumerate(paths):
                        path.write_text("".join(keys[i * 3:i * 3 + 3]))
                    if case == "duplicate":
                        paths[-1].write_text("".join([keys[0], *keys[7:]]))
                    elif case == "malformed":
                        paths[-1].write_text("invalid\n" + "".join(keys[7:]))
                    elif case == "missing":
                        paths[-1].unlink()
                    elif case == "extra":
                        with paths[-1].open("a") as receipt:
                            receipt.write(keys[0])
                    result = subprocess.run(
                        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                        env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode == 0, case == "valid",
                                     result.stdout + result.stderr)

    def test_disk_specific_config_and_base_packages(self):
        obj = self.module.make_config("hypervisor-1", "DISK_1234", self.key, self.password_hash)
        data = obj["autoinstall"]
        self.assertEqual(data["storage"]["layout"]["match"]["serial"], "DISK_1234")
        self.assertEqual(data["storage"]["layout"]["name"], "direct")
        self.assertFalse(data["ssh"]["allow-pw"])
        self.assertEqual(data["storage"]["swap"]["size"], 0)
        packages = data["user-data"]["packages"]
        self.assertIn("libvirt-daemon-system", packages)
        self.assertIn("rdma-core", packages)
        self.assertNotIn("opennebula-node-kvm", packages)
        self.assertIn("mynebula-firstboot.sh", data["user-data"]["write_files"][0]["path"])

    def test_reject_glob_disk(self):
        for serial in ("*", "NVMe*", "a?b", "../../sda"):
            with self.subTest(serial=serial):
                with self.assertRaises(ValueError):
                    self.module.make_config("hypervisor-1", serial, self.key, self.password_hash)

    def test_universal_seed_is_secret_free_and_has_no_initial_disk_target(self):
        config = self.module.universal_config()["autoinstall"]
        self.assertEqual(config["storage"]["layout"]["match"], {"path": "/dev/mynebula-invalid"})
        self.assertEqual(config["early-commands"], [
            ["python3", "/cdrom/mynebula/installer-media.py", "prepare"]
        ])
        self.assertNotIn("user-data", config)
        self.assertNotIn("authorized-keys", config["ssh"])
        self.assertFalse(config["ssh"]["allow-pw"])
        self.assertIn("python3 /cdrom/mynebula/installer-media.py mark-installed", config["late-commands"])
        commands = config["late-commands"]
        verify = commands.index("bash /cdrom/mynebula/verify-installer-units.sh /target")
        self.assertLess(commands.index("systemctl --root=/target enable mynebula-firstboot.service"), verify)
        self.assertLess(verify, commands.index("python3 /cdrom/mynebula/installer-media.py mark-installed"))
        self.assertTrue(any("90-mynebula-admin" in command and "0440" in command for command in commands))

    def test_install_target_requires_exact_serial_and_no_size_fallback(self):
        media = load_media()
        def disk(name, size, **overrides):
            return dict(path="/dev/" + name, kname=name, type="disk",
                        ro=False, rm=False, tran="sata", size=size,
                        mountpoints=[None]) | overrides

        small = disk("fixture_disk_a", 100)
        large = disk("fixture_disk_b", 200)
        private = "/dev/fixture_usb1"
        live = "/dev/fixture_usb2"
        identities = {
            small["path"]: {"ID_SERIAL": "APPROVED_123"},
            large["path"]: {"ID_SERIAL": "UNAPPROVED_456"},
        }
        with patch.object(media, "properties", side_effect=identities.__getitem__) as probe:
            for serial in (None, "", "*", "APPROVED_*", 123):
                with self.subTest(serial=serial), self.assertRaisesRegex(ValueError, "approved exact"):
                    media.install_target([small, large], private, serial, live)
            probe.assert_not_called()
            self.assertEqual(
                media.install_target([small, large], private, "APPROVED_123", live),
                {"path": small["path"], "serial": "APPROVED_123"},
            )
            with self.assertRaisesRegex(ValueError, "no eligible disk"):
                media.install_target([small, large], private, "MISSING_123", live)
            identities[large["path"]]["ID_SERIAL"] = "APPROVED_123"
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                media.install_target([small, large], private, "APPROVED_123", live)

    def test_install_target_excludes_protected_devices_even_with_approved_serial(self):
        media = load_media()
        row = dict(path="/dev/fixture_disk", kname="fixture_disk", type="disk",
                   ro=False, rm=False, tran="sata", size=100, mountpoints=[None])
        private = "/dev/fixture_usb1"
        live = "/dev/fixture_usb2"
        for override in (
            {"ro": True}, {"rm": True}, {"tran": "usb"}, {"size": 0},
            {"children": [{"path": private, "mountpoints": [None]}]},
            {"children": [{"path": live, "mountpoints": [None]}]},
            {"children": [{"path": "/dev/fixture_part", "mountpoints": ["/mnt/data"]}]},
        ):
            with self.subTest(override=override), patch.object(
                media, "properties", return_value={"ID_SERIAL": "APPROVED_123"}
            ), self.assertRaises(ValueError):
                media.install_target([row | override], private, "APPROVED_123", live)

    def test_private_seed_validation_is_shared_before_install_and_firstboot(self):
        media = load_media()
        seed = {
            "admin_public_key": PUBLIC_KEY,
            "frontend_oneadmin_public_key": PUBLIC_KEY,
            "disk_serial": "APPROVED_123",
        }
        valid = seed | {
            "tailscale_auth_key": "tskey-auth-fixture",
            "wifi": {"ssid": "Fixture", "psk": "fixture-password"},
        }
        for value in (seed, valid):
            with patch.object(media, "seed_file", return_value=json.dumps(value).encode()):
                self.assertEqual(media.read_seed(Path("unused"))[0], value)
        for update in (
            {"tailscale_auth_key": 123},
            {"tailscale_auth_key": "secret-invalid-fixture"},
            {"wifi": {"ssid": "Fixture", "psk": "short"}},
            {"wifi": {"ssid": "", "psk": "fixture-password"}},
            {"wifi": {"ssid": "\ud800", "psk": "fixture-password"}},
            {"wifi": {"ssid": "Fixture", "psk": "fixture-password", "extra": True}},
        ):
            with self.subTest(update=update), patch.object(
                media, "seed_file", return_value=json.dumps(seed | update).encode()
            ), self.assertRaises(ValueError) as error:
                media.read_seed(Path("unused"))
            self.assertNotIn("secret-invalid-fixture", str(error.exception))

    def test_public_key_validation_uses_native_parser(self):
        media = load_media()
        self.assertEqual(media.public_key(PUBLIC_KEY), PUBLIC_KEY)
        for malformed in (
            "ssh-ed25519 AAAA",
            "ssh-rsa " + PUBLIC_KEY.split()[1],
            PUBLIC_KEY + " comment",
        ):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                media.public_key(malformed)
        with patch.object(media.subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh-keygen", 5)):
            with self.assertRaisesRegex(ValueError, "validation timed out"):
                media.public_key(PUBLIC_KEY)

    def test_duplicate_private_seed_fields_are_refused_at_any_depth(self):
        media = load_media()
        for raw in (
            b'{"disk_serial":"APPROVED_123","disk_serial":"OTHER_456"}',
            b'{"wifi":{"ssid":"one","ssid":"two"}}',
        ):
            with patch.object(media, "seed_file", return_value=raw):
                with self.assertRaisesRegex(ValueError, "duplicate private.json field"):
                    media.read_seed(Path("unused"))

    def test_invalid_seed_or_missing_wifi_device_stops_before_disk_probe(self):
        media = load_media()
        seed = {
            "admin_public_key": PUBLIC_KEY,
            "frontend_oneadmin_public_key": PUBLIC_KEY,
            "disk_serial": "APPROVED_123",
            "wifi": {"ssid": "Fixture", "psk": "fixture-password"},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for value in (seed, seed | {"tailscale_auth_key": "invalid"},
                          seed | {"admin_public_key": "ssh-ed25519 AAAA"},
                          seed | {"frontend_oneadmin_public_key": "ssh-ed25519 AAAA"}):
                with patch.object(media, "secret_device", return_value="/dev/fixture"), patch.object(
                    media, "mounted", return_value=nullcontext(root)
                ), patch.object(
                    media, "seed_file", return_value=json.dumps(value).encode()
                ), patch.object(
                    media, "network_devices", return_value=(["eth0"], [])
                ), patch.object(media, "run") as run, patch.object(media, "write") as write:
                    with self.assertRaises(ValueError):
                        media.prepare(root / "autoinstall.yaml")
                    run.assert_not_called()
                    write.assert_not_called()

    def test_discovery_seed_cannot_authorize_installation(self):
        media = load_media()
        seed = {"admin_public_key": PUBLIC_KEY, "discovery_only": True}
        with patch.object(media, "seed_file", return_value=json.dumps(seed).encode()):
            self.assertEqual(media.read_seed(Path("unused"))[0], seed)
        for extra in ({"disk_serial": "APPROVED_123"},
                      {"tailscale_auth_key": "tskey-auth-fixture"},
                      {"frontend_oneadmin_public_key": PUBLIC_KEY},
                      {"wifi": {"ssid": "Fixture", "psk": "fixture-password"}},
                      {"discovery_only": "true"}):
            with self.subTest(extra=extra), patch.object(
                media, "seed_file", return_value=json.dumps(seed | extra).encode()
            ), self.assertRaises(ValueError):
                media.read_seed(Path("unused"))

    def test_discovery_never_selects_or_renders_install_disk(self):
        media = load_media()
        seed = {"admin_public_key": PUBLIC_KEY, "discovery_only": True}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "autoinstall.yaml"
            with patch.object(media, "secret_device", return_value="/dev/fixture"), patch.object(
                media, "mounted", return_value=nullcontext(root)
            ), patch.object(media, "read_seed", return_value=(seed, "fixture")), patch.object(
                media, "network_devices", return_value=(["eth0"], [])
            ), patch.object(media, "live_discovery") as discovery, patch.object(
                media, "install_target"
            ) as select, patch.object(media, "run") as run, patch.object(media, "write") as write:
                with self.assertRaisesRegex(ValueError, "cannot resume"):
                    media.prepare(target)
                discovery.assert_called_once_with(PUBLIC_KEY, ["eth0"])
                select.assert_not_called()
                run.assert_not_called()
                write.assert_not_called()
                with self.assertRaisesRegex(ValueError, "cannot provision"):
                    media.stage()
                write.assert_not_called()

    def test_live_wired_dhcp_is_runtime_only_and_covers_all_detected_ports(self):
        media = load_media()
        with patch.object(media, "write") as write, patch.object(media, "run") as run:
            with self.assertRaises(ValueError):
                media.live_wired_dhcp([])
            write.assert_not_called()
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError, "unsupported wired"):
                media.live_wired_dhcp(["en*"])
            write.assert_not_called()
            run.assert_not_called()
            media.live_wired_dhcp(["eno1", "enp2s0"])
            path, raw = write.call_args.args
            self.assertEqual(path, Path("/run/netplan/99-mynebula-live.yaml"))
            config = json.loads(raw)["network"]
            self.assertEqual(config["version"], 2)
            self.assertEqual(config["ethernets"], {
                "00-mynebula-eno1": {"dhcp4": True, "optional": True,
                                     "dhcp4-overrides": {"route-metric": 100},
                                     "renderer": "networkd", "match": {"name": "eno1"}},
                "00-mynebula-enp2s0": {"dhcp4": True, "optional": True,
                                       "dhcp4-overrides": {"route-metric": 101},
                                       "renderer": "networkd", "match": {"name": "enp2s0"}},
            })
            run.assert_called_once_with("netplan", "apply")

    @unittest.skipUnless(os.environ.get("MYNEBULA_NATIVE_NETPLAN") == "1",
                         "native Netplan fixture enabled explicitly in CI")
    def test_native_live_dhcp_generation(self):
        # Netplan 1.2 separates backend compilation from systemd unit
        # generation. Follow upstream tests and exercise both in a temp root.
        compiler = Path("/usr/libexec/netplan/configure")
        generator = Path("/usr/lib/systemd/system-generators/netplan")
        self.assertTrue(compiler.is_file(), "Netplan 1.2 compiler required")
        self.assertTrue(generator.is_file(), "Netplan systemd generator required")
        # Use a real container interface for the positive wait-online control:
        # Netplan's generator deliberately ignores nonexistent physical links.
        self.assertTrue(Path("/sys/class/net/eth0").exists(), "CI eth0 required")
        media = load_media()
        for fallback in (False, True):
            with self.subTest(cloud_init_fallback=fallback), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                real_write = media.write
                if fallback:
                    real_write(root / "etc/netplan/50-cloud-init.yaml", json.dumps({
                        "network": {"version": 2, "ethernets": {
                            "eno1": {"dhcp4": True, "optional": True,
                                     "match": {"macaddress": "02:00:00:00:00:01"},
                                     "set-name": "eno1"},
                            "fallback-ethernet": {"dhcp4": True, "optional": True,
                                                  "match": {"name": "eth0"},
                                                  "dhcp4-overrides": {"route-metric": 900}}
                        }}
                    }) + "\n")
                with patch.object(media, "write", side_effect=lambda path, data:
                                  real_write(root / path.relative_to("/"), data)), patch.object(
                    media, "run"
                ) as run:
                    media.live_wired_dhcp(["eth0", "eno1"])
                    run.assert_called_once_with("netplan", "apply")
                subprocess.run([str(compiler), "--root-dir", str(root)],
                               check=True, timeout=30)
                output = root / "run/systemd/network"
                files = {path.name: path.read_text() for path in output.glob("*.network")}
                expected = {"10-netplan-00-mynebula-eth0.network",
                            "10-netplan-00-mynebula-eno1.network"}
                if fallback:
                    expected |= {"10-netplan-eno1.network", "10-netplan-fallback-ethernet.network"}
                self.assertEqual(set(files), expected)
                for name, metric in (("eth0", 100), ("eno1", 101)):
                    rendered = files[f"10-netplan-00-mynebula-{name}.network"]
                    self.assertIn(f"Name={name}\n", rendered)
                    self.assertIn("DHCP=ipv4\n", rendered)
                    self.assertIn(f"RouteMetric={metric}\n", rendered)
                    self.assertNotIn("02:00:00:00:00:01", rendered)
                if fallback:
                    self.assertIn("02:00:00:00:00:01", files["10-netplan-eno1.network"])
                    self.assertIn("RouteMetric=900\n", files["10-netplan-fallback-ethernet.network"])
                    self.assertLess("10-netplan-00-mynebula-eth0.network",
                                    "10-netplan-fallback-ethernet.network")
                    self.assertLess("10-netplan-00-mynebula-eno1.network",
                                    "10-netplan-eno1.network")

                # In 1.2, optional links are excluded from the generated
                # wait-online unit; RequiredForOnline=no is no longer emitted.
                # Prove both the all-optional case and a required-link control.
                for required in (False, True):
                    if required:
                        fragment = root / "run/netplan/99-mynebula-live.yaml"
                        config = json.loads(fragment.read_text())
                        config["network"]["ethernets"]["00-mynebula-eth0"]["optional"] = False
                        real_write(fragment, json.dumps(config) + "\n")
                    dirs = [root / f"generated-{required}" / phase
                            for phase in ("normal", "early", "late")]
                    for path in dirs:
                        path.mkdir(parents=True)
                    subprocess.run([str(generator), "--root-dir", str(root),
                                    *(str(path) for path in dirs)],
                                   env={**os.environ, "NETPLAN_PARSER_IGNORE_ERRORS": "0"},
                                   check=True, timeout=30)
                    normal, _, late = dirs
                    service = "systemd-networkd-wait-online.service"
                    override = (late / f"{service}.d/10-netplan.conf").read_text()
                    enabled = normal / "network-online.target.wants" / service
                    self.assertEqual(enabled.is_symlink(), required)
                    self.assertNotIn("-i eno1", override)
                    if required:
                        self.assertIn("-i eth0", override)
                    else:
                        self.assertNotIn("ExecStart=", override)

    @unittest.skipUnless(os.environ.get("MYNEBULA_NATIVE_SSH") == "1",
                         "native SSH fixture enabled explicitly in CI")
    def test_native_live_ssh_authentication(self):
        # Only the disposable, unprivileged-network CI container may run this.
        self.assertTrue(Path("/.dockerenv").is_file() and os.geteuid() == 0)
        media = load_media()
        # Match the actual ISO failure: ubuntu does not yet exist.
        self.assertNotEqual(subprocess.run(["id", "-u", "ubuntu"], capture_output=True).returncode, 0)
        media.ensure_live_user()
        status = subprocess.run(["passwd", "-S", "ubuntu"], check=True,
                                capture_output=True, text=True).stdout.split()
        self.assertEqual(status[1], "L")
        self.assertEqual(Path("/etc/sudoers.d/90-mynebula-live").stat().st_mode & 0o777, 0o440)
        subprocess.run(["runuser", "-u", "ubuntu", "--", "sudo", "-n", "true"],
                       check=True, timeout=10)
        uid = subprocess.check_output(["id", "-u", "ubuntu"])
        media.ensure_live_user()
        self.assertEqual(subprocess.check_output(["id", "-u", "ubuntu"]), uid)
        with tempfile.TemporaryDirectory(prefix="mynebula-ssh-", dir="/run") as directory:
            root = Path(directory)
            client, wrong = (root / name for name in ("client", "wrong"))
            for key in (client, wrong):
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                                "-f", str(key)], check=True, timeout=10)
            public = " ".join(client.with_suffix(".pub").read_text().split()[:2])
            with patch.object(media, "live_wired_dhcp"), patch.object(media, "run") as calls, \
                    patch.object(media, "write") as writes, \
                    patch.object(media.time, "sleep", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    media.live_discovery(public, ["eth0"])
            key_write, candidate_write, installed_write = writes.call_args_list
            key_path, key_text = key_write.args
            self.assertEqual(key_path, Path("/run/mynebula-live-authorized-keys"))
            self.assertEqual(key_write.kwargs, {"mode": 0o644})
            self.assertEqual(candidate_write.args[1], installed_write.args[1])
            config = root / "sshd_config"
            config.write_text(candidate_write.args[1])
            # Start cold: package installation may have made this empty directory.
            # Only the explicitly gated disposable container reaches this block.
            runtime = Path("/run/sshd")
            if runtime.exists():
                runtime.rmdir()
            self.assertFalse(runtime.exists())
            mkdir = calls.call_args_list[1].args
            self.assertEqual(mkdir, ("install", "-d", "-o", "root", "-g", "root", "-m", "0755", "/run/sshd"))
            subprocess.run(mkdir, check=True, timeout=10)
            self.assertTrue(runtime.is_dir())
            self.assertEqual(runtime.stat().st_uid, 0)
            self.assertEqual(runtime.stat().st_gid, 0)
            self.assertEqual(runtime.stat().st_mode & 0o777, 0o755)
            # Exercise the actual production command and default host key paths,
            # rather than injecting a fixture-only host key. Container only.
            host_keys = [Path(f"/etc/ssh/ssh_host_{kind}_key")
                         for kind in ("rsa", "ecdsa", "ed25519")]
            for key in host_keys:
                key.unlink(missing_ok=True)
                key.with_suffix(".pub").unlink(missing_ok=True)
            keygen = calls.call_args_list[2].args
            self.assertEqual(keygen, ("ssh-keygen", "-A"))
            subprocess.run(keygen, check=True, timeout=30)
            public_before = {key: key.with_suffix(".pub").read_bytes() for key in host_keys}
            for key in host_keys:
                self.assertTrue(key.is_file())
                self.assertEqual(key.stat().st_mode & 0o077, 0)
            subprocess.run(keygen, check=True, timeout=30)
            self.assertEqual(public_before, {key: key.with_suffix(".pub").read_bytes()
                                             for key in host_keys})
            host = host_keys[-1]
            subprocess.run(["/usr/sbin/sshd", "-t", "-f", str(config)],
                           check=True, timeout=10)
            self.assertFalse(key_path.exists(), "fixture must not overwrite a key")
            try:
                media.write(key_path, key_text, **key_write.kwargs)
                for socket_activated in (False, True):
                    with self.subTest(socket_activated=socket_activated):
                        port = str(22222 + int(socket_activated))  # private container loopback
                        # Distinct configured port proves the inherited listener is used.
                        configured_port = "22224" if socket_activated else port
                        options = ["/usr/sbin/sshd", "-f", str(config),
                                   "-o", "ListenAddress=127.0.0.1", "-p", configured_port,
                                   "-o", f"PidFile={root / 'pid'}"]
                        for key in host_keys:
                            options.extend(["-o", f"HostKey={key}"])
                        known = root / "known_hosts"
                        known.write_text(f"[127.0.0.1]:{port} " +
                                         host.with_suffix(".pub").read_text())
                        effective = subprocess.run(options + ["-T"], check=True,
                                                   capture_output=True, text=True, timeout=10).stdout
                        for directive in ("authenticationmethods publickey", "passwordauthentication no",
                                          "kbdinteractiveauthentication no", "permitrootlogin no",
                                          "pubkeyauthentication yes", "allowusers ubuntu",
                                          "disableforwarding yes", "strictmodes yes",
                                          f"authorizedkeysfile {key_path}"):
                            self.assertIn(directive, effective.splitlines())
                        log = root / f"sshd-{port}.log"
                        launch = options + ["-D", "-e"]
                        ready = "Server listening on"
                        if socket_activated:
                            # Inherited listener without a privileged systemd container.
                            launch = ["systemd-socket-activate", "-l", f"127.0.0.1:{port}"] + launch
                            ready = "Listening on"
                        with log.open("w") as stderr:
                            daemon = subprocess.Popen(launch, stderr=stderr)
                            try:
                                import time
                                deadline = time.monotonic() + 10
                                while ready not in log.read_text():
                                    if daemon.poll() is not None or time.monotonic() > deadline:
                                        self.fail(log.read_text())
                                    time.sleep(0.05)
                                def connect(user, identity, method="publickey"):
                                    return subprocess.run(
                                        ["ssh", "-F", "/dev/null", "-p", port, "-i", str(identity),
                                         "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                                         "-o", "IdentityAgent=none", "-o", "StrictHostKeyChecking=yes",
                                         "-o", f"UserKnownHostsFile={known}",
                                         "-o", "GlobalKnownHostsFile=/dev/null",
                                         "-o", f"PreferredAuthentications={method}",
                                         "-o", "ConnectTimeout=5", f"{user}@127.0.0.1", "id -un"],
                                        capture_output=True, text=True, timeout=15)
                                accepted = connect("ubuntu", client)
                                self.assertEqual(accepted.returncode, 0,
                                                 accepted.stderr + log.read_text())
                                self.assertEqual(accepted.stdout.strip(), "ubuntu")
                                # Exercise the exact VM proof against a real multi-key
                                # OpenSSH daemon before expensive ISO qualification.
                                vm_script = (ROOT / "scripts/test-discovery-vm.sh").read_text()
                                proof = vm_script.split("prove_host_keys() (", 1)[1].split(
                                    "# End host-key proof function.", 1)[0]
                                proof = "prove_host_keys() (" + proof
                                harness = r'''
work=$1
ssh_opts=(-F /dev/null -o UserKnownHostsFile="$work/known_hosts"
  -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=accept-new
  -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none)
prove_host_keys "$2" "$3"
'''
                                command = ["bash", "-euc", proof + harness, "proof",
                                           str(root), str(client), port]
                                result = subprocess.run(command, capture_output=True,
                                                        text=True, timeout=90)
                                self.assertEqual(result.returncode, 0, result.stderr)
                                expected = [subprocess.check_output(
                                    ["ssh-keygen", "-l", "-E", "sha256", "-f",
                                     f"/etc/ssh/ssh_host_{kind}_key.pub"], text=True).split()[1]
                                    for kind in ("ed25519", "ecdsa", "rsa")]
                                self.assertEqual(result.stdout.splitlines(), expected)

                                for user, identity, method in (("ubuntu", wrong, "publickey"),
                                                               ("ubuntu", client, "password"),
                                                               ("root", client, "publickey")):
                                    with self.subTest(user=user, method=method, identity=identity.name):
                                        denied = connect(user, identity, method)
                                        self.assertEqual(denied.returncode, 255, denied.stdout)
                                        self.assertIn("Permission denied (publickey)", denied.stderr)
                            finally:
                                daemon.terminate()
                                try:
                                    daemon.wait(timeout=5)
                                except subprocess.TimeoutExpired:
                                    daemon.kill()
                                    daemon.wait(timeout=5)
            finally:
                key_path.unlink(missing_ok=True)

    def test_live_discovery_creates_missing_account_only(self):
        media = load_media()
        with patch.object(media, "run") as run, patch.object(media, "write") as write:
            media.ensure_live_user()
            run.assert_called_once_with("id", "-u", "ubuntu")
            write.assert_not_called()
        with patch.object(media, "run", side_effect=[
            subprocess.CalledProcessError(1, "id"), "", ""
        ]) as run, patch.object(media, "write") as write:
            media.ensure_live_user()
            self.assertEqual(run.call_args_list[1].args,
                             ("useradd", "--create-home", "--user-group", "--shell",
                              "/bin/bash", "ubuntu"))
            self.assertEqual(run.call_args_list[2].args,
                             ("visudo", "-cf", "/run/mynebula-live-sudoers"))
            self.assertEqual(write.call_args_list[1].args[0], Path("/etc/sudoers.d/90-mynebula-live"))
            self.assertEqual(write.call_args_list[1].kwargs, {"mode": 0o440})
        with patch.object(media, "run", side_effect=[
            subprocess.CalledProcessError(1, "id"), "", subprocess.CalledProcessError(1, "visudo")
        ]), patch.object(media, "write") as write, patch.object(media, "live_wired_dhcp") as dhcp:
            with self.assertRaises(subprocess.CalledProcessError):
                media.live_discovery(PUBLIC_KEY, ["eno1"])
            dhcp.assert_not_called()
            self.assertEqual(write.call_count, 1)

    def test_live_discovery_authentication_precedes_network_apply(self):
        media = load_media()
        with patch.object(media, "run") as run, patch.object(media, "write") as write:
            def fail_dhcp(wired):
                self.assertEqual(wired, ["eno1"])
                self.assertEqual(run.call_args_list[-2].args,
                                 ("systemctl", "restart", "ssh.service"))
                self.assertEqual(run.call_args.args,
                                 ("systemctl", "is-active", "--quiet", "ssh.service"))
                self.assertEqual(write.call_args.args[0], Path("/etc/ssh/sshd_config"))
                raise subprocess.CalledProcessError(1, "netplan")
            with patch.object(media, "live_wired_dhcp", side_effect=fail_dhcp):
                with self.assertRaises(subprocess.CalledProcessError):
                    media.live_discovery(PUBLIC_KEY, ["eno1"])
            self.assertEqual(run.call_count, 6)
            self.assertEqual(write.call_count, 3)

    def test_live_discovery_ssh_failure_does_not_apply_network(self):
        media = load_media()
        for failed_command in (0, 1, 2, 3, 4, 5):
            with self.subTest(failed_command=failed_command), patch.object(
                media, "live_wired_dhcp"
            ) as dhcp, patch.object(media, "write"), patch.object(
                media, "run", side_effect=[""] * failed_command +
                [subprocess.CalledProcessError(2 if failed_command == 0 else 1, "fixture")]
            ) as run, self.assertRaises(subprocess.CalledProcessError):
                media.live_discovery(PUBLIC_KEY, ["eno1"])
            dhcp.assert_not_called()
            self.assertEqual(run.call_count, failed_command + 1)

    def test_live_discovery_validates_key_only_sshd_before_restart(self):
        media = load_media()
        with patch.object(media, "write") as write, patch.object(
            media, "run"
        ) as run, patch.object(media.time, "sleep", side_effect=InterruptedError):
            with self.assertRaises(ValueError):
                media.live_discovery(PUBLIC_KEY, [])
            run.assert_not_called()
            write.assert_not_called()
            with patch.object(media, "live_wired_dhcp") as dhcp:
                with self.assertRaises(InterruptedError):
                    media.live_discovery(PUBLIC_KEY, ["eth0", "eth1"])
                dhcp.assert_called_once_with(["eth0", "eth1"])
            config = write.call_args_list[1].args[1]
            self.assertIn("AuthenticationMethods publickey\n", config)
            self.assertIn("PasswordAuthentication no\n", config)
            self.assertIn("KbdInteractiveAuthentication no\n", config)
            self.assertIn("PermitRootLogin no\n", config)
            self.assertIn("AllowUsers ubuntu\n", config)
            self.assertEqual(write.call_args_list[2].args, (Path("/etc/ssh/sshd_config"), config))
            self.assertEqual(run.call_args_list[1].args,
                             ("install", "-d", "-o", "root", "-g", "root", "-m", "0755", "/run/sshd"))
            self.assertEqual(run.call_args_list[2].args, ("ssh-keygen", "-A"))
            self.assertEqual(run.call_args_list[3].args,
                             ("/usr/sbin/sshd", "-t", "-f", "/run/mynebula-live-sshd.conf"))
            self.assertEqual(run.call_args_list[4].args, ("systemctl", "restart", "ssh.service"))
            self.assertEqual(run.call_args_list[6].args,
                             ("/usr/lib/systemd/systemd-networkd-wait-online", "--any",
                              "--ipv4", "--timeout=0", "--interface=eth0:routable",
                              "--interface=eth1:routable"))
        with patch.object(media, "live_wired_dhcp"), patch.object(media, "write") as write, patch.object(
            media, "run", side_effect=["1000", "", "", subprocess.CalledProcessError(1, "sshd")]
        ) as run, self.assertRaises(subprocess.CalledProcessError):
            media.live_discovery(PUBLIC_KEY, ["eth0"])
        self.assertEqual(write.call_count, 2)
        self.assertEqual(run.call_count, 4)

    def test_hardware_hostname_uses_permanent_mac_then_dmi(self):
        media = load_media()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            serial = root / "class/dmi/id/product_serial"
            serial.parent.mkdir(parents=True)
            serial.write_text("System Serial Number\n")
            interface = root / "class/net/enp4s0"
            interface.mkdir(parents=True)
            assignment = interface / "addr_assign_type"
            assignment.write_text("0\n")
            address = interface / "address"
            address.write_text("52:54:00:00:00:01\n")
            hello = media.hardware_hostname(["enp4s0"], [], root)
            self.assertRegex(hello, r"^nebula-[a-f0-9]{12}$")
            self.assertEqual(media.hardware_hostname(["enp4s0"], [], root), hello)
            address.write_text("52:54:00:00:00:02\n")
            self.assertNotEqual(media.hardware_hostname(["enp4s0"], [], root), hello)
            assignment.write_text("1\n")
            with self.assertRaisesRegex(ValueError, "no permanent network address"):
                media.hardware_hostname(["enp4s0"], [], root)
            serial.write_text("ABC-1234\n")
            self.assertEqual(media.hardware_hostname(["enp4s0"], [], root), media.hardware_hostname([], [], root))

    def test_local_firstboot_precedes_enrollment_and_pending_does_not_gate_resume(self):
        script = (ROOT / "scripts/firstboot-node.sh").read_text()
        enrollment = script.index("if tailscale status --json")
        for local in (
            'apt-get install -y -q "opennebula-node-kvm=',
            'chown oneadmin:oneadmin /var/lib/one/.ssh/authorized_keys',
            '/usr/local/sbin/mynebula-apply-host-policy.sh',
        ):
            self.assertLess(script.index(local), enrollment)
        pending = script.index("mynebula-verify-node.sh --pending --report")
        self.assertLess(enrollment, pending)
        self.assertLess(pending, script.index('exit 0', pending))
        self.assertLess(script.index('installer-media.py" consume', pending), script.index('touch "$STATE/enrollment-verified"'))
        service = (ROOT / "scripts/mynebula-firstboot.service").read_text()
        self.assertIn("ConditionPathExists=!/var/lib/mynebula/enrollment-verified", service)
        self.assertNotIn("Restart=", service)

    def test_one_use_key_is_root_only(self):
        obj = self.module.make_config(
            "hypervisor-2", "SERIAL_9876", self.key,
            self.password_hash, "tskey-auth-FakeExample123"
        )
        files = obj["autoinstall"]["user-data"]["write_files"]
        token = next(item for item in files if item["path"].endswith("tailscale-auth.key"))
        self.assertEqual(token["permissions"], "0600")

    def test_cli_private_output(self):
        with tempfile.TemporaryDirectory() as dirname:
            folder = Path(dirname)
            (folder / "key.pub").write_text(self.key)
            (folder / "password.hash").write_text(self.password_hash)
            output = folder / "autoinstall.yaml"
            done = subprocess.run([
                sys.executable, str(SCRIPT),
                "--hostname", "hypervisor-1",
                "--disk-serial", "SERIAL_1234",
                "--ssh-public-key-file", str(folder / "key.pub"),
                "--password-hash-file", str(folder / "password.hash"),
                "--output", str(output),
            ], check=False, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            data = yaml.safe_load(output.read_text())
            self.assertEqual(data["autoinstall"]["identity"]["hostname"], "hypervisor-1")
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
