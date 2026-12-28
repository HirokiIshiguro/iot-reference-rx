"""Run one command of the CI, leave none of its descendants behind (Issue #264), and stop it only when it hangs.

subprocess.run() stops only the direct child at a timeout. On Windows the e2 studio
started below that child kept running and held the build folder open, so the next jobs
of the runner could not delete it. There the command runs in a Job Object that ends
together with this function, and also when this Python process itself is stopped.

A busy PC takes longer for every build. Limits on the time of the steps stopped builds that were going on (Issue
#305), so on Windows a command without a timeout is watched: it ends when it and all it started stand still. The
limit of the CI job is left for a command that loops for ever.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "idt"))
import windows_build_job as windows_job  # noqa: E402
from rxci_runner import START_WAIT_SECONDS  # noqa: E402

# Longer than a build may wait for the memory of the PC without a sign of life.
STILL_SECONDS = START_WAIT_SECONDS + 900
CHECK_SECONDS = 5
# An idle Java VM uses some CPU time too. A build that goes on uses more than this share of one CPU, or reads or writes.
IDLE_CPU = 0.01
CREATE_SUSPENDED = 0x00000004
RAM = Path("/dev/shm")
# Options that name a log file of a UART tool. A tool that only reads its --log gets the same content.
LOG_OPTIONS = ("--output-log", "--raw-log", "--log")


class StoodStill(RuntimeError):
    """The command was stopped because nothing happened any more."""


class BasicAndIoAccounting(ctypes.Structure):
    _fields_ = [("basic", windows_job.Accounting), ("io", windows_job.IoCounters)]


def _used(kernel, job) -> tuple[float, int]:
    """The CPU time in seconds and the number of reads and writes of a job, with the processes that have ended."""
    info = BasicAndIoAccounting()
    windows_job._checked(kernel.QueryInformationJobObject(job, 8, ctypes.byref(info), ctypes.sizeof(info), None))
    return (info.basic.total_user + info.basic.total_kernel) / 1e7, info.io.read_ops + info.io.write_ops


class Standstill:
    """Whether a command stands still. step() is called every CHECK_SECONDS.

    It counts its calls and does not look at the clock: while the PC is too busy to run this program, no time passes.
    """

    def __init__(self):
        self.steps = STILL_SECONDS / CHECK_SECONDS
        self.cpu_needed = STILL_SECONDS * IDLE_CPU
        self.waited = 0
        self.last = None

    def step(self, cpu: float, transfers: int) -> bool:
        if self.last is None or transfers != self.last[1] or cpu - self.last[0] >= self.cpu_needed:
            self.last = (cpu, transfers)
            self.waited = 0
            return False
        self.waited += 1
        return self.waited >= self.steps


def _wait(kernel, job, process) -> int:
    watch = Standstill()
    while True:
        with contextlib.suppress(subprocess.TimeoutExpired):
            return process.wait(timeout=CHECK_SECONDS)
        if watch.step(*_used(kernel, job)):
            # The command is not named here: its arguments can be private.
            raise StoodStill(f"Stopped: no read, no write and next to no CPU time for {STILL_SECONDS / 60:g} minutes")


@contextlib.contextmanager
def sigterm_deferred():
    """Handle a SIGTERM that arrives inside this block only after the block has finished."""
    if threading.current_thread() is not threading.main_thread():  # Python runs signal handlers only there.
        yield
        return
    received = []
    previous = signal.signal(signal.SIGTERM, lambda number, _frame: received.append(number))
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)
        if received:
            signal.raise_signal(signal.SIGTERM)


@contextlib.contextmanager
def logs_in_ram(command: list, log: Path):
    """Yield the command and its output file with every log file moved to RAM; copy them back at the end.

    The UART tools read the port and write their logs in the same loop. The microSD card of a runner
    can block a write for seconds, and the port is not read meanwhile (Issue #287). Without /dev/shm
    the logs are written in place.
    """
    command = list(command)
    if os.name == "nt" or not RAM.is_dir():
        yield command, log
        return
    for folder in RAM.glob("rxci-log-*"):
        if not Path("/proc", folder.name.split("-")[2]).exists():  # Its job was killed before it could tidy up.
            shutil.rmtree(folder, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=f"rxci-log-{os.getpid()}-", dir=RAM) as ram:
        origins = {}

        def move(path: Path) -> Path:
            folder = Path(ram, str(len(origins)))
            folder.mkdir()
            origins[folder] = path.parent
            if path.is_file():
                shutil.copyfile(path, folder / path.name)
            return folder / path.name

        output = move(log)
        for index, option in enumerate(command[:-1]):
            if option in LOG_OPTIONS:
                command[index + 1] = str(move(Path(command[index + 1])))
        try:
            yield command, output
        finally:
            with sigterm_deferred():  # The only copy is in RAM until this loop ends.
                for folder, origin in origins.items():
                    origin.mkdir(parents=True, exist_ok=True)
                    for path in folder.iterdir():  # A tool may add files, such as one log per attempt.
                        (origin / path.name).write_bytes(path.read_bytes())


def run_tree(command: list, *, timeout: float | None = None, check: bool = False, pass_fds=(),
             **options) -> subprocess.CompletedProcess:
    """subprocess.run() without captured output.

    On Windows it also stops every descendant. Without a timeout, StoodStill ends a command that hangs. The command
    runs below the normal priority, and so does all it starts: the PC also serves its user and jobs with a board.
    """
    if os.name != "nt":
        return subprocess.run(command, timeout=timeout, check=check, pass_fds=pass_fds, **options)
    kernel = windows_job._kernel()
    job = windows_job._checked(kernel.CreateJobObjectW(None, None))
    try:
        limits = windows_job.ExtendedLimits()
        limits.basic.flags = 0x00002000  # KILL_ON_JOB_CLOSE
        windows_job._checked(kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        # Suspended until it is in the job: a child started before that would stay outside.
        process = subprocess.Popen(command, **options,
                                   creationflags=CREATE_SUSPENDED | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        try:
            handle = ctypes.c_void_p(int(process._handle))
            windows_job._checked(kernel.AssignProcessToJobObject(job, handle))
            if status := ctypes.WinDLL("ntdll").NtResumeProcess(handle):
                raise OSError(f"NtResumeProcess failed (0x{status & 0xffffffff:08x})")
            code = _wait(kernel, job, process) if timeout is None else process.wait(timeout=timeout)
        finally:
            process.kill()  # Needed only when the process did not get into the job.
            windows_job._checked(kernel.TerminateJobObject(job, 1))
            if not windows_job._wait_idle(kernel, job):
                print("rxci: processes started by this command are still running after 10 s", flush=True)
            process.wait()
    finally:
        kernel.CloseHandle(job)
    if check and code:
        raise subprocess.CalledProcessError(code, command)
    return subprocess.CompletedProcess(command, code)
