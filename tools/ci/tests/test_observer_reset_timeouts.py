"""The UART observers accept a longer limit for rfp-cli, which first waits for a host-wide lock on the CI hosts.

Without the new arguments each tool keeps the limit it had before.
"""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))

import rx671_ota_host  # noqa: E402
import test_fleet_rx72n  # noqa: E402
import test_mqtt_rx72n  # noqa: E402
import test_ota  # noqa: E402
import test_rx671_ota  # noqa: E402


class Stop(BaseException):
    """Ends the tool where the test has seen what it needs; the tools catch only Exception."""


def completed(*_args, **_kwargs):
    return subprocess.CompletedProcess("reset", 0, "", "")


class ResetCommandLimitTests(unittest.TestCase):
    def test_each_reset_command_keeps_its_limit_by_default_and_accepts_a_longer_one(self):
        for module, default in ((test_mqtt_rx72n, 180.0), (test_fleet_rx72n, 180.0), (test_ota, 300.0)):
            with self.subTest(tool=module.__name__):
                self.assertEqual(default, module.DEFAULT_RESET_TIMEOUT)
                with mock.patch.object(module.subprocess, "run", side_effect=completed) as run, \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertTrue(module.reset_device_via_command("reset"))
                    self.assertTrue(module.reset_device_via_command("reset", default + 600))
                self.assertEqual([default, default + 600], [call.kwargs["timeout"] for call in run.call_args_list])

    def test_a_reset_that_runs_out_of_time_is_reported_with_its_limit(self):
        for module in (test_mqtt_rx72n, test_fleet_rx72n, test_ota):
            with self.subTest(tool=module.__name__):
                expired = subprocess.TimeoutExpired("reset", 780)
                with mock.patch.object(module.subprocess, "run", side_effect=expired), \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(module.reset_device_via_command("reset", 780.0))
                self.assertIn("timed out (780s)", output.getvalue())


