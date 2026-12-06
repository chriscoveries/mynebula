import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "patch-grub.py"


def load_patch():
    spec = importlib.util.spec_from_file_location("mynebula_patch", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class GrubTests(unittest.TestCase):
    def test_only_installer_lines_patched(self):
        original = (
            "menuentry 'Install Ubuntu' {\n"
            " linux /casper/vmlinuz ---\n"
            " initrd /casper/initrd\n"
            "}\n"
            "menuentry 'Memory test' {\n"
            " linux /memtest.efi\n"
            "}\n"
        )
        module = load_patch()
        modified, count = module.patch(original)
        self.assertEqual(count, 1)
        self.assertIn("linux /casper/vmlinuz autoinstall ---", modified)
        self.assertIn("linux /memtest.efi", modified)
        self.assertEqual(module.patch(modified)[1], 0)

    def test_universal_default_only_boots_the_existing_disk(self):
        original = " linux /casper/vmlinuz ---\n initrd /casper/initrd\n"
        menu = load_patch().universal_menu(original)
        defaults, existing, installer = menu.split("menuentry ")
        self.assertIn("set default=mynebula-local\n", defaults)
        self.assertIn("set timeout=10\n", defaults)
        self.assertIn("unset fallback\n", defaults)
        self.assertIn("for boot_dir in /boot/grub /grub; do", existing)
        self.assertIn(
            'search --no-floppy --file --set=installed "$boot_dir/grubenv"', existing
        )
        self.assertIn('configfile "$boot_dir/grub.cfg"', existing)
        self.assertIn('"$installed" != "$installer_root"', existing)
        self.assertIn("set timeout=-1", existing)
        self.assertNotIn("/casper", existing)
        self.assertIn(
            "linux /casper/vmlinuz autoinstall mynebula.install=1 ---", installer
        )

        efi, bios = existing.split("    else\n", 1)
        esp_loader = 'configfile "($installed)/EFI/ubuntu/grub.cfg"'
        esp_search, efi_return = efi.split(esp_loader, 1)
        self.assertIn(
            "search --no-floppy --file --set=installed /EFI/ubuntu/grub.cfg",
            esp_search,
        )
        self.assertIn('"$installed" != "$installer_root"', esp_search)
        self.assertNotIn("chainloader", efi)
        self.assertIn("set root=$installer_root", efi_return)
        self.assertIn("set prefix=$installer_prefix", efi_return)
        search, loader = bios.split(
            'search --no-floppy --file --set=installed "$boot_dir/grubenv"', 1
        )
        for module in ("part_gpt", "part_msdos", "ext2"):
            self.assertIn(f"        insmod {module}\n", search)
            self.assertNotIn(f"insmod {module}", efi)
        self.assertIn("set root=$installed", loader)
        self.assertIn('configfile "$boot_dir/grub.cfg"', loader)

    def test_universal_refuses_an_unrecognized_iso(self):
        with self.assertRaisesRegex(ValueError, "kernel or initrd entry is absent"):
            load_patch().universal_menu(" linux /casper/vmlinuz ---\n")


if __name__ == "__main__":
    unittest.main()
