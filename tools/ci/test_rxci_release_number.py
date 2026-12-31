"""Release number of the images (tools/release_number.py) and the settings that compare it."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools/ci")]
import rxci  # noqa: E402
from release_number import project_version, release_number  # noqa: E402


class ReleaseNumberTests(unittest.TestCase):
    def test_the_order_of_the_numbers_is_the_order_of_the_versions(self):
        versions = ["0.0.1", "0.9.2", "0.9.3", "0.9.99", "0.10.0", "1.0.0", "255.255.65535"]
        numbers = [release_number(version) for version in versions]
        self.assertEqual(sorted(set(numbers)), numbers)
        self.assertEqual((1, 0xFFFFFFFF), (numbers[0], numbers[-1]))
        for wrong in ("0.0.0", "0.9", "0.256.0", "0.0.65536", "v0.9.3"):
            with self.subTest(version=wrong), self.assertRaises(ValueError):
                release_number(wrong)

    def test_every_candidate_is_newer_than_its_application(self):
        boards = rxci.load_registry()["boards"]
        for project, board in (("aws_ether_rx72n_envision_kit", "rx72n"), ("aws_ether_rx72n_envision_kit_tsip", "rx72n"),
                               ("aws_bg96_ck_rx65n", "rx65n"), ("aws_bg96_ck_rx65n_tsip", "rx65n")):
            with self.subTest(project=project):
                version = project_version(ROOT / "Projects" / project / "e2studio_ccrx")
                self.assertLess(release_number(version), release_number(boards[board]["ota_candidate_version"]))
        self.assertLess(*(release_number(boards["rx671"][f"ota_{name}_version"]) for name in ("baseline", "candidate")))

    def test_every_boot_loader_compares_the_release(self):
        configurations = sorted(ROOT.glob("Projects/boot_loader_*/e2studio_ccrx/src/rx_bootloader_config.h"))
        self.assertEqual(3, len(configurations))
        for path in configurations:
            text = path.read_text(encoding="utf-8")
            for macro in ("REQUIRE_NEWER_RELEASE", "FIRST_INSTALL_OVER_UART"):
                self.assertTrue(re.search(rf"^#define RX_BOOTLOADER_{macro} +\(1\)$", text, re.M), f"{path}: {macro}")

    def test_only_the_boot_loader_swaps_the_banks(self):
        """The boot loader compares the received image with the running one, so the application must not swap first."""
        port = (ROOT / "Common/ports/ota_pal/ota_pal.c").read_text(encoding="utf-8")
        self.assertNotIn("FLASH_CMD_BANK_TOGGLE", port)


if __name__ == "__main__":
    unittest.main()
