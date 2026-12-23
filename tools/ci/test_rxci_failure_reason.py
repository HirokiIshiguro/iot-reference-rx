"""The reason of a failed hardware test names its step and always reaches the JUnit report (Issue #283)."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402
from test_rxci_rx671_tsip_keys import board_module  # noqa: E402

TEST = {"board": "rx671", "feature": "mqtt", "ready": True, "name": "rx671:sw:tls13:mqtt"}
LABEL = "observe Wi-Fi and MQTT on the UART"


class ClientError(Exception):
    """Stands for botocore.exceptions.ClientError, which is not a RuntimeError, OSError or ValueError."""


class FailureReasonTests(unittest.TestCase):
    def setUp(self):
        self.module = board_module()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name)

    def run_test(self, recipe):
        module = self.module
        with mock.patch.dict(module.RECIPES, {("rx671", "mqtt"): recipe}), \
             mock.patch.object(module.Board, "lock"), mock.patch.object(module.Board, "rest"), \
             mock.patch.object(module.Board, "check_rx72n_lease"), \
             mock.patch.object(module.signal, "signal"), mock.patch("builtins.print") as printed:
            try:
                return module.run_test(rxci.load_registry(), TEST, [], self.logs)
            finally:
                self.output = "\n".join(str(call.args[0]) for call in printed.call_args_list)

    def junit(self):
        return ElementTree.parse(self.logs / "junit.xml").find(".//failure").text

    def step(self, error, command=("python", "observe.py"), **options):
        def recipe(_registry, board, *_):
            with mock.patch.object(self.module.subprocess, "run", side_effect=error):
                board.run(list(command), **options)
        return recipe

    def test_exit_code_and_timeout_name_the_step(self):
        for error, reason in (
                (subprocess.CalledProcessError(2, ["python", "observe.py"]), "step failed with exit code 2"),
                (subprocess.TimeoutExpired(["python", "observe.py"], 900), "step exceeded 900 s")):
            with self.subTest(reason=reason):
                self.assertEqual(1, self.run_test(self.step(error, label=LABEL)))
                self.assertEqual(f"{reason}: {LABEL}", self.junit())
                self.assertIn(f"{reason}: {LABEL}", self.output.splitlines()[-1])

    def test_a_step_without_a_label_is_named_by_its_tool(self):
        error = subprocess.CalledProcessError(1, ["/opt/rfp-cli"])
        self.run_test(self.step(error, command=("/opt/rfp-cli", "-auth", "id", "0123456789")))
        self.assertEqual("step failed with exit code 1: rfp-cli", self.junit())
        self.assertNotIn("0123456789", self.output)

    def test_a_command_outside_board_run_is_named_by_its_script(self):
        def recipe(*_):
            raise subprocess.TimeoutExpired([sys.executable, "tools/verify_ota_aws_state.py"], 600)

        self.assertEqual(1, self.run_test(recipe))
        self.assertEqual("step exceeded 600 s: verify_ota_aws_state.py", self.junit())

    def test_an_aws_client_error_is_reported_and_still_fails(self):
        def recipe(*_):
            raise ClientError("An error occurred (ExpiredToken)")

        with self.assertRaises(ClientError):
            self.run_test(recipe)
        self.assertEqual("ClientError: An error occurred (ExpiredToken)", self.junit())
        self.assertTrue(self.output.splitlines()[-1].startswith("FAIL  rx671:sw:tls13:mqtt"))
        # after_script cleans up again.
        self.assertFalse((self.logs / "finished").exists())


if __name__ == "__main__":
    unittest.main()
