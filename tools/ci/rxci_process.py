"""Run one command of the CI and leave none of its descendants behind (Issue #264).

subprocess.run() stops only the direct child at a timeout. On Windows the e2 studio
started below that child kept running and held the build folder open, so the next jobs
of the runner could not delete it. There the command runs in a Job Object that ends
together with this function, and also when this Python process itself is stopped.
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

CREATE_SUSPENDED = 0x00000004
RAM = Path("/dev/shm")
# Options that name a log file of a UART tool. A tool that only reads its --log gets the same content.
LOG_OPTIONS = ("--output-log", "--raw-log", "--log")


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
    """subprocess.run() without captured output; on Windows it also stops every descendant."""
    if os.name != "nt":
        return subprocess.run(command, timeout=timeout, check=check, pass_fds=pass_fds, **options)
    kernel = windows_job._kernel()
    job = windows_job._checked(kernel.CreateJobObjectW(None, None))
    try:
        limits = windows_job.ExtendedLimits()
        limits.basic.flags = 0x00002000  # KILL_ON_JOB_CLOSE
        windows_job._checked(kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        # Suspended until it is in the job: a child started before that would stay outside.
        process = subprocess.Popen(command, creationflags=CREATE_SUSPENDED, **options)
        try:
            handle = ctypes.c_void_p(int(process._handle))
            windows_job._checked(kernel.AssignProcessToJobObject(job, handle))
            if status := ctypes.WinDLL("ntdll").NtResumeProcess(handle):
                raise OSError(f"NtResumeProcess failed (0x{status & 0xffffffff:08x})")
            code = process.wait(timeout=timeout)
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
