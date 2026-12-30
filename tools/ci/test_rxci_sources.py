"""The one copy of the pinned dependencies (rxci_sources.py, Issue #306)."""
import contextlib
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci_build  # noqa: E402
import rxci_process  # noqa: E402
import rxci_sources  # noqa: E402

LEFT_OUT = "Middleware/FreeRTOS/coreHTTP"
SOURCE_ONLY = rxci_sources.SOURCE_ONLY[0]


def git(folder, *arguments):
    """Git as another computer would run it: without the store, which share() puts in the environment."""
    outside = {name: value for name, value in os.environ.items() if not name.startswith("GIT_CONFIG_")}
    done = subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "user.name=test", "-c", "user.email=test@invalid",
                           "-C", str(folder), *arguments], capture_output=True, text=True, env=outside)
    if done.returncode:
        raise AssertionError(f"git {' '.join(arguments)}: {done.stderr}")
    return done.stdout.strip()


class SharedDependencyTests(unittest.TestCase):
    """A checkout with these submodules. Each "server" is a folder, which a test can take away.

    used/library      pinned at a commit that is not the newest one, with the nested submodule deep/nested
    relative          the same server as a relative URL, at another commit
    Middleware/FreeRTOS/coreHTTP    left out by the caller
    Middleware/FreeRTOS-Plus-CLI    its nested submodules are not used
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = Path(os.path.realpath(folder.name))
        self.store = self.base / "rxci-sources"     # as fetch_source_dependencies() names it on the Windows runner
        self.servers = self.base / "servers"
        for name in ("nested", "unused", "library", "project"):
            (self.servers / name).mkdir(parents=True)
            git(self.servers / name, "init", "-q")
        self.commit("nested", "nested.c", "1")
        self.commit("unused", "unused.c", "1")
        for name, path in (("nested", "deep/nested"), ("unused", "not/fetched")):
            git(self.servers / "library", "submodule", "add", "-q", (self.servers / name).as_uri(), path)
        git(self.servers / "library", "config", "--file", ".gitmodules", "submodule.not/fetched.update", "none")
        self.old = self.commit("library", "library.c", "old")
        self.new = self.commit("library", "library.c", "new")
        project = self.servers / "project"
        for path in ("used/library", LEFT_OUT, SOURCE_ONLY):
            git(project, "submodule", "add", "-q", (self.servers / "library").as_uri(), path)
        git(project, "submodule", "add", "-q", (self.servers / "library").as_uri(), "relative")
        git(project, "config", "--file", ".gitmodules", "submodule.relative.url", "../library")
        git(project / "used/library", "checkout", "-q", self.old)
        self.commit("project", "main.c", "1")
        self.checkout = self.clone("checkout")
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_CONFIG_")}
        # The jobs have settings of their own in these variables.
        environment.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="false")
        for patcher in (mock.patch.dict(os.environ, environment, clear=True),
                        mock.patch.object(rxci_build, "WORKSPACE_ROOT", self.base),
                        mock.patch.object(rxci_build, "dependency_include", return_value="")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def commit(self, name, file, text):
        (self.servers / name / file).write_text(text)
        git(self.servers / name, "add", ".")
        git(self.servers / name, "commit", "-qm", text)
        return git(self.servers / name, "rev-parse", "HEAD")

    def clone(self, name):
        git(self.base, "clone", "-q", (self.servers / "project").as_uri(), str(self.base / name))
        return self.base / name

    def share(self, checkout=None):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            rxci_sources.share(checkout or self.checkout, self.store, skip=(LEFT_OUT,))
        return [line.split()[1].rpartition("/")[2] for line in said.getvalue().splitlines() if line.startswith("Fetching ")]

    def no_servers(self):
        """From here on, only the store can answer. The project itself is not a dependency."""
        self.servers.rename(self.base / "away")

    def fetch(self, checkout):
        with contextlib.redirect_stdout(io.StringIO()):
            rxci_build.fetch_source_dependencies(checkout, depth=20, skip=(LEFT_OUT,))
        # As Initialize-RxBuildDependencies of tools/rx_e2studio_cli.ps1.
        subprocess.run(["git", "-C", checkout / "used/library", "submodule", "update", "--init", "--recursive", "--depth", "1"],
                       check=True, capture_output=True)

    def test_the_second_job_needs_no_server(self):
        # One fetch can bring both commits of the library.
        self.assertEqual(set(self.share()), {"library", "nested"})
        second = self.clone("second")
        self.no_servers()
        self.assertEqual(self.share(second), [])
        self.fetch(second)
        self.assertEqual((second / "used/library/library.c").read_text(), "old")
        self.assertEqual((second / "relative/library.c").read_text(), "new")
        self.assertEqual((second / "used/library/deep/nested/nested.c").read_text(), "1")
        self.assertFalse((second / "used/library/not/fetched/unused.c").exists())
        self.assertFalse((second / LEFT_OUT / "library.c").exists())
        # The checkout knows the servers, not the store.
        self.assertEqual(git(second / "used/library", "config", "--get", "remote.origin.url"),
                         (self.servers / "library").as_uri())
        self.assertEqual(git(second, "status", "--porcelain", "--ignore-submodules=none", "--", "used", "relative"), "")
        self.assertEqual(os.environ["GIT_CONFIG_KEY_0"], "core.autocrlf")

    def test_a_job_that_finds_everything_writes_nothing(self):
        # Other jobs read at the same time, and Windows cannot open a file while Git replaces it.
        self.share()

        def files():
            return {path: path.stat().st_mtime_ns for path in self.store.glob("*/git/**/*")}

        before = files()
        self.assertEqual(self.share(self.clone("second")), [])
        self.assertEqual(files(), before)

    def pin_a_new_commit(self, name):
        """A checkout of the project that pins a new commit of the library."""
        latest = self.commit("library", "library.c", "latest")
        project = self.servers / "project"
        git(project / "relative", "fetch", "-q")
        git(project / "relative", "checkout", "-q", latest)
        self.commit("project", "main.c", "2")
        return self.clone(name)

    def test_only_a_new_pin_is_fetched(self):
        self.share()
        third = self.pin_a_new_commit("third")
        self.assertEqual(self.share(third), ["library"])
        self.no_servers()
        self.fetch(third)
        self.assertEqual((third / "relative/library.c").read_text(), "latest")
        self.assertEqual((third / "used/library/library.c").read_text(), "old")

    def test_a_server_that_does_not_answer_fails_the_job_at_once(self):
        self.no_servers()
        fetches = []

        def count(command, **options):
            fetches.append(command)
            return rxci_process.run_tree(command, **options, stderr=subprocess.DEVNULL)

        with mock.patch.object(rxci_sources, "run_tree", side_effect=count), \
                self.assertRaises(subprocess.CalledProcessError):
            self.share()
        self.assertTrue(fetches)
        self.assertEqual(len(fetches), len({tuple(command) for command in fetches}))
        self.assertEqual(os.environ["GIT_CONFIG_COUNT"], "1")

    def test_what_a_stopped_job_leaves_does_not_stop_the_next_one(self):
        def leave_locks():
            (repository / "shallow.lock").touch()
            (repository / "config.lock").touch()
            (repository / "refs/heads").mkdir(parents=True, exist_ok=True)
            (repository / "refs/heads/pin.lock").touch()

        # One job was stopped while it made the repository, and another one while it added a commit.
        repository = rxci_sources.Store(self.store).copy((self.servers / "library").as_uri()) / "git"
        repository.mkdir(parents=True)
        leave_locks()
        self.assertEqual(set(self.share()), {"library", "nested"})
        leave_locks()
        self.assertEqual(self.share(self.pin_a_new_commit("third")), ["library"])
        self.assertEqual(list(self.store.glob("*/git/**/*.lock")), [])

    def test_the_credentials_of_a_job_stay_out(self):
        # As the runner: a token in the URL of the checkout, and the access settings in a file.
        access = self.base / "access"
        git(self.base, "config", "--file", str(access), f"url.{self.servers.as_uri()}/.insteadOf", "https://gitlab.invalid/")
        for job, secret in (("first", "secret-one"), ("second", "secret-two")):
            checkout = self.clone(job)
            git(checkout, "remote", "set-url", "origin", f"https://job:{secret}@gitlab.invalid/project")
            if job == "second":
                self.no_servers()
            with contextlib.redirect_stdout(io.StringIO()) as said, mock.patch.dict(os.environ):
                rxci_sources.share(checkout, self.store, include=str(access), skip=(LEFT_OUT,))
                settings = "\n".join(value for name, value in os.environ.items() if name.startswith("GIT_CONFIG_"))
                self.fetch(checkout)
            self.assertIn("https://gitlab.invalid/library", settings)
            self.assertEqual("Fetching https://gitlab.invalid/library " in said.getvalue(), job == "first")
            self.assertEqual("Fetching " in said.getvalue(), job == "first")
            self.assertEqual((checkout / "relative/library.c").read_text(), "new")
            self.assertEqual(git(checkout / "relative", "config", "--get", "remote.origin.url"),
                             "https://gitlab.invalid/library")
            self.assertNotIn(secret, said.getvalue() + settings)
            for file in self.store.rglob("*"):
                if file.is_file():
                    self.assertNotIn(secret.encode(), file.read_bytes(), file)

    def test_only_the_credentials_leave_a_url(self):
        for url, clean in (("https://job:secret@gitlab.invalid/a/b.git", "https://gitlab.invalid/a/b.git"),
                           ("HTTP://token@gitlab.invalid:8080/a", "HTTP://gitlab.invalid:8080/a"),
                           ("https://gitlab.invalid/a@b.git", "https://gitlab.invalid/a@b.git"),
                           ("ssh://git@gitlab.invalid/a.git", "ssh://git@gitlab.invalid/a.git"),
                           ("git@gitlab.invalid:a.git", "git@gitlab.invalid:a.git")):
            self.assertEqual(rxci_sources.without_credentials(url), clean)

    def test_two_jobs_fetch_a_commit_once(self):
        store = rxci_sources.Store(self.store)
        self.store.mkdir()
        url, errors = (self.servers / "library").as_uri(), []

        def keep():
            try:
                store.keep(url, self.new)
            except Exception as error:  # noqa: BLE001 - shown by the assertion below
                errors.append(error)

        with contextlib.redirect_stdout(io.StringIO()) as said:
            jobs = [threading.Thread(target=keep) for _ in range(4)]
            for job in jobs:
                job.start()
            for job in jobs:
                job.join()
        self.assertEqual(errors, [])
        self.assertEqual(said.getvalue().count("Fetching "), 1)

    @unittest.skipUnless(os.name == "nt", "Only the builds on Windows are watched")
    def test_a_fetch_that_stands_still_leaves_the_lock_to_the_next_job(self):
        self.store.mkdir()
        server = socket.create_server(("127.0.0.1", 0))     # It takes the request and never answers.
        self.addCleanup(server.close)
        server.settimeout(60)
        url = f"git://127.0.0.1:{server.getsockname()[1]}/library"
        # The next job reaches the same URL at a server that answers.
        access = self.base / "access"
        git(self.base, "config", "--file", str(access), f"url.{(self.servers / 'library').as_uri()}.insteadOf", url)
        watched, connected, results = threading.Event(), threading.Event(), {}

        class AfterTheRequest(rxci_process.Standstill):
            """On a busy PC, Git can take longer to get there than the few seconds that this test waits."""

            def __init__(self):
                super().__init__()
                watched.set()

            def step(self, cpu, transfers):
                return connected.is_set() and super().step(cpu, transfers)

        def keep(job, store):
            try:
                store.keep(url, self.new)
                results[job] = "done"
            except Exception as error:  # noqa: BLE001 - shown by the assertion below
                results[job] = type(error).__name__

        first = threading.Thread(target=keep, args=("first", rxci_sources.Store(self.store)), daemon=True)
        second = threading.Thread(target=keep, args=("second", rxci_sources.Store(self.store, str(access))), daemon=True)
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(rxci_process, "CHECK_SECONDS", 0.3), \
                mock.patch.object(rxci_process, "Standstill", AfterTheRequest):
            # Only the first job gets the short limit: a watch reads it when it starts.
            with mock.patch.object(rxci_process, "STILL_SECONDS", 3):
                first.start()
                connection, _ = server.accept()
                self.assertTrue(watched.wait(60))
            with connection:
                second.start()
                connected.set()
                first.join(60)
                second.join(60)
        self.assertEqual(results, {"first": "StoodStill", "second": "done"})


if __name__ == "__main__":
    unittest.main()
