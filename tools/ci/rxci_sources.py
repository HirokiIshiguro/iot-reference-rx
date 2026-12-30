"""One copy of the pinned dependencies for all builds of a runner (Issue #306).

Every build starts from a fresh clone, so each one fetched all submodules again: 44 of its own and up to 38 nested ones,
most of them from GitHub. One answer that did not come failed the whole build.

This keeps a bare repository for each URL in <workspace_root>/rxci-sources. A pinned commit is fetched only when it is not
there yet, and Git then takes the submodules of the job from there, the nested ones too: share() tells Git in the
environment to replace each URL (url.<copy>.insteadOf). The checkout looks the same as before. A URL that is not in the
store goes to its server as before.

A fetch that fails is not repeated. The job ends with the error of Git. A fetch that stands still is stopped as a build
is (Issue #305): the other jobs wait for its lock.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import subprocess

from rxci_process import run_tree
from rxci_runner import cache_lock

DEPTH = 20
JOBS = 8
# Initialize-RxBuildDependencies (tools/rx_e2studio_cli.ps1) does not go into these two either.
SOURCE_ONLY = ("Middleware/FreeRTOS-Plus-CLI", "Middleware/freertos_plus")


def git(*arguments, cwd: Path, env: dict | None = None) -> str:
    return subprocess.run(["git", *map(str, arguments)], cwd=cwd, env=env, check=True, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8").stdout


def submodules(cwd: Path, commit: str) -> list[tuple[str, str, str]]:
    """The submodules that a commit pins and that Git would fetch: [(name, URL, commit), ...]."""
    pins = {line.split("\t", 1)[1]: line.split()[2] for line in git("ls-tree", "-r", commit, cwd=cwd).splitlines()
            if line.startswith("160000 ")}
    if not pins or not git("ls-tree", commit, "--", ".gitmodules", cwd=cwd):
        return []
    settings: dict[str, dict[str, str]] = {}
    for entry in git("config", "--blob", f"{commit}:.gitmodules", "--null", "--get-regexp",
                     r"^submodule\..*\.(path|url|update)$", cwd=cwd).split("\0"):
        if entry:
            key, _, value = entry.partition("\n")
            name, _, setting = key[len("submodule."):].rpartition(".")
            settings.setdefault(name, {})[setting] = value
    return [(name, item["url"], pins[item["path"]]) for name, item in settings.items()
            if item.get("path") in pins and "url" in item and item.get("update") != "none"]


def without_credentials(url: str) -> str:
    """The runner can put its job token in the URL of the checkout. The user of an SSH URL is no secret and stays."""
    return re.sub(r"^(https?://)[^/]*@", r"\1", url, flags=re.IGNORECASE)


class Store:
    def __init__(self, folder: Path, include: str = ""):
        self.folder = folder
        # The access settings of the runner, which a repository outside its checkout does not have.
        self.access = ["-c", f"include.path={include}"] if include else []
        # Without the settings of use(): the store itself asks the servers.
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_CONFIG_")}

    def copy(self, url: str) -> Path:
        name = re.sub(r"\.git$", "", url.rstrip("/").rpartition("/")[2])
        return self.folder / f"{name}-{hashlib.sha256(url.encode('utf-8')).hexdigest()[:8]}"

    def keep(self, url: str, commit: str) -> list[tuple[str, str, str]]:
        """Fetches a commit unless it is there. Returns its own submodules."""
        folder = self.copy(url)
        repository = folder / "git"
        # The other jobs wait here for the one that fetches, however long that takes.
        with cache_lock(folder):
            pin, pins = f"refs/heads/pin-{commit}", []
            if repository.is_dir():     # A job that was stopped can leave one that Git does not read.
                pins = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/heads/"], cwd=repository,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.split()
            if pin not in pins:
                self.fetch(url, commit, repository, new=not pins)
                git("update-ref", pin, commit, cwd=repository)      # The last step: from here on, other jobs read.
        return submodules(repository, commit)

    def fetch(self, url: str, commit: str, repository: Path, *, new: bool) -> None:
        """Windows cannot open a file while Git replaces it. Other jobs read a repository that has a pin, so only a new one
        gets its settings."""
        if repository.is_dir():
            # Nobody else writes here now: a lock file is from a job that was stopped.
            for lock in [*repository.glob("*.lock"), *repository.glob("refs/**/*.lock")]:
                lock.unlink()
        if new:
            git("init", "--quiet", "--bare", repository, cwd=repository.parent)
            git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=repository)
            git("symbolic-ref", "HEAD", f"refs/heads/pin-{commit}", cwd=repository)
        if subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=repository,
                          stderr=subprocess.DEVNULL).returncode:
            print(f"Fetching {url} {commit[:12]} (kept in {repository.parent})", flush=True)
            # Another job may read meanwhile: nothing may be repacked or deleted.
            run_tree(["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *self.access,
                      "fetch", "--quiet", "--depth", str(DEPTH), url, commit],
                     cwd=repository, env=self.environment, check=True)


def share(root: Path, folder: Path, *, include: str = "", skip: tuple = ()) -> None:
    """Keeps what the checkout in root pins, and makes Git take it from there for the rest of this process."""
    folder.mkdir(parents=True, exist_ok=True)
    store = Store(folder, include)
    head = git("rev-parse", "HEAD", cwd=root).strip()
    options = ["-c", f"include.path={include}"] if include else []
    git(*options, "submodule", "--quiet", "init", cwd=root)
    top = []
    for name, _, commit in submodules(root, head):
        if name not in skip:
            # Git has resolved a relative URL against that of the checkout, credentials included. They would end up in the
            # log and in the settings of use(), and give each job a copy of its own. include.path gives the access instead.
            url = without_credentials(git("config", "--get", f"submodule.{name}.url", cwd=root).strip())
            git("config", f"submodule.{name}.url", url, cwd=root)
            top.append((name, url, commit))
    urls, seen, level = set(), set(), top
    with ThreadPoolExecutor(JOBS) as pool:
        while level:
            wanted = {}
            for name, url, commit in level:
                # A relative URL of a nested submodule is left to Git.
                if not url.startswith(("./", "../")) and (url, commit) not in seen:
                    seen.add((url, commit))
                    wanted[url, commit] = wanted.get((url, commit), True) and level is top and name in SOURCE_ONLY
            nested = list(pool.map(lambda item: store.keep(*item), wanted))
            urls.update(url for url, _ in wanted)
            level = [entry for entries, alone in zip(nested, wanted.values()) if not alone for entry in entries]
    use(store, urls)
    print(f"{len(seen)} pinned commits of {len(urls)} dependencies are in {folder}. Delete that folder to fetch them again.",
          flush=True)


def use(store: Store, urls: set[str]) -> None:
    """Git, also in the scripts that this process starts, reads these URLs from the store."""
    settings = [("protocol.file.allow", "always")]     # Git refuses a submodule from a folder otherwise.
    for url in sorted(urls):
        settings.append((f"url.{(store.copy(url) / 'git').as_uri()}.insteadOf", url))
    first = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
    for index, (key, value) in enumerate(settings, first):
        os.environ[f"GIT_CONFIG_KEY_{index}"] = key
        os.environ[f"GIT_CONFIG_VALUE_{index}"] = value
    os.environ["GIT_CONFIG_COUNT"] = str(first + len(settings))
