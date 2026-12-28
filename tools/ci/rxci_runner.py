"""Manage temporary directories and disk capacity on the Windows build runner."""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time

MIN_FREE_BYTES = 50_000_000_000
CACHE_MAX_BYTES = 2_000_000_000
CACHE_LOCK_TIMEOUT = 600
STALE_SECONDS = 6 * 60 * 60
# Before each start of e2 studio, a CI build waits this long, at most, until the PC has the memory for it
# (StartWaitSeconds of tools/rx_e2studio_cli.ps1). The limits of the build scripts and of the build jobs come on top.
START_WAIT_SECONDS = 1800
# The CI-owned roots below the Windows runner's builds_dir are defined once in tests.json.
_REGISTRY = json.loads((Path(__file__).resolve().parent / "tests.json").read_text(encoding="utf-8"))
WORKSPACE_ROOT = Path(_REGISTRY["workspace_root"])
TEMP_ROOT = Path(_REGISTRY["temp_root"])
del _REGISTRY
# Transition (#270): before the move, CI used the Codex agent's own folders. The sweep keeps
# removing CI-named leftovers there and touches nothing else. Remove these roots, the
# "legacy_ws" location and their use in sweep_runner once both folders hold no CI entries.
LEGACY_WORKSPACE_ROOT = Path("C:/ai/codex/ws")
LEGACY_TEMP_ROOT = Path("C:/ai/codex/tmp")
CELLULAR_TEMP_ROOT = Path("C:/Temp")
CACHE_KEY = r"[0-9a-f]{40}"
OWN_WORK = re.compile(r"(?:rxci|rxbench)-(?P<job>[0-9]+)-[a-z0-9_-]+")

# Match only job-private directories verified in the CI definitions or job history.
# Shared benchmark sources and Runner checkouts can outlive a single job.
CACHE_STAGING = rf"{CACHE_KEY}\.[0-9]+\.tmp"
SWEEP_NAMES = {
    "ws": (
        OWN_WORK,
        re.compile(r"rx65n-benchmark-(?:app|normal)-[0-9]+"),
        re.compile(r"(?:normal-boot|rx72n-sw-normal|rx72n-normal|benchmark-190|tmb13-normal-private|"
                   r"rx671-software-normal|rx671-benchmark-normal|rx671-tsip-ota)-[0-9]+-[0-9]+"),
        re.compile(r"rx671-(?:software|tsip)-benchmark_[0-9]+_[0-9]+(?:_[a-zA-Z0-9_-]+)?"),
    ),
    "tmp": (
        re.compile(r"rx65n-benchmark-normal-[0-9]+"),
        re.compile(r"(?:normal-boot|rx72n-sw-normal|rx72n-normal|tmb13-input|tmb13-normal-public|"
                   r"rx671-benchmark-normal)-[0-9]+-[0-9]+"),
        re.compile(r"rx671-software-normal-[0-9]+-[0-9]+(?:-[a-zA-Z0-9_-]+)?"),
    ),
    "cache": (re.compile(CACHE_STAGING),),
    "cellular_temp": (re.compile(r"rct_[0-9]+_[0-9]+"),),
    "runner_temp": (re.compile(r"rx72n-mbedtls-project-[0-9]+"),),
}
# The old workspace root also holds the whole build cache of before the move.
SWEEP_NAMES["legacy_ws"] = (*SWEEP_NAMES["ws"], re.compile(r"rxci-build-cache"))



def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def plain_directory(path: Path) -> os.stat_result:
    """Refuse links in the path, including junctions and the workspace root."""
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError(f"Not a plain directory: {path.name}")
    return info


def last_update(info: os.stat_result) -> float:
    # Windows copy tools can preserve mtime even when creating a new tree.
    return max(info.st_mtime, getattr(info, "st_birthtime", info.st_ctime))


def tree_metadata(path: Path) -> tuple[int, float]:
    newest = last_update(plain_directory(path))
    pending = [path]
    total = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if is_link(info):
                    raise OSError("The directory contains a link or junction")
                newest = max(newest, last_update(info))
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                else:
                    total += info.st_size
    return total, newest


