"""Manage temporary directories and disk capacity on the Windows build runner."""

from __future__ import annotations

import argparse
import contextlib
from datetime import datetime
import errno
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

SWEEP_API = "https://gitlab.saffti.jp/api/v4"
MIN_FREE_BYTES = 50_000_000_000
CACHE_MAX_BYTES = 2_000_000_000
CACHE_LOCK_TIMEOUT = 600
STALE_SECONDS = 6 * 60 * 60
WORKSPACE_ROOT = Path("C:/ai/codex/ws")
TEMP_ROOT = Path("C:/ai/codex/tmp")
CELLULAR_TEMP_ROOT = Path("C:/Temp")
CACHE_KEY = r"[0-9a-f]{40}"
OWN_WORK = re.compile(r"(?:rxci|rxbench)-(?P<job>[0-9]+)-[a-z0-9_-]+")

# Only prefixes checked against the creating project's CI definition or job history.
# The shared benchmark source has a pipeline lifetime and its own retire job.
BENCHMARK_WORK = (
    ("ws", 178, r"rx72n-sw-normal"),
    ("ws", 142, r"rx72n-normal"),
    ("ws", 190, r"(?:benchmark-190|tmb13-normal-private)"),
    ("ws", 212, r"rx671-software-benchmark"),
    ("ws", 212, r"rx671-software-normal"),
    ("ws", 221, r"rx671-tsip-benchmark"),
    ("ws", 221, r"rx671-(?:benchmark-normal|tsip-ota)"),
    ("tmp", 178, r"rx72n-sw-normal"),
    ("tmp", 142, r"rx72n-normal"),
    ("tmp", 190, r"tmb13-(?:input|normal-public)"),
    ("tmp", 212, r"rx671-software-normal"),
    ("tmp", 221, r"rx671-benchmark-normal"),
)
TERMINAL = {"success", "failed", "canceled"}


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


def tree_bytes(path: Path) -> int:
    plain_directory(path)
    pending = [path]
    total = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if is_link(info):
                    raise OSError("The directory contains a link or junction")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                else:
                    total += info.st_size
    return total


def remove_readonly(function, path, error) -> None:
    if function not in (os.unlink, os.rmdir) or not isinstance(error, PermissionError):
        raise error
    info = os.lstat(path)
    if is_link(info) or info.st_mode & stat.S_IWRITE or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def remove_directory(path: Path) -> None:
    """Remove a verified CI directory, including read-only files on Windows."""
    path = Path(os.path.abspath(path))
    try:
        tree_bytes(path)
        # onerror keeps compatibility with Python 3.10/3.11 on build hosts.
        shutil.rmtree(path, onerror=lambda fn, file, exc: remove_readonly(fn, file, exc[1]))
    except FileNotFoundError:
        if path.exists():
            raise


def cleanup(path: Path) -> bool:
    try:
        remove_directory(path)
        return True
    except OSError as error:
        print(f"Windows build cleanup deferred for {path.name}: {type(error).__name__}", flush=True)
        return False


def job_workspace(registry: dict, name: str) -> Path:
    return Path(registry["workspace_root"]) / f"rxci-{os.environ.get('CI_JOB_ID', 'local')}-{name}"


def job_id() -> str:
    value = os.environ.get("CI_JOB_ID", "")
    if not re.fullmatch(r"[0-9]+", value):
        raise SystemExit("Windows build directory management requires a numeric CI_JOB_ID.")
    return value


def project_id() -> int:
    return int(os.environ["CI_PROJECT_ID"])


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


