"""Replay the UART log of CK-RX65N: one failed connection is one failure, however many lines it logs."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

TOOL = Path(__file__).resolve().parents[1] / "bg96_bootloader_integration.py"
serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = OSError
serial_stub.__path__ = []
tools_stub = types.ModuleType("serial.tools")
tools_stub.__path__ = []
tools_stub.list_ports = types.ModuleType("serial.tools.list_ports")
STUBS = {"serial": serial_stub, "serial.tools": tools_stub, "serial.tools.list_ports": tools_stub.list_ports}
spec = importlib.util.spec_from_file_location("bg96_attempts_subject", TOOL)
bg96 = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {**STUBS, spec.name: bg96}), patch.object(sys, "path", [str(TOOL.parent), *sys.path]):
    spec.loader.exec_module(bg96)

START = "[MQTT] [INFO] Creating a TLS connection to broker.example.com:8883.\n"
# The two lines of one attempt, as in job 122459.
FAILED = ("[MQTT] [ERROR] Failed to connect to server: DNS resolution failed: Hostname=broker.example.com.\n"
          "[MQTT] [ERROR] Failed to connect to broker.example.com with error -6.\n")
PASSED = "Successfully subscribed to topic\nSuccessfully sent QoS\nReceived incoming publish message Task 0 publishing message 0\n"


class FakePort:
    in_waiting = 0

    def __init__(self, text):
        self.chunks = [line.encode() for line in text.splitlines(keepends=True)]

    def read(self, _size):
        return self.chunks.pop(0) if self.chunks else b""


class Bg96AttemptTests(unittest.TestCase):
    def verify(self, log):
        with patch.object(bg96, "write_serial_text"), contextlib.redirect_stdout(io.StringIO()):
            bg96.verify_app_mqtt(FakePort("Start PubSub Demo Task\n" + log), 1, 1, True)

    def test_two_failed_attempts_may_still_recover(self):
        self.verify((START + FAILED) * 2 + START + PASSED)

    def test_the_third_failed_attempt_ends_the_test(self):
        with self.assertRaisesRegex(RuntimeError, "MQTT connect failed 3 times"):
            self.verify((START + FAILED) * 3 + START + PASSED)

    def test_an_error_without_the_start_line_counts(self):
        with self.assertRaisesRegex(RuntimeError, "MQTT connect failed 3 times"):
            self.verify(FAILED + (START + FAILED) * 2 + PASSED)


if __name__ == "__main__":
    unittest.main()
