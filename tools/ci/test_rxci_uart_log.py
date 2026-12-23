"""Log files of the UART tools stay in RAM while the tool runs (Issue #287)."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402
import rxci_benchmark_profiles  # noqa: E402
import rxci_process  # noqa: E402
from test_rxci_rx671_tsip_keys import board_module  # noqa: E402

# Prints where its output goes, and writes its own log and a second file next to it, as the UART tools do.
TOOL = """
import os, pathlib, sys, time
raw = pathlib.Path(sys.argv[sys.argv.index("--raw-log") + 1])
print(os.readlink("/proc/self/fd/1"), flush=True)
raw.write_text(str(raw))
raw.with_name("uart.attempt1.log").write_text("attempt 1")
if sys.argv[1] == "wait":
    time.sleep(60)
raise SystemExit(int(sys.argv[1]))
"""
# Runs a tool as a job does, with the SIGTERM handler of the board tests.
JOB = """
import pathlib, signal, subprocess, sys
sys.path.insert(0, sys.argv[1])
from rxci_process import logs_in_ram
signal.signal(signal.SIGTERM, lambda *_: sys.exit("cancelled"))
with logs_in_ram(sys.argv[3:], pathlib.Path(sys.argv[2])) as (command, output), output.open("wb") as stream:
    subprocess.run(command, stdout=stream)
"""


def folders_in_ram(pid):
    return list(rxci_process.RAM.glob(f"rxci-log-{pid}-*"))


class UartLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.log, self.raw = self.folder / "observe.log", self.folder / "ota" / "uart.log"

    def tool(self, mode):
        return [sys.executable, "-c", TOOL, mode, "--raw-log", str(self.raw)]

    def test_without_ram_the_logs_are_written_in_place(self):
        with mock.patch.object(rxci_process, "RAM", self.folder / "missing"):
            with rxci_process.logs_in_ram(self.tool("0"), self.log) as (command, output):
                self.assertEqual((self.tool("0"), self.log), (command, output))


@unittest.skipUnless(sys.platform == "linux" and rxci_process.RAM.is_dir(), "The logs go to /dev/shm only on Linux")
class RamLogTests(UartLogTests):
    def assert_logs_kept(self, pid=None):
        for path in (self.log, self.raw):
            self.assertRegex(path.read_text(), "^/dev/shm/rxci-log-")
        self.assertEqual("attempt 1", self.raw.with_name("uart.attempt1.log").read_text())
        self.assertEqual([], folders_in_ram(pid or os.getpid()))

    def run_board(self, mode, **options):
        board = object.__new__(board_module().Board)
        with mock.patch("builtins.print"):
            board.run(self.tool(mode), log=self.log, **options)

    def test_board_step_keeps_the_logs_after_success_failure_and_timeout(self):
        self.run_board("0")
        self.assert_logs_kept()
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_board("3")
        self.assert_logs_kept()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_board("wait", timeout=2)
        self.assert_logs_kept()

    def test_benchmark_step_appends_to_its_log(self):
        with self.assertRaisesRegex(RuntimeError, r"observe failed \(exit 3\)"):
            rxci_benchmark_profiles.invoke(self.folder, self.tool("3"), log=self.log)
        rxci_benchmark_profiles.invoke(self.folder, self.tool("0"), log=self.log)
        self.assertEqual(2, len(self.log.read_text().splitlines()))
        self.assert_logs_kept()

    def job(self):
        process = subprocess.Popen([sys.executable, "-c", JOB, str(rxci.HERE), str(self.log), *self.tool("wait")],
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 30
        while not list(rxci_process.RAM.glob(f"rxci-log-{process.pid}-*/*/uart.attempt1.log")):
            self.assertLess(time.monotonic(), deadline, "the tool did not start")
            time.sleep(0.05)
        return process

    def test_a_cancelled_job_keeps_the_logs(self):
        process = self.job()
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=30)
        self.assert_logs_kept(process.pid)

    def test_a_job_cancelled_during_the_copy_keeps_the_logs(self):
        def cancelled(*_):
            sys.exit("cancelled")

        write = Path.write_bytes

        def write_while_cancelled(path, data):
            signal.raise_signal(signal.SIGTERM)
            return write(path, data)

        self.addCleanup(signal.signal, signal.SIGTERM, signal.signal(signal.SIGTERM, cancelled))
        with mock.patch.object(Path, "write_bytes", write_while_cancelled):
            with self.assertRaisesRegex(SystemExit, "cancelled"):
                self.run_board("0")
        self.assertIs(cancelled, signal.getsignal(signal.SIGTERM))
        self.assert_logs_kept()

    def test_the_next_step_removes_what_a_killed_job_left(self):
        process = self.job()
        process.kill()
        process.wait(timeout=30)
        self.assertEqual(1, len(folders_in_ram(process.pid)))
        self.run_board("0")
        self.assertEqual([], folders_in_ram(process.pid))

    def test_a_blocked_disk_does_not_stop_the_tool(self):
        os.mkfifo(self.log)  # Opening it for writing blocks until somebody reads it, like a stalled card.
        done = self.folder / "done"
        source = f"print('line'); open({str(done)!r}, 'w').close()"
        step = threading.Thread(target=rxci_benchmark_profiles.invoke, daemon=True,
                                args=(self.folder, [sys.executable, "-c", source]), kwargs={"log": self.log})
        step.start()
        deadline = time.monotonic() + 30
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(done.exists(), "the tool waited for the disk")
        step.join(timeout=1)
        self.assertTrue(step.is_alive(), "the copy to the disk did not wait")
        self.assertEqual("line\n", self.log.read_text())
        step.join(timeout=30)
        self.assertFalse(step.is_alive())


if __name__ == "__main__":
    unittest.main()
