"""Which submodules a build fetches (Issue #285)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci_build  # noqa: E402

UNUSED = "Middleware/Renesas/rx-driver-package"
USED = "Middleware/Renesas/r_flash_rx"
TOOL = "tools/qc-evidence"


def git(folder, *arguments):
    subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "user.name=test", "-c", "user.email=test@invalid",
                    "-C", str(folder), *arguments], check=True, capture_output=True)


class FetchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        library, project, self.checkout = base / "library", base / "project", base / "checkout"
        for repository in (library, project):
            repository.mkdir()
            git(repository, "init", "-q")
        (library / "source.c").write_text("int value;\n")
        git(library, "add", ".")
        git(library, "commit", "-qm", "library")
        for path in (UNUSED, USED, TOOL):
            git(project, "submodule", "add", "-q", library.as_uri(), path)
        # Only the check job needs the tool. No build may ask its server, which does not answer here.
        git(project, "config", "--file", ".gitmodules", f"submodule.{TOOL}.update", "none")
        git(project, "config", "--file", ".gitmodules", f"submodule.{TOOL}.url", (base / "missing").as_uri())
        git(project, "commit", "-qam", "project")
        git(base, "clone", "-q", project.as_uri(), str(self.checkout))
        allow = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow", "GIT_CONFIG_VALUE_0": "always"}
        # On Windows, fetch_dependencies() keeps the submodules there. The jobs of the runner use the real folder.
        workspace = base / "ws"
        workspace.mkdir()
        for patcher in (mock.patch.dict(os.environ, allow), mock.patch.object(rxci_build, "ROOT", self.checkout),
                        mock.patch.object(rxci_build, "WORKSPACE_ROOT", workspace),
                        mock.patch.object(rxci_build, "dependency_include", return_value="")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetched(self):
        return {path for path in (UNUSED, USED, TOOL) if (self.checkout / path / "source.c").is_file()}

    def test_a_parent_build_leaves_out_the_unused_driver_package(self):
        with mock.patch.dict(os.environ, {"CI": "true"}):
            os.environ.pop("RXCI_BENCHMARK_COMMON", None)
            rxci_build.fetch_dependencies()
        self.assertEqual({USED}, self.fetched())

    def test_the_benchmark_sources_keep_it(self):
        rxci_build.fetch_source_dependencies(self.checkout, depth=1)
        self.assertEqual({USED, UNUSED}, self.fetched())


class RegistrationTests(unittest.TestCase):
    def test_the_skipped_submodule_is_still_registered(self):
        modules = (rxci_build.ROOT / ".gitmodules").read_text(encoding="utf-8")
        for name in rxci_build.UNUSED_DEPENDENCIES:
            self.assertIn(f'[submodule "{name}"]', modules)

    def test_no_build_fetches_the_result_tool(self):
        update = subprocess.run(["git", "config", "--file", str(rxci_build.ROOT / ".gitmodules"), "--get",
                                 f"submodule.{TOOL}.update"], capture_output=True, text=True).stdout.strip()
        self.assertEqual("none", update)


if __name__ == "__main__":
    unittest.main()