def candidate(name: str, location: str, parent_project: int) -> tuple[int, int, int | None] | None:
    """Return the owning project, job and (when encoded) pipeline."""
    if location == "cache":
        match = re.fullmatch(rf"{CACHE_KEY}\.([0-9]+)\.tmp", name)
        return (parent_project, int(match[1]), None) if match else None
    if location == "ws":
        if match := OWN_WORK.fullmatch(name):
            return parent_project, int(match["job"]), None
        if match := re.fullmatch(r"rx65n-benchmark-(?:app|normal)-([0-9]+)", name):
            return 146, int(match[1]), None
    if location == "tmp":
        if match := re.fullmatch(r"rx65n-benchmark-normal-([0-9]+)", name):
            return 146, int(match[1]), None
    if location in ("ws", "tmp"):
        if match := re.fullmatch(r"normal-boot-([0-9]+)-([0-9]+)", name):
            return parent_project, int(match[2]), int(match[1])
    if location == "cellular_temp":
        match = re.fullmatch(r"rct_([0-9]+)_([0-9]+)", name)
        return (234, int(match[2]), int(match[1])) if match else None
    if location == "runner_temp":
        match = re.fullmatch(r"rx72n-mbedtls-project-([0-9]+)", name)
        return (178, int(match[1]), None) if match else None
    for root, project, prefix in BENCHMARK_WORK:
        if root != location:
            continue
        separator = "_" if prefix in ("rx671-software-benchmark", "rx671-tsip-benchmark") else "-"
        suffix = r"(?:_[a-zA-Z0-9_-]+)?" if separator == "_" else ""
        if location == "tmp" and prefix == "rx671-software-normal":
            suffix = r"(?:-[a-zA-Z0-9_-]+)?"
        match = re.fullmatch(rf"{prefix}{separator}([0-9]+){separator}([0-9]+){suffix}", name)
        if match:
            return project, int(match[2]), int(match[1])
    return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_job(token: str, project: int, job: int) -> dict:
    url = f"{SWEEP_API}/projects/{project}/jobs/{job}"
    opener = build_opener(NoRedirect())
    try:
        with opener.open(Request(url, headers={"PRIVATE-TOKEN": token}), timeout=5) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return {}
        raise


def sweep(roots, parent_project: int, lookup, *, now: float) -> int:
    seen = {}
    removed = 0
    for location, root in roots:
        try:
            plain_directory(root)
        except FileNotFoundError:
            continue
        for path in root.iterdir():
            owner = candidate(path.name, location, parent_project)
            if owner is None:
                continue
            try:
                info = plain_directory(path)
            except OSError:
                continue
            if max(info.st_mtime, getattr(info, "st_birthtime", info.st_ctime)) > now - STALE_SECONDS:
                continue
            project, job, pipeline = owner
            if (project, job) not in seen:
                seen[project, job] = lookup(project, job)
            data = seen[project, job]
            finished_at = data.get("finished_at")
            if (data.get("id") == job and data.get("status") in TERMINAL and finished_at
                    and datetime.fromisoformat(finished_at.replace("Z", "+00:00")).timestamp() <= now - STALE_SECONDS
                    and (pipeline is None or (data.get("pipeline") or {}).get("id") == pipeline)):
                removed += cleanup(path)
    return removed


def sweep_runner(root: Path) -> None:
    token = os.environ.get("RXCI_RUNNER_SWEEP_READ_TOKEN")
    if not token:
        print("Windows runner sweep skipped: RXCI_RUNNER_SWEEP_READ_TOKEN is not configured. Job cleanup is still enabled.")
        return
    if os.environ.get("CI_API_V4_URL", "").rstrip("/") != SWEEP_API:
        raise SystemExit("Windows runner sweep requires the OSS GitLab API.")
    roots = [("ws", root), ("tmp", TEMP_ROOT), ("cache", root / "rxci-build-cache"),
             ("cellular_temp", CELLULAR_TEMP_ROOT)]
    if runner_temp := os.environ.get("TEMP"):
        temporary = Path(runner_temp)
        excluded = {Path("C:/ai/claude"), Path("C:/Renesas")}
        if (temporary.is_absolute() and temporary != Path(temporary.anchor)
                and not excluded.intersection((temporary, *temporary.parents))):
            roots.append(("runner_temp", temporary))
    try:
        removed = sweep(roots, project_id(), lambda project, job: get_job(token, project, job), now=time.time())
    except (URLError, TimeoutError, ValueError, OSError) as error:
        print(f"Windows runner sweep stopped before verifying more jobs: {type(error).__name__}.")
    else:
        print(f"Windows runner sweep removed {removed} directories.")


@contextlib.contextmanager
def cache_lock(folder: Path):
    """Keep restore, replacement and eviction mutually exclusive across build lanes."""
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

            deadline = time.monotonic() + CACHE_LOCK_TIMEOUT
            while True:
                try:
                    locking(stream.fileno(), LK_NBLCK, 1)
                except OSError as error:
                    if error.errno != errno.EACCES:
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timed out after {CACHE_LOCK_TIMEOUT}s waiting for build cache lock: {lock}"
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
        for path in root.iterdir():
            match = OWN_WORK.fullmatch(path.name)
            if match and match["job"] == job and path.is_dir():
                cleanup(path)
        cache = root / "rxci-build-cache"
        if cache.is_dir():
            plain_directory(cache)
            for path in cache.glob(f"*.{job}.tmp"):
                if candidate(path.name, "cache", project_id()):
                    cleanup(path)


if __name__ == "__main__":
    main()
