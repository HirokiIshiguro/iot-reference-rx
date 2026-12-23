"""Which committed files change the name of a kept build (Issue #284)."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402
import rxci_build  # noqa: E402

VARIANTS = ("rx72n/software/app", "rx65n/software/app", "rx671/software-tls12/ota")
# Files directly in tools/ci that a build calls, or that hold the build steps.
CI_BUILD_INPUTS = {"rxci_build.py", "analyze_rx671_ota_layout.py", "check_rx671_bootloader_layout.py",
                   "check_common_kernel.py"}


class BuildCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = rxci.load_registry()
        cls.tree = subprocess.run(["git", "-c", "core.quotepath=false", "ls-tree", "-r", "HEAD"], cwd=rxci_build.ROOT,
                                  check=True, capture_output=True, encoding="utf-8").stdout

    def keys(self, tree):
        with mock.patch.object(rxci_build.subprocess, "run", return_value=mock.Mock(stdout=tree)):
            return [rxci_build.cache_key(self.registry, variant) for variant in VARIANTS]

    def changed(self, path):
        """The boards that build again after a change of one committed file."""
        lines = self.tree.splitlines()
        found = [index for index, line in enumerate(lines) if line.split("\t", 1)[1] == path]
        self.assertEqual(1, len(found), path)
        mode, kind, _ = lines[found[0]].split("\t", 1)[0].split()
        lines[found[0]] = f"{mode} {kind} {'0' * 40}\t{path}"
        return {variant.partition("/")[0] for variant, old, new
                in zip(VARIANTS, self.keys(self.tree), self.keys("\n".join(lines))) if old != new}

    def test_a_project_change_builds_only_its_board_again(self):
        source = "e2studio_ccrx/src/frtos_config/demo_config.h"
        for project, board in (("aws_ether_rx72n_envision_kit", "rx72n"), ("aws_bg96_ck_rx65n", "rx65n"),
                               ("aws_wifi_rx671_ek", "rx671"), ("aws_ether_rx72n_envision_kit_tsip", "rx72n")):
            with self.subTest(project=project):
                self.assertEqual({board}, self.changed(f"Projects/{project}/{source}"))

    def test_a_shared_change_builds_every_board_again(self):
        common = next(line.split("\t", 1)[1] for line in self.tree.splitlines()
                      if line.split("\t", 1)[1].startswith("Common/") and line.endswith(".c"))
        for path in (common, "Middleware/FreeRTOS/FreeRTOS-Kernel", "tools/ci/rxci_build.py",
                     "tools/ci/analyze_rx671_ota_layout.py"):
            with self.subTest(path=path):
                self.assertEqual({"rx72n", "rx65n", "rx671"}, self.changed(path))

    def test_ci_scripts_and_the_sbom_build_nothing_again(self):
        for path in ("tools/ci/rxci_benchmark_profiles.py", "tools/ci/rxci_peer_capture.py", "tools/ci/rxci_runner.py",
                     "tools/ci/test_rxci_runner.py", "sbom.spdx"):
            with self.subTest(path=path):
                self.assertEqual(set(), self.changed(path))

    def test_every_project_folder_names_exactly_one_board(self):
        # A folder without a board name would be left out of every build name.
        boards = {variant.partition("/")[0] for variant in VARIANTS}
        self.assertEqual(boards, set(self.registry["boards"]))
        for folder in (rxci_build.ROOT / "Projects").iterdir():
            if folder.is_dir():
                with self.subTest(folder=folder.name):
                    self.assertEqual(1, sum(board in folder.name for board in boards))

    def test_every_file_of_tools_ci_is_classified(self):
        files = {path.name for path in (rxci_build.ROOT / "tools" / "ci").iterdir() if path.is_file()}
        inputs = {name for name in files if rxci_build.is_build_input(f"tools/ci/{name}", "rx72n")}
        self.assertEqual(CI_BUILD_INPUTS, inputs,
                         "Add a new file to NOT_BUILD_INPUTS of rxci_build.py, or to CI_BUILD_INPUTS here "
                         "when a build uses it.")


if __name__ == "__main__":
    unittest.main()
