"""Every test of tools/ci/tests.json connects to the endpoint of its TLS version and must see that version.

The board side builds one observing command per test. These tests run all 46 flows with a board that only records
its commands, and check that the command of the observing tool names the TLS version of the test.
"""
import collections
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
if sys.platform == "win32":
    sys.modules.setdefault("fcntl", mock.MagicMock())
import rxci  # noqa: E402
import rxci_aws  # noqa: E402
import rxci_board  # noqa: E402
import rxci_build  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
GROUP_TLS12_ENDPOINT = "AWS_IOT_MQTT_BROKER_ENDPOINT_RX72N_EK2"

# Number of build outputs each flow receives (rxci.py hands them over in this order).
BUILDS = {rxci_board.mqtt_rx72n: 2, rxci_board.fleet_rx72n: 2, rxci_board.ota_rx72n: 3,
          rxci_board.mqtt_rx65n: 2, rxci_board.fleet_rx65n: 2, rxci_board.ota_rx65n: 3,
          rxci_board.mqtt_rx671: 1, rxci_board.fleet_rx671: 2, rxci_board.ota_rx671: 1}


class VariableNames(collections.defaultdict):
    """Board settings: any setting that is looked up names a CI variable that exists in this test."""

    def __init__(self):
        super().__init__(lambda: "RXCI_TEST_VARIABLE")


def commands_of(test: dict, registry: dict) -> list[list[str]]:
    board = mock.Mock()
    board.uart, board.baud, board.name = "uart", 115200, test["board"]
    board.config = VariableNames()
    board.reset_command.return_value = "reset"
    board.rfp.common_command.return_value = []
    recipe = rxci_board.RECIPES[(test["board"], test["feature"])]
    builds = [Path(f"build{index}") for index in range(BUILDS[recipe])]
    thing = {"certificate": "certificate", "private_key": "key"}
    with tempfile.TemporaryDirectory() as folder, \
         mock.patch.dict(os.environ, {"RXCI_TEST_VARIABLE": "value", "RX65N_BG96_AWS_IOT_THING_NAME": "thing", GROUP_TLS12_ENDPOINT: "tls12.example.test"}), \
         mock.patch.object(rxci_board, "required_file", return_value=__file__), \
         mock.patch.object(rxci_board, "install_rx671") as install, \
         mock.patch.object(rxci_board, "erase_application"), \
         mock.patch.object(rxci_board, "refuse_unverified_server_rx671"), \
         mock.patch.object(rxci_board, "cleanup_ota"), mock.patch.object(rxci_board, "require_failed_jobs"), \
         mock.patch.object(rxci_board, "rejection_images", return_value=(Path("running"), Path("older"), "0.0.1")), \
         mock.patch.object(rxci_board, "create_failing_updates"), mock.patch.object(rxci_board, "provision_tsip_keys"), \
         mock.patch.object(rxci_board, "rx671_programmer", return_value=[]), \
         mock.patch.object(rxci, "aws_session", return_value=mock.Mock()), \
         mock.patch.object(rxci_aws, "create_thing", return_value=thing), \
         mock.patch.object(rxci_aws, "certificate_id", return_value="certificate-id"), \
         mock.patch.object(rxci_aws, "delete_thing"), \
         mock.patch.object(rxci_aws, "delete_fleet_resources"), mock.patch.object(rxci_aws, "sweep"), \
         mock.patch.object(rxci_aws, "environment", return_value={}), \
         mock.patch("sys.stdout", new_callable=io.StringIO):
        recipe(registry, board, test, builds, Path(folder))
    commands = [call.args[0] for call in board.run.call_args_list]
    if recipe is rxci_board.fleet_rx671:
        commands.append(install.call_args.kwargs["fleet_observer"])
    return [[str(part) for part in command] for command in commands]


class ObservedVersionTests(unittest.TestCase):
    def test_all_48_tests_ask_their_observing_tool_for_the_version_in_their_name(self):
        registry = rxci.load_registry()
        tests = [test for test in registry["tests"] if test["ready"]]
        self.assertEqual(len(tests), 48)
        for test in tests:
            with self.subTest(test=test["name"]):
                wanted = {"tls12": "TLSv1.2", "tls13": "TLSv1.3"}[test["tls"]]
                versions = [command[command.index("--require-tls-version") + 1]
                            for command in commands_of(test, registry) if "--require-tls-version" in command]
                # An MQTT test watches the board once more, after the server closed the connection.
                self.assertEqual(versions, [wanted] * (2 if test["feature"] == "mqtt" else 1))

    def test_rx671_fleet_needs_the_claim_and_the_provisioned_connection_in_both_versions(self):
        registry = rxci.load_registry()
        for test in registry["tests"]:
            if test["board"] == "rx671" and test["feature"] == "fleet":
                with self.subTest(test=test["name"]):
                    observing = [command for command in commands_of(test, registry)
                                 if "--require-tls-version" in command]
                    self.assertEqual(observing[0][observing[0].index("--minimum-tls-handshakes") + 1], "2")

    def test_the_version_names_are_the_ones_the_firmware_logs(self):
        self.assertEqual(rxci.tls_version("tls12"), "TLSv1.2")
        self.assertEqual(rxci.tls_version("tls13"), "TLSv1.3")