class MqttObserverTests(unittest.TestCase):
    def run_main(self, *extra):
        argv = ["test_mqtt_rx72n.py", "--log-port", "fixture", "--reset-cmd", "reset", *extra]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(test_mqtt_rx72n, "monitor_uart", side_effect=Stop) as monitor, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
            test_mqtt_rx72n.main()
        return monitor.call_args.kwargs["reset_timeout"]

    def test_cli_passes_the_reset_limit_to_the_monitor(self):
        self.assertEqual(180.0, self.run_main())
        self.assertEqual(780.0, self.run_main("--reset-timeout", "780"))

    def test_cli_rejects_a_non_positive_reset_limit(self):
        for value in ("0", "-1"):
            with self.subTest(value=value), mock.patch.object(sys, "argv", [
                    "test_mqtt_rx72n.py", "--log-port", "fixture", "--reset-cmd", "reset", "--reset-timeout", value]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                test_mqtt_rx72n.main()

    def test_monitor_runs_the_reset_with_the_given_limit(self):
        with mock.patch.object(test_mqtt_rx72n, "open_serial_port", return_value=mock.Mock()), \
                mock.patch.object(test_mqtt_rx72n, "reset_device_via_command", side_effect=Stop) as reset, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
            test_mqtt_rx72n.monitor_uart("fixture", 921600, 0, reset_cmd="reset", reset_timeout=780.0)
        reset.assert_called_once_with("reset", 780.0)


class FleetObserverTests(unittest.TestCase):
    def run_main(self, *extra):
        argv = ["test_fleet_rx72n.py", "--log-port", "fixture", "--reset-cmd", "reset", *extra]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(test_fleet_rx72n, "monitor_uart", side_effect=Stop) as monitor, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
            test_fleet_rx72n.main()
        return monitor.call_args.kwargs["reset_timeout"]

    def test_cli_passes_the_reset_limit_to_every_attempt(self):
        self.assertEqual(180.0, self.run_main())
        self.assertEqual(780.0, self.run_main("--reset-timeout", "780"))

    def test_cli_rejects_a_non_positive_reset_limit(self):
        with mock.patch.object(sys, "argv", ["test_fleet_rx72n.py", "--reset-cmd", "reset", "--reset-timeout", "0"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            test_fleet_rx72n.main()

    def test_monitor_runs_the_reset_with_the_given_limit(self):
        with mock.patch.object(test_fleet_rx72n.serial, "Serial", return_value=mock.Mock()), \
                mock.patch.object(test_fleet_rx72n, "reset_device_via_command", side_effect=Stop) as reset, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
            test_fleet_rx72n.monitor_uart("fixture", 921600, 0, "reset", reset_timeout=780.0)
        reset.assert_called_once_with("reset", 780.0)


class OtaObserverTests(unittest.TestCase):
    def run_main(self, *extra):
        argv = ["test_ota.py", "--port", "fixture", "--reset-cmd", "reset", "--reset-after-open", *extra]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(test_ota, "list_renesas_ports", return_value=[]), \
                mock.patch.object(test_ota, "monitor_uart", side_effect=Stop) as monitor, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
            test_ota.main()
        return monitor.call_args.kwargs["reset_timeout"]

    def test_cli_passes_the_reset_limit_to_the_monitor(self):
        self.assertEqual(300.0, self.run_main())
        self.assertEqual(900.0, self.run_main("--reset-timeout", "900"))

    def test_cli_rejects_a_non_positive_reset_limit(self):
        with mock.patch.object(sys, "argv", ["test_ota.py", "--port", "fixture", "--reset-timeout", "0"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            test_ota.main()

    def test_monitor_runs_the_reset_with_the_given_limit_before_and_after_open(self):
        for after_open in (False, True):
            with self.subTest(reset_after_open=after_open), \
                    mock.patch.object(test_ota, "open_serial_port", return_value=mock.Mock()), \
                    mock.patch.object(test_ota.time, "sleep"), \
                    mock.patch.object(test_ota, "reset_device_via_command", side_effect=Stop) as reset, \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Stop):
                test_ota.monitor_uart("fixture", 115200, 0, reset_cmd="reset", reset_after_open=after_open,
                                      reset_timeout=900.0)
            reset.assert_called_once_with("reset", 900.0)


class Rx671OtaObserverTests(unittest.TestCase):
    def parse(self, *extra):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rsu = root / "baseline.rsu"
            rsu.write_bytes(b"x")
            return test_rx671_ota.parse_args([
                "--baseline-rsu", str(rsu), "--raw-log", str(root / "raw.log"),
                "--summary-json", str(root / "summary.json"), "--junit-output", str(root / "junit.xml"), *extra])

    def test_rfp_limit_keeps_the_host_default_and_accepts_a_longer_one(self):
        self.assertEqual(rx671_ota_host.DEFAULT_RFP_TIMEOUT, self.parse().rfp_timeout)
        self.assertEqual(120.0, rx671_ota_host.DEFAULT_RFP_TIMEOUT)
        self.assertEqual(720.0, self.parse("--rfp-timeout", "720").rfp_timeout)
        for value in ("0", "-1"):
            with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.parse("--rfp-timeout", value)

    def test_startup_reset_uses_the_rfp_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = self.parse("--rfp-timeout", "720")
            args.raw_log = Path(temporary) / "raw.log"
            transaction = test_rx671_ota.Rx671OtaTransaction(args)
            with mock.patch.object(test_rx671_ota, "run_checked") as run:
                transaction._perform_startup_reset(
                    mock.Mock(), rx671_ota_host.RfpConfig(auth_id="unit-test-auth-id"),
                    reason="whd_bringup_failed", phase="baseline_startup")
            close = getattr(transaction.raw_log, "close", None)
            if close:
                close()
        self.assertEqual(720.0, run.call_args.kwargs["timeout"])


if __name__ == "__main__":
    unittest.main()
