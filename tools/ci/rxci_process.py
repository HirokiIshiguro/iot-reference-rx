"""Run one command of the CI and leave none of its descendants behind (Issue #264).

subprocess.run() stops only the direct child at a timeout. On Windows the e2 studio
started below that child kept running and held the build folder open, so the next jobs
of the runner could not delete it. There the command runs in a Job Object that ends
together with this function, and also when this Python process itself is stopped.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "idt"))
import windows_build_job as windows_job  # noqa: E402

CREATE_SUSPENDED = 0x00000004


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
