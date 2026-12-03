import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render-autoinstall.py"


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
        self.assertIn("python3 /cdrom/mynebula/installer-media.py mark-installed", config["late-commands"])
        commands = config["late-commands"]
        verify = commands.index("bash /cdrom/mynebula/verify-installer-units.sh /target")
        self.assertLess(commands.index("systemctl --root=/target enable mynebula-firstboot.service"), verify)
        self.assertLess(verify, commands.index("python3 /cdrom/mynebula/installer-media.py mark-installed"))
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
        enrollment = script.index("if tailscale status --json")
        for local in (
            'apt-get install -y -q "opennebula-node-kvm=7.4.1-1"',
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
