"""The reset after the activation may wait for the host-wide rfp-cli lock; the OTA observation keeps its full time."""
from __future__ import annotations

import argparse
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the tools import each other by module name
import bg96_ota_monitor  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Port:
    """Sends the download at 400 s, as a slow cellular download does, and the new version 5 s after the reset."""

    BEFORE = (b"Received OTA Job.\r\nStarting The Download.\r\nDownloaded block 1 of 1.\r\n"
              b"Close file event Received\r\nActivate Image event Received\r\n")
    AFTER = (b"Application version 0.9.3\r\n"
             b"New image has higher version than current image, accepted!\r\n")

    def __init__(self, clock):
        self.clock = clock
        self.pending = [self.BEFORE]
        self.reset_at = None
        self.in_waiting = 0

    def reset_input_buffer(self):
        pass

    def read(self, _size):
        self.clock.now += 0.05
        if self.pending and self.clock.now >= 400:
            return self.pending.pop(0)
        if self.reset_at is not None and self.clock.now >= self.reset_at + 5 and self.AFTER:
            data, self.AFTER = self.AFTER, b""
            return data
        return b""


def run(lock_wait):
    clock, args = Clock(), argparse.Namespace(timeout=900, activate_reset_delay=15, expected_version="0.9.3",
                                              uart_port="fixture", raw_log=None)
    port = Port(clock)
    calls = []

    def rfp(_args, _command):
        calls.append(clock.now)
        if len(calls) == 2:   # the reset after the activation
            clock.now += lock_wait
            port.reset_at = clock.now

    with mock.patch.object(bg96_ota_monitor, "time", clock), mock.patch.object(bg96_ota_monitor, "run_rfp", rfp), \
            mock.patch.object(bg96_ota_monitor, "write_serial_text"), contextlib.redirect_stdout(io.StringIO()):
        summary = bg96_ota_monitor.monitor_once(args, port, 1)
    return summary, calls


class ActivationResetWaitTests(unittest.TestCase):
    def test_the_lock_wait_of_the_reset_does_not_shorten_the_observation(self):
        for lock_wait in (0, 500, 600):
            with self.subTest(lock_wait=lock_wait):
                summary, calls = run(lock_wait)
                self.assertEqual(2, len(calls))
                self.assertTrue(summary["success"], summary)
                self.assertIn("0.9.3", summary["versions_seen"])

    def test_the_observation_still_ends_at_its_limit_when_nothing_comes(self):
        clock, port = Clock(), mock.Mock(in_waiting=0)
        port.read.side_effect = lambda _size: b""
        args = argparse.Namespace(timeout=900, activate_reset_delay=15, expected_version="0.9.3",
                                  uart_port="fixture", raw_log=None)
        with mock.patch.object(bg96_ota_monitor, "time", clock), mock.patch.object(bg96_ota_monitor, "run_rfp"), \
                contextlib.redirect_stdout(io.StringIO()):
            summary = bg96_ota_monitor.monitor_once(args, port, 1)
        self.assertFalse(summary["success"])
        self.assertAlmostEqual(900, summary["duration_seconds"], delta=1)


if __name__ == "__main__":
    unittest.main()