class EndpointTests(unittest.TestCase):
    REGISTRY = {"endpoints": {"tls12": {"variable": GROUP_TLS12_ENDPOINT}, "tls13": {"value": "tls13.example.test"}}}

    def test_each_version_has_its_own_endpoint(self):
        registry = rxci.load_registry()
        with mock.patch.dict(os.environ, {GROUP_TLS12_ENDPOINT: "tls12.example.test"}, clear=True):
            self.assertEqual(rxci.endpoint(registry, "tls12"), "tls12.example.test")
            self.assertEqual(rxci.endpoint(self.REGISTRY, "tls13"), "tls13.example.test")
            self.assertEqual(rxci_board.endpoint(registry, "tls12"), "tls12.example.test")

    def test_a_missing_variable_stops_the_job(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(SystemExit):
            rxci.endpoint(self.REGISTRY, "tls12")

    def test_rx671_builds_ignore_the_variable_of_the_other_version(self):
        for tls, expected in (("tls12", "tls12.example.test"), ("tls13", "tls13.example.test")):
            with self.subTest(tls=tls), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                board = {"fleet_template_variable": "UNIT_TEMPLATE", "claim_certificate_variable": "UNIT_CERT",
                         "claim_private_key_variable": "UNIT_KEY"}
                data = {"boards": {"rx671": board}, "endpoints": self.REGISTRY["endpoints"],
                        "e2studio_cli": "e2studio-cli"}
                env = {"SAFFTI_001_WIFI_SSID": "test", "SAFFTI_001_WIFI_PASSPHRASE": "test",
                       "UNIT_TEMPLATE": "test",
                       "UNIT_CERT": "test", "UNIT_KEY": "test", GROUP_TLS12_ENDPOINT: "tls12.example.test",
                       # The standalone default must not override the selected TLS version.
                       "AWS_IOT_MQTT_BROKER_ENDPOINT_RX671_EK1": "standalone.example.test"}
                commands = []

                def run(command, *, env=None):
                    commands.append((command, env))
                    if "tools/build_rx671_fwup_v2_rsu.py" in command:
                        (root / "rx671_app.rsu").write_bytes(b"test")
                with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(rxci_build, "ROOT", root), \
                     mock.patch.object(rxci_build, "workspace", return_value=root / "work"), \
                     mock.patch.object(rxci_build, "image_key", return_value=b"key"), \
                     mock.patch.object(rxci_build, "run", side_effect=run), \
                     mock.patch.object(rxci_build, "application_release", return_value=0x00010000), \
                     mock.patch.object(rxci_build, "encrypt_file"), mock.patch.object(rxci_build.subprocess, "run"), \
                     mock.patch("sys.stdout", new_callable=io.StringIO):
                    rxci_build.build_rx671_app(data, "software", tls, "fleet", root / "out")
                _, build_env = commands[0]
                self.assertEqual(build_env["RX671_EK_FLEET_ENDPOINT"], expected)

    def test_no_ci_tool_reads_the_variable_that_overrode_the_endpoint(self):
        for path in Path(__file__).resolve().parent.glob("rxci*.py"):
            self.assertNotIn("RX671_EK_AWS_IOT_ENDPOINT", path.read_text(encoding="utf-8"), path.name)


class GroupAwsInputTests(unittest.TestCase):
    def test_board_aws_variable_names(self):
        boards = rxci.load_registry()["boards"]
        for board in ("rx72n", "rx671"):
            with self.subTest(board=board):
                self.assertEqual(boards[board]["fleet_template_variable"], "AWS_IOT_FLEET_PROVISIONING_TEMPLATE_OSS")
                self.assertEqual(boards[board]["ota_bucket_variable"], "AWS_OTA_S3_BUCKET_OSS")
        for board in ("rx72n", "rx65n", "rx671"):
            with self.subTest(board=board):
                self.assertEqual(boards[board]["ota_service_role_variable"], "AWS_OTA_SERVICE_ROLE_ARN_OSS")

    def test_rx72n_certificate_is_read_as_a_file_path(self):
        variable = rxci.load_registry()["boards"]["rx72n"]["certificate_variable"]
        with tempfile.TemporaryDirectory() as tmp:
            certificate = Path(tmp) / "certificate.pem"
            certificate.write_text("certificate fixture", encoding="utf-8")
            env = {"AWS_IOT_CLIENT_CERT_PEM_RX72N_EK2_FILE": str(certificate)}
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(rxci_board.required_file(variable), str(certificate))

    def test_standalone_builds_use_group_endpoint_defaults(self):
        rx671 = (ROOT / "tools/build_headless_rx671_wifi.ps1").read_text(encoding="utf-8")
        rx72n = (ROOT / "tools/build_headless_rx72n_with_client_credentials.ps1").read_text(encoding="utf-8")
        endpoint = "$env:AWS_IOT_MQTT_BROKER_ENDPOINT_RX671_EK1"
        self.assertIn(f"IsNullOrWhiteSpace({endpoint})", rx671)
        self.assertIn(f"@($EndpointOverride, {endpoint}, $env:{GROUP_TLS12_ENDPOINT})", rx671)
        self.assertIn(f"$AwsIotEndpoint,\n        {endpoint},\n        $env:{GROUP_TLS12_ENDPOINT}", rx671)
        self.assertIn(f"[string]$Endpoint = $env:{GROUP_TLS12_ENDPOINT}", rx72n)


if __name__ == "__main__":
    unittest.main()
