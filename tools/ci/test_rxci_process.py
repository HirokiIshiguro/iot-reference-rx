"""rxci_process.run_tree with real child and grandchild processes (Issue #264)."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci_benchmark_profiles  # noqa: E402
import rxci_build  # noqa: E402
from rxci_process import run_tree  # noqa: E402

# Starts a grandchild at once, writes both process IDs, then waits argv[2] seconds.
# The grandchild inherits the output of the child, as e2 studio does.
CHILD = """
import json, os, pathlib, subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
marker = pathlib.Path(sys.argv[1])
marker.with_suffix(".tmp").write_text(json.dumps([os.getpid(), grandchild.pid]))
os.replace(marker.with_suffix(".tmp"), marker)
time.sleep(float(sys.argv[2]))
"""
CONTROLLER = "import sys; sys.path.insert(0, sys.argv[1]); from rxci_process import run_tree; run_tree(sys.argv[2:])"


class CommandTests(unittest.TestCase):
    def test_exit_code_and_timeout_are_those_of_subprocess_run(self):
        failing = [sys.executable, "-c", "raise SystemExit(3)"]
        self.assertEqual(3, run_tree(failing).returncode)
        with self.assertRaises(subprocess.CalledProcessError) as raised:
            run_tree(failing, check=True, timeout=60)
        self.assertEqual((3, failing), (raised.exception.returncode, raised.exception.cmd))
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            run_tree([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.5)
        self.assertAlmostEqual(0.5, raised.exception.timeout, places=1)

    def test_folder_environment_and_log_reach_the_command(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "command.log"
            source = "import os; print(os.path.basename(os.getcwd()), os.environ['RXCI_FIXTURE'])"
            rxci_benchmark_profiles.invoke(Path(directory), [sys.executable, "-c", source], log=log,
                                           env={**os.environ, "RXCI_FIXTURE": "value"})
            self.assertEqual(f"{Path(directory).name} value", log.read_text().strip())


@unittest.skipUnless(os.name == "nt", "Windows leaves grandchildren behind; the Job Object is used only there")
class GrandchildTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.marker = self.folder / "pids.json"

    def command(self, seconds):
        return [sys.executable, "-c", CHILD, str(self.marker), str(seconds)]

    def assert_stopped(self):
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        for pid in json.loads(self.marker.read_text()):
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if handle:
                self.addCleanup(kernel.CloseHandle, handle)
                self.assertEqual(0, kernel.WaitForSingleObject(handle, 5000), f"process {pid} is still running")

    def test_build_timeout_stops_the_grandchild(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            rxci_build.run(self.command(120), timeout=5)
        self.assertLess(time.monotonic() - started, 30)
        self.assert_stopped()

    def test_benchmark_timeout_stops_the_grandchild_and_releases_the_log(self):
        log = self.folder / "build.log"
        with self.assertRaisesRegex(RuntimeError, "^build timed out$"):
            rxci_benchmark_profiles.invoke(self.folder, self.command(120), log=log, timeout=5)
        self.assert_stopped()
        log.unlink()

    def test_a_grandchild_left_by_a_finished_command_is_stopped(self):
        rxci_build.run(self.command(0), timeout=60)
        self.assert_stopped()

    def test_stopping_this_python_process_stops_the_grandchild(self):
        controller = subprocess.Popen([sys.executable, "-c", CONTROLLER, str(Path(__file__).resolve().parent),
                                       *self.command(120)])
        try:
            deadline = time.monotonic() + 30
            while not self.marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(self.marker.exists(), "the child did not start")
        finally:
            controller.kill()
            controller.wait()
        self.assert_stopped()


if __name__ == "__main__":
    unittest.main()
