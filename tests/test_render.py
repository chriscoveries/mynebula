import base64
from contextlib import contextmanager, nullcontext
import importlib.util
from io import StringIO
import json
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
        self.assertIn("python3 /cdrom/mynebula/installer-media.py bind-installed", config["late-commands"])
        commands = config["late-commands"]
        verify = commands.index("bash /cdrom/mynebula/verify-installer-units.sh /target")
        self.assertLess(commands.index("systemctl --root=/target enable mynebula-firstboot.service"), verify)
        self.assertLess(commands.index("python3 /cdrom/mynebula/installer-media.py bind-installed"), verify)
        self.assertTrue(any("90-mynebula-admin" in command and "0440" in command for command in commands))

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
        enrollment = script.index("# --- Tailscale")
        for local in (
            'apt-get --no-remove install -y -q "opennebula-node-lxc=7.4.1-1"',
            'chown oneadmin:oneadmin /var/lib/one/.ssh/authorized_keys',
            '/usr/local/sbin/mynebula-apply-host-policy.sh',
        ):
            self.assertLess(script.index(local), enrollment)
        pending = script.index("mynebula-verify-node.sh --pending --report")
        self.assertLess(enrollment, pending)
        self.assertLess(pending, script.index('exit 0', pending))
        self.assertIn('/run/issue.d/50-mynebula.issue', script)
        self.assertIn('if [[ $state == NeedsMachineAuth ]]', script)
        self.assertLess(script.index('touch "$STATE/tailscale-join-attempted"'), script.index('tailscale up --auth-key=file:'))
        self.assertNotIn('installer-media.py" consume', script)
        service = (ROOT / "scripts/mynebula-firstboot.service").read_text()
        self.assertIn("ConditionPathExists=!/var/lib/mynebula/enrollment-verified", service)
        self.assertNotIn("Restart=", service)

    def test_node_repository_and_verifier_use_the_reviewed_package(self):
        firstboot = (ROOT / "scripts/firstboot-node.sh").read_text()
        verifier = (ROOT / "scripts/verify-node.sh").read_text()
        self.assertIn(
            "downloads.opennebula.io/repo/7.4.1/Ubuntu/${ONE_UBUNTU}", firstboot
        )
        self.assertIn(
            "signed-by=/etc/apt/keyrings/opennebula.gpg,"
            "0B2D385C7C9304B11A0367B905A05927906DC27C",
            firstboot,
        )
        self.assertIn('[[ "$node_version" == 7.4.1-1 ]]', verifier)
        self.assertIn("opennebula-node-lxc", verifier)
        self.assertIn('driver: "lxc", lxc: true', verifier)
        self.assertNotIn("/dev/kvm", verifier)
        self.assertNotIn("virsh", verifier)
        self.assertIn("refusing in-place conversion", firstboot)
        self.assertIn("--native-lxc", firstboot)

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


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.media = load_media()
        self.config = load_render().universal_config()
        self.serial = "approved-disk-1234"
        self.seed = {
            "disk_serial": self.serial,
            "admin_public_key": "ssh-ed25519 AAAA",
        }
        self.target = {
            "path": "/dev/vda",
            "serial": self.serial,
            "model": "Virtio Block Device",
            "size": 42949672960,
            "device_number": "252:0",
            "sysfs": "/sys/devices/pci0000:00/virtio2/block/vda",
        }

    @contextmanager
    def console_case(self, reply, after=None):
        seed = ("/dev/vdb", "1234-ABCD", self.seed, "private-file-sha")
        console = StringIO()
        with (
            patch.object(
                Path,
                "read_text",
                side_effect=["mynebula.install=1", json.dumps(self.config)],
            ),
            patch.object(self.media, "install_seed", return_value=seed) as read_seed,
            patch.object(
                self.media,
                "target_snapshot",
                side_effect=[self.target, after or self.target],
            ) as disk,
            patch.object(
                self.media,
                "install_console",
                return_value=nullcontext((StringIO(reply), console)),
            ),
            patch.object(self.media, "network_devices", return_value=(["enp4s0"], [])),
            patch.object(self.media, "hardware_hostname", return_value="nebula-123"),
            patch.object(self.media, "write") as write,
        ):
            yield console, read_seed, disk, write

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

    def test_invalid_seed_never_reaches_disk_confirmation(self):
        seed = {
            "admin_public_key": PUBLIC_KEY,
            "frontend_oneadmin_public_key": PUBLIC_KEY,
            "disk_serial": self.serial,
        }
        cases = [
            seed | {"admin_public_key": "ssh-ed25519 AAAA"},
            seed | {"frontend_oneadmin_public_key": "ssh-ed25519 AAAA"},
            seed | {"tailscale_auth_key": "invalid"},
            seed | {"wifi": {"ssid": "Fixture", "psk": "short"}},
        ]
        for value in cases:
            with (
                self.subTest(value=value),
                patch.object(Path, "read_text", return_value="mynebula.install=1"),
                patch.object(self.media, "secret_device", return_value="/dev/fixture"),
                patch.object(self.media, "volume_id", return_value="1234-ABCD"),
                patch.object(self.media, "mounted", return_value=nullcontext(Path("/fixture"))),
                patch.object(self.media, "seed_file", return_value=json.dumps(value).encode()),
                patch.object(self.media, "network_devices", return_value=(["eth0"], [])),
                patch.object(self.media, "target_snapshot") as disk,
                patch.object(self.media, "install_console") as console,
                patch.object(self.media, "write") as write,
            ):
                with self.assertRaises(ValueError):
                    self.media.prepare(Path("autoinstall.yaml"))
                disk.assert_not_called()
                console.assert_not_called()
                write.assert_not_called()

    def test_default_boot_does_not_enter_prepare(self):
        with (
            patch.object(Path, "read_text", return_value="quiet splash"),
            patch.object(self.media, "install_seed") as read_seed,
            patch.object(self.media, "write") as write,
        ):
            with self.assertRaisesRegex(
                ValueError, "select the MyNebula install entry"
            ):
                self.media.prepare(Path("autoinstall.yaml"))
        read_seed.assert_not_called()
        write.assert_not_called()

    def test_confirmed_install_names_disk_twice_and_keeps_unattended_steps(self):
        path = Path("autoinstall.yaml")
        with self.console_case(f"1\nERASE {self.serial}\n") as (
            console,
            read_seed,
            disk,
            write,
        ):
            self.media.prepare(path)
        for value in (
            "Virtio Block Device",
            "42,949,672,960 bytes",
            "serial approved-disk-1234",
            "/dev/vda",
        ):
            self.assertEqual(console.getvalue().count(value), 2)
        self.assertEqual(read_seed.call_count, 2)
        self.assertEqual(disk.call_count, 2)
        self.assertEqual(write.call_count, 2)
        config_path, contents = write.call_args_list[0].args
        self.assertEqual(config_path, path)
        auto = json.loads(contents)["autoinstall"]
        self.assertEqual(
            auto["storage"]["layout"]["match"],
            {"path": "/dev/vda", "serial": self.serial},
        )
        self.assertEqual(
            auto["late-commands"], self.config["autoinstall"]["late-commands"]
        )

    def test_declined_or_incorrect_confirmation_never_arms_storage(self):
        for reply in ("no\n", "1\n", "1\n\n", "1\nERASE another-disk\n"):
            with self.subTest(reply=reply):
                with self.console_case(reply) as (_, _, disk, write):
                    with self.assertRaisesRegex(
                        ValueError, "not selected|not confirmed"
                    ):
                        self.media.prepare(Path("autoinstall.yaml"))
                self.assertEqual(disk.call_count, 1)
                write.assert_not_called()

    def test_blank_private_volume_never_prompts_or_arms_storage(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(Path, "read_text", return_value="mynebula.install=1"),
            patch.object(self.media, "secret_device", return_value="/dev/vdb"),
            patch.object(self.media, "volume_id", return_value="1234-ABCD"),
            patch.object(
                self.media, "mounted", return_value=nullcontext(Path(directory))
            ),
            patch.object(self.media, "target_snapshot") as disk,
            patch.object(self.media, "install_console") as console,
            patch.object(self.media, "write") as write,
        ):
            with self.assertRaisesRegex(OSError, "private.json"):
                self.media.prepare(Path("autoinstall.yaml"))
        disk.assert_not_called()
        console.assert_not_called()
        write.assert_not_called()

    def test_disk_change_after_confirmation_never_arms_storage(self):
        changed = dict(self.target, device_number="252:16")
        with self.console_case(f"1\nERASE {self.serial}\n", changed) as (
            _,
            _,
            _,
            write,
        ):
            with self.assertRaisesRegex(ValueError, "disk changed during confirmation"):
                self.media.prepare(Path("autoinstall.yaml"))
        write.assert_not_called()

    def test_prepare_failure_holds_before_returning_to_subiquity(self):
        with (
            patch.object(sys, "argv", ["installer-media.py", "prepare"]),
            patch.object(self.media, "prepare", side_effect=ValueError("refused")),
            patch.object(self.media, "stop_before_install", side_effect=RuntimeError("held")) as hold,
            patch.object(self.media, "write") as write,
        ):
            with self.assertRaisesRegex(RuntimeError, "held"):
                self.media.main()
        hold.assert_called_once_with()
        write.assert_not_called()

    def test_stop_console_requires_explicit_poweroff_and_never_returns(self):
        for reply, expected in (("\nPOWER OFF\n", True), ("poweroff\n", False), ("", False)):
            with self.subTest(reply=reply):
                console = StringIO()
                with (
                    patch.object(self.media, "install_console",
                                 return_value=nullcontext((StringIO(reply), console))),
                    patch.object(self.media, "run") as run,
                    patch.object(self.media.time, "sleep", side_effect=RuntimeError("held")),
                ):
                    with self.assertRaisesRegex(RuntimeError, "held"):
                        self.media.stop_before_install()
                self.assertIn("installation stopped", console.getvalue())
                if expected:
                    run.assert_called_once_with("systemctl", "poweroff")
                else:
                    run.assert_not_called()

    def test_stop_without_local_console_remains_held(self):
        with (
            patch.object(self.media, "install_console", side_effect=OSError("no VT")),
            patch.object(self.media, "run") as run,
            patch.object(self.media.time, "sleep", side_effect=RuntimeError("held")),
        ):
            with self.assertRaisesRegex(RuntimeError, "held"):
                self.media.stop_before_install()
        run.assert_not_called()

    def test_failed_poweroff_keeps_stop_screen(self):
        console = StringIO()
        with (
            patch.object(self.media, "install_console",
                         return_value=nullcontext((StringIO("POWER OFF\n"), console))),
            patch.object(self.media, "run", side_effect=subprocess.CalledProcessError(1, "systemctl")),
            patch.object(self.media.time, "sleep", side_effect=RuntimeError("held")),
        ):
            with self.assertRaisesRegex(RuntimeError, "held"):
                self.media.stop_before_install()
        self.assertIn("Power-off failed", console.getvalue())

    def test_live_mount_is_matched_by_device_number_before_disk_selection(self):
        mapped = {"path": "/dev/mapper/ventoy", "maj:min": "253:0"}
        rows = [
            {"path": "/dev/sda", "maj:min": "8:0", "type": "disk", "children": [mapped]},
            {"path": "/dev/sdb", "maj:min": "8:16", "type": "disk", "children": [mapped]},
        ]
        with (
            patch.object(self.media, "run", side_effect=[
                json.dumps({"blockdevices": rows}), "253:0\n",
            ]) as run,
            patch.object(self.media, "install_target", return_value=self.target) as select,
        ):
            self.assertEqual(self.media.target_snapshot("/dev/vdb", self.serial), self.target)
        self.assertEqual(run.call_args.args, (
            "findmnt", "-n", "-o", "MAJ:MIN", "--mountpoint", "/cdrom",
        ))
        select.assert_called_once_with(rows, "/dev/vdb", self.serial, "/dev/mapper/ventoy")

    def test_live_mount_with_unresolved_backing_never_selects_disk(self):
        mapped = {"path": "/dev/mapper/ventoy", "maj:min": "253:0"}
        for rows, mount in (
            ([{"path": "/dev/loop0", "maj:min": "7:0", "type": "loop"}], "7:0"),
            ([{"path": "/dev/loop0", "maj:min": "7:0", "type": "loop",
               "children": [mapped]}], "253:0"),
            ([dict(mapped, type="dm")], "253:0"),
            ([{"path": "/dev/sda", "maj:min": "8:0", "type": "disk",
               "children": [mapped]},
              {"path": "/dev/loop0", "maj:min": "7:0", "type": "loop",
               "children": [mapped]}], "253:0"),
        ):
            with (
                self.subTest(rows=rows, mount=mount),
                patch.object(self.media, "run", side_effect=[
                    json.dumps({"blockdevices": rows}), mount,
                ]),
                patch.object(self.media, "install_target") as select,
            ):
                with self.assertRaisesRegex(ValueError, "unresolved physical backing"):
                    self.media.target_snapshot("/dev/vdb", self.serial)
                select.assert_not_called()

    def test_unknown_or_ambiguous_live_mount_never_selects_disk(self):
        disk = {"path": "/dev/sr0", "maj:min": "11:0", "type": "rom"}
        cases = [
            ([disk], ""), ([disk], "11:0\n11:1"), ([disk], "11:1"),
            ([disk, {"path": "/dev/other", "maj:min": "11:0"}], "11:0"),
            ([{"path": "/dev/sr0"}], "11:0"),
        ]
        for rows, mount in cases:
            with (
                self.subTest(rows=rows, mount=mount),
                patch.object(self.media, "run", side_effect=[
                    json.dumps({"blockdevices": rows}), mount,
                ]),
                patch.object(self.media, "install_target") as select,
            ):
                with self.assertRaises(ValueError):
                    self.media.target_snapshot("/dev/vdb", self.serial)
                select.assert_not_called()

    def test_invalid_block_inventory_never_selects_disk(self):
        for raw in ("{}", "null", '{"blockdevices": null}', "broken"):
            with (
                self.subTest(raw=raw),
                patch.object(self.media, "run", return_value=raw),
                patch.object(self.media, "install_target") as select,
            ):
                with self.assertRaises(ValueError):
                    self.media.target_snapshot("/dev/vdb", self.serial)
                select.assert_not_called()

    def test_no_eligible_target_refuses_without_seed_serial(self):
        with self.assertRaisesRegex(ValueError, "no eligible disk"):
            self.media.install_target([], "/dev/vdb", None, "/dev/sr0")

    def test_exact_serial_selects_the_named_disk_even_if_another_is_larger(self):
        approved = {
            "path": "/dev/vda",
            "kname": "vda",
            "type": "disk",
            "ro": False,
            "rm": False,
            "tran": None,
            "size": self.target["size"],
            "model": self.target["model"],
            "maj:min": self.target["device_number"],
            "mountpoints": [None],
        }
        larger = dict(approved, path="/dev/vdc", kname="vdc", size=2 * approved["size"])
        with (
            patch.object(Path, "resolve", autospec=True, side_effect=lambda path: path),
            patch.object(
                self.media,
                "properties",
                side_effect=[{"ID_SERIAL": "another-disk"}, {"ID_SERIAL": self.serial}],
            ),
        ):
            selected = self.media.install_target(
                [larger, approved], "/dev/vdb", self.serial, "/dev/sr0"
            )
        self.assertEqual(selected["path"], approved["path"])
        self.assertEqual(selected["serial"], self.serial)
        with (
            patch.object(Path, "resolve", autospec=True, side_effect=lambda path: path),
            patch.object(self.media, "properties", return_value={"ID_SERIAL": self.serial}),
        ):
            reusable = self.media.install_target([approved], "/dev/vdb", None, "/dev/sr0")
            self.assertEqual(reusable, selected)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                self.media.install_target([approved, larger], "/dev/vdb", None, "/dev/sr0")


if __name__ == "__main__":
    unittest.main()