def tree_bytes(path: Path) -> int:
    return tree_metadata(path)[0]


def remove_readonly(function, path, error) -> None:
    if function not in (os.unlink, os.rmdir) or not isinstance(error, PermissionError):
        raise error
    info = os.lstat(path)
    if is_link(info) or info.st_mode & stat.S_IWRITE or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def remove_directory(path: Path, *, older_than: float | None = None) -> bool:
    """Remove a verified CI directory, including read-only files on Windows."""
    path = Path(os.path.abspath(path))
    try:
        if older_than is not None and last_update(plain_directory(path)) > older_than:
            return False
        _, newest = tree_metadata(path)
        if older_than is not None and newest > older_than:
            return False
        # onerror keeps compatibility with Python 3.10/3.11 on build hosts.
        shutil.rmtree(path, onerror=lambda fn, file, exc: remove_readonly(fn, file, exc[1]))
    except FileNotFoundError:
        if path.exists():
            raise
        return False
    return True


def cleanup(path: Path, *, older_than: float | None = None) -> bool:
    try:
        return remove_directory(path, older_than=older_than)
    except OSError as error:
        print(f"Windows build cleanup deferred for {path.name}: {type(error).__name__}", flush=True)
        return False


def git_bash_temp() -> Path | None:
    """Return the folder that Git Bash maps /tmp to, or None when Git Bash cannot tell.

    Git for Windows mounts /tmp at the TEMP of the first Git Bash process of the user and keeps
    that mount while any Git Bash process of the user runs. When the first one starts inside a
    job, /tmp stays at the job's temporary directory after the job ends (#272).
    """
    git = shutil.which("git")
    if not git:
        return None
    for top in list(Path(git).resolve().parents)[:3]:
        cygpath = top / "usr" / "bin" / "cygpath.exe"
        if cygpath.is_file():
            break
    else:
        return None
    try:
        result = subprocess.run([str(cygpath), "-w", "/tmp"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    folder = result.stdout.strip()
    if result.returncode != 0 or not folder:
        return None
    return Path(os.path.abspath(folder))


def long_name(path: Path) -> Path:
    """Return path with 8.3 short names expanded, as far as Windows can tell."""
    path = Path(path).resolve()
    if os.name != "nt":
        return path
    import ctypes

    # resolve() keeps short names when it cannot open the folder (for example, access denied).
    # GetLongPathNameW only needs to list the parent folders.
    buffer = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.kernel32.GetLongPathNameW(str(path), buffer, len(buffer)):
        return Path(buffer.value)
    return path


def same_folder(one: Path, other: Path) -> bool:
    try:
        first, second = os.stat(one), os.stat(other)
    except OSError:
        return False
    # Windows reports st_ino 0 when it can read only the directory entry; that proves nothing.
    return first.st_ino != 0 and (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def holds(path: Path, inner: Path | None) -> bool:
    """Tell whether removing path would remove inner, also when one of them uses 8.3 short names."""
    if inner is None:
        return False
    path, inner = long_name(path), long_name(inner)
    if inner == path or path in inner.parents:
        return True
    # Fall back to file identity when the names still differ.
    return any(same_folder(path, folder) for folder in (inner, *inner.parents))


def job_workspace(registry: dict, name: str) -> Path:
    return Path(registry["workspace_root"]) / f"rxci-{os.environ.get('CI_JOB_ID', 'local')}-{name}"


def job_id() -> str:
    value = os.environ.get("CI_JOB_ID", "")
    if not re.fullmatch(r"[0-9]+", value):
        raise SystemExit("Windows build directory management requires a numeric CI_JOB_ID.")
    return value


def check_free_space(*paths: Path) -> None:
    drives = set()
    for path in paths:
        root = Path(path.anchor)
        if root in drives:
            continue
        drives.add(root)
        free = shutil.disk_usage(root).free
        if free < MIN_FREE_BYTES:
            raise SystemExit(
                f"Windows build stopped: {root} has {free / 1e9:.1f} GB free. "
                f"At least {MIN_FREE_BYTES / 1e9:.0f} GB is required before starting e2 studio or fetching build dependencies."
            )


def sweep(roots, *, now: float, keep: Path | None = None) -> int:
    cutoff = now - STALE_SECONDS
    removed = 0
    for location, root in roots:
        try:
            plain_directory(root)
            for path in root.iterdir():
                if any(name.fullmatch(path.name) for name in SWEEP_NAMES[location]):
                    if holds(path, keep):
                        print(f"Windows runner sweep kept {path.name}: Git Bash maps /tmp there.", flush=True)
                        continue
                    removed += cleanup(path, older_than=cutoff)
        except FileNotFoundError:
            continue
        except OSError as error:
            print(f"Windows runner sweep skipped {location}: {type(error).__name__}.", flush=True)
    return removed


def sweep_runner(root: Path) -> None:
    roots = [("ws", root), ("tmp", TEMP_ROOT), ("cache", root / "rxci-build-cache"),
             ("cellular_temp", CELLULAR_TEMP_ROOT),
             # Transition (#270): remove after the old Codex folders hold no CI entries.
             ("legacy_ws", LEGACY_WORKSPACE_ROOT), ("tmp", LEGACY_TEMP_ROOT)]
    if runner_temp := os.environ.get("TEMP"):
        temporary = Path(runner_temp)
        excluded = {Path("C:/ai/claude"), Path("C:/Renesas")}
        if (temporary.is_absolute() and temporary != Path(temporary.anchor)
                and not excluded.intersection((temporary, *temporary.parents))):
            roots.append(("runner_temp", temporary))
    removed = sweep(roots, now=time.time(), keep=git_bash_temp())
    print(f"Windows runner sweep removed {removed} directories.")


@contextlib.contextmanager
def cache_lock(folder: Path, timeout: float | None = CACHE_LOCK_TIMEOUT):
    """Keep restore, replacement and eviction mutually exclusive across build lanes.

    Without a timeout it waits for as long as another job has the lock. Windows takes it back from a job that ends."""
    folder.mkdir(exist_ok=True)
    plain_directory(folder)
    lock = folder / ".lock"
    try:
        info = lock.lstat()
    except FileNotFoundError:
        pass
    else:
        if is_link(info) or not stat.S_ISREG(info.st_mode):
            raise OSError("The build cache lock is not a plain file")
    with lock.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            from msvcrt import LK_NBLCK, locking

            deadline = time.monotonic() + (float("inf") if timeout is None else timeout)
            while True:
                try:
                    locking(stream.fileno(), LK_NBLCK, 1)
                except OSError as error:
                    if error.errno != errno.EACCES:
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timed out after {timeout}s waiting for build cache lock: {lock}"
                        ) from error
                    time.sleep(min(1, remaining))
                else:
                    break
        else:
            from fcntl import LOCK_EX, flock
            flock(stream.fileno(), LOCK_EX)
        yield


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "cleanup", "sweep"))
    args = parser.parse_args()
    if os.name != "nt" or os.environ.get("GITLAB_CI") != "true":
        raise SystemExit("This command is for Windows GitLab build jobs.")
    job = job_id()
    root = WORKSPACE_ROOT
    # Create only the CI root; a missing builds_dir is a runner setup error.
    root.mkdir(exist_ok=True)
    plain_directory(root)
    if args.action == "sweep":
        sweep_runner(root)
    elif args.action == "prepare":
        check_free_space(root, Path.cwd())
        temporary = root / f"rxci-{job}-temp"
        temporary.mkdir(exist_ok=True)
        plain_directory(temporary)
        print(temporary)
    else:
        keep = git_bash_temp()
        for path in root.iterdir():
            match = OWN_WORK.fullmatch(path.name)
            if match and match["job"] == job and path.is_dir():
                if holds(path, keep):
                    # The sweep removes it once /tmp points elsewhere and it has aged.
                    print(f"Windows build cleanup kept {path.name}: Git Bash maps /tmp there.", flush=True)
                    continue
                cleanup(path)
        cache = root / "rxci-build-cache"
        if cache.is_dir():
            plain_directory(cache)
            for path in cache.glob(f"*.{job}.tmp"):
                if re.fullmatch(CACHE_STAGING, path.name):
                    cleanup(path)


if __name__ == "__main__":
    main()
