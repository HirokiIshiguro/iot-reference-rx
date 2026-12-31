"""Release number of the images (tools/release_number.py) and the settings that compare it."""
import contextlib
import io
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools/ci")]
import build_fwup_v2_rsu  # noqa: E402
import build_rx671_fwup_v2_rsu  # noqa: E402
import create_bg96_rsu  # noqa: E402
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

    def test_no_image_is_made_without_a_release_number(self):
        """With a default number, an update to the running version would look newer than the running image."""
        for tool in (build_fwup_v2_rsu, build_rx671_fwup_v2_rsu, create_bg96_rsu):
            arguments = ["tool", "--mot", "a.mot", "--key", "a.pem", "--output", "a.rsu"]
            arguments += ["--prm", "a.csv"] if tool is build_fwup_v2_rsu else []
            error = io.StringIO()
            with self.subTest(tool=tool.__name__), mock.patch.object(sys, "argv", arguments), \
                    contextlib.redirect_stderr(error), self.assertRaises(SystemExit):
                tool.parse_args()
            self.assertIn("--sequence", error.getvalue())

    @unittest.skipUnless(shutil.which("pwsh"), "needs PowerShell")
    def test_the_local_rx72n_scripts_write_the_number_of_the_application(self):
        def record(address, data):
            body = bytes([len(data) + 5]) + address.to_bytes(4, "big") + data
            return "S3" + (body + bytes([~sum(body) & 0xFF])).hex().upper() + "\n"

        name = "aws_ether_rx72n_envision_kit"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for file in ("tools/build_fwup_v2_rsu.py", "tools/build_rx671_fwup_v2_rsu.py", "tools/release_number.py",
                         "tools/fwup/rx72n_envision_kit_dual_bank.prm.csv", "sample_keys/secp256r1.privatekey",
                         f"Projects/{name}/e2studio_ccrx/src/frtos_config/demo_config.h"):
                (root / file).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / file, root / file)
            boot = root / "Projects/boot_loader_rx72n_envision_kit/e2studio_ccrx/HardwareDebug/boot_loader_rx72n_envision_kit.mot"
            app = root / f"Projects/{name}/e2studio_ccrx/HardwareDebug/{name}.mot"
            for file in (boot, app):
                file.parent.mkdir(parents=True)
                file.write_text(record(build_fwup_v2_rsu.USER_PROGRAM_TOP, b"CODE"), encoding="ascii")
            expected = release_number(project_version(app.parents[1]))
            rsu = root / "rx72n_local_baseline.rsu"
            for script, options in (("generate_rx72n_rsu.ps1", []),
                                    ("run_rx72n_local_baseline.ps1", ["-RfpCli", str(boot), "-SkipBuild",
                                                                      "-SkipFlashBootLoader", "-SkipDownload"])):
                with self.subTest(script=script):
                    rsu.unlink(missing_ok=True)
                    done = subprocess.run(["pwsh", "-NoProfile", "-File", str(ROOT / "tools" / script),
                                           "-ProjectRoot", str(root), *options], capture_output=True, text=True)
                    self.assertEqual(0, done.returncode, done.stdout + done.stderr)
                    number = struct.unpack_from("<I", rsu.read_bytes(), build_fwup_v2_rsu.RSU_HEADER_SIZE)[0]
                    self.assertEqual(expected, number)


if __name__ == "__main__":
    unittest.main()
