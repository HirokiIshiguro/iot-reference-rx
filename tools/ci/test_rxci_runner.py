"""Exercise cleanup with disposable directories and controlled timestamps."""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

import rxci
import rxci_build
import rxci_runner as runner


class RunnerDiskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_removes_readonly_pack(self):
        work = self.root / "rxci-101-test"
        pack = work / ".git" / "objects" / "pack" / "pack-test.pack"
        pack.parent.mkdir(parents=True)
        pack.write_bytes(b"test")
        pack.chmod(stat.S_IREAD)
        runner.remove_directory(work)
        self.assertFalse(work.exists())

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_nested_junction_leaves_external_files_alone(self):
        work = self.root / "rxci-101-test"
        outside = self.root / "outside"
        work.mkdir()
        outside.mkdir()
        data = outside / "data"
        data.write_bytes(b"test")
        junction = work / "junction"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                       check=True, capture_output=True)
        with self.assertRaises(OSError):
            runner.remove_directory(work)
        self.assertEqual(data.read_bytes(), b"test")
        junction.rmdir()

    def test_sweep_requires_allowlisted_name_and_old_contents(self):
        now = time.time() + runner.STALE_SECONDS + 60
        old = now - runner.STALE_SECONDS - 1
        names = (
            "rxci-101-rx72n-common",
            "rx671-benchmark-normal-801-105",
            "rxci-102-temp",
            "rxci-103-temp",
            "rxci-bench-src-888",
            "manual-801-107",
        )
        for name in names:
            (self.root / name).mkdir()
        for name in ("rxci-101-rx72n-common", "rx671-benchmark-normal-801-105",
                     "rxci-103-temp", "rxci-bench-src-888", "manual-801-107"):
            os.utime(self.root / name, (old, old))
        data = self.root / "rxci-103-temp" / "updated.txt"
        data.write_text("test")
        os.utime(data, (now, now))
        os.utime(data.parent, (old, old))
        os.utime(self.root / "rxci-102-temp", (now, now))
        self.assertEqual(runner.sweep([("ws", self.root)], now=now), 2)
        self.assertEqual({path.name for path in self.root.iterdir()}, set(names[2:]))

    def test_sweep_preserves_new_copy_with_old_mtimes(self):
        now = time.time()
        old = now - runner.STALE_SECONDS - 60
        source = self.root / "source"
        source.mkdir()
        data = source / "data"
        data.write_text("test")
        os.utime(data, (old, old))
        os.utime(source, (old, old))
        work = self.root / "rxci-101-test"
        shutil.copytree(source, work)
        self.assertLessEqual(work.stat().st_mtime, old)
        self.assertLessEqual((work / "data").stat().st_mtime, old)

        self.assertEqual(runner.sweep([("ws", self.root)], now=now), 0)
        self.assertTrue((work / "data").is_file())

    def test_legacy_roots_sweep_only_ci_names(self):
        # Transition (#270): the old Codex folders keep only CI-named leftovers in the sweep.
        now = time.time() + runner.STALE_SECONDS + 60
        old = now - runner.STALE_SECONDS - 1
        workspace = self.root / "ws"
        temporary = self.root / "tmp"
        ci_names = {
            workspace: ("rxci-101-rx72n-common", "rxci-102-temp", "rx671-benchmark-normal-801-105",
                        "rxci-build-cache"),
            temporary: ("rx671-benchmark-normal-801-106", "normal-boot-801-107"),
        }
        agent_names = {
            workspace: ("233-178", "rxci-bench-src-888", "rxci-build-cache-copy", "iotref-rx72n-ws"),
            temporary: ("132-connect-photos", "rxci-103-temp"),
        }
        for root in (workspace, temporary):
            for name in (*ci_names[root], *agent_names[root]):
                (root / name).mkdir(parents=True)
                os.utime(root / name, (old, old))
        entry = workspace / "rxci-build-cache" / ("a" * 40)
        entry.mkdir()
        os.utime(entry, (old, old))
        (workspace / "133-language-recheck.log").write_text("agent")
        (temporary / "134-build.txt").write_text("agent")
        with patch.object(runner, "LEGACY_WORKSPACE_ROOT", workspace), \
                patch.object(runner, "LEGACY_TEMP_ROOT", temporary), \
                patch.object(runner, "TEMP_ROOT", self.root / "new-tmp"), \
                patch.object(runner, "CELLULAR_TEMP_ROOT", self.root / "cellular-temp"), \
                patch.object(runner, "sweep", wraps=runner.sweep) as sweep, \
                patch.object(runner.time, "time", return_value=now), \
                patch.dict(os.environ, {"TEMP": ""}):
            runner.sweep_runner(self.root / "new-ws")
        self.assertIn(("legacy_ws", workspace), sweep.call_args.args[0])
        self.assertIn(("tmp", temporary), sweep.call_args.args[0])
        self.assertEqual({path.name for path in workspace.iterdir()},
                         {*agent_names[workspace], "133-language-recheck.log"})
        self.assertEqual({path.name for path in temporary.iterdir()},
                         {*agent_names[temporary], "134-build.txt"})

    def test_legacy_build_cache_waits_for_old_contents(self):
        now = time.time() + runner.STALE_SECONDS + 60
        old = now - runner.STALE_SECONDS - 1
        cache = self.root / "rxci-build-cache"
        entry = cache / ("b" * 40)
        entry.mkdir(parents=True)
        os.utime(entry, (now, now))
        os.utime(cache, (old, old))
        self.assertEqual(runner.sweep([("legacy_ws", self.root)], now=now), 0)
        self.assertTrue(entry.is_dir())
        # The new workspace root keeps its build cache: only the legacy location sweeps it whole.
        os.utime(entry, (old, old))
        self.assertEqual(runner.sweep([("ws", self.root)], now=now), 0)
        self.assertEqual(runner.sweep([("legacy_ws", self.root)], now=now), 1)
        self.assertFalse(cache.exists())

    def test_sweep_keeps_the_folder_git_bash_maps_to_tmp(self):
        now = time.time() + runner.STALE_SECONDS + 60
        old = now - runner.STALE_SECONDS - 1
        names = ("rxci-101-temp", "rxci-102-common", "rxci-103-temp")
        for name in names:
            (self.root / name / "sub").mkdir(parents=True)
            os.utime(self.root / name / "sub", (old, old))
            os.utime(self.root / name, (old, old))
        self.assertEqual(runner.sweep([("ws", self.root)], now=now, keep=self.root / "rxci-101-temp"), 2)
        self.assertEqual({path.name for path in self.root.iterdir()}, {"rxci-101-temp"})
        # A folder that holds /tmp somewhere below it stays too.
        for name in names[1:]:
            (self.root / name).mkdir()
            os.utime(self.root / name, (old, old))
        keep = self.root / "rxci-102-common" / "tmp"
        self.assertEqual(runner.sweep([("ws", self.root)], now=now, keep=keep), 2)
        self.assertEqual({path.name for path in self.root.iterdir()}, {"rxci-102-common"})

    @unittest.skipUnless(os.name == "nt", "Windows short names")
    def test_sweep_keeps_tmp_given_by_short_name(self):
        import ctypes

        now = time.time() + runner.STALE_SECONDS + 60
        old = now - runner.STALE_SECONDS - 1
        work = self.root / "rxci-123456-temp"
        (work / "sub").mkdir(parents=True)
        os.utime(work / "sub", (old, old))
        os.utime(work, (old, old))
        buffer = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(work), buffer, len(buffer)):
            self.skipTest("the volume has no short name for the folder")
        short = Path(buffer.value)
        if short.name.lower() == work.name.lower():
            self.skipTest("the volume does not make 8.3 short names")
        self.assertEqual(runner.sweep([("ws", self.root)], now=now, keep=short), 0)
        self.assertTrue(work.is_dir())
        self.assertEqual(runner.sweep([("ws", self.root)], now=now, keep=short / "sub"), 0)
        self.assertTrue(work.is_dir())
        # resolve() leaves short names alone when it cannot open the folder; holds() must still match.
        with patch.object(runner.Path, "resolve", lambda self, strict=False: self):
            self.assertTrue(runner.holds(work, short))
            self.assertTrue(runner.holds(work, short / "sub"))
            self.assertTrue(runner.holds(short, work / "sub"))
            self.assertEqual(runner.sweep([("ws", self.root)], now=now, keep=short), 0)
        with patch.object(runner.Path, "resolve", lambda self, strict=False: self), \
                patch.object(runner, "long_name", lambda path: Path(path)):
            self.assertTrue(runner.holds(work, short / "sub"))
            self.assertFalse(runner.holds(self.root / "rxci-1-temp", short))
        self.assertTrue(work.is_dir())

    def test_sweep_runner_asks_git_bash_for_tmp(self):
        keep = self.root / "rxci-101-temp"
        with patch.object(runner, "git_bash_temp", return_value=keep), \
                patch.object(runner, "sweep", return_value=0) as sweep, \
                patch.dict(os.environ, {"TEMP": ""}):
            runner.sweep_runner(self.root / "ws")
        self.assertEqual(sweep.call_args.kwargs["keep"], keep)

    def test_git_bash_temp_reads_cygpath(self):
        git = self.root / "Git" / "cmd" / "git.exe"
        cygpath = self.root / "Git" / "usr" / "bin" / "cygpath.exe"
        for path in (git, cygpath):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"")
        mapped = self.root / "b" / "ws" / "rxci-101-temp"
        done = subprocess.CompletedProcess([], 0, stdout=f"{mapped}\n", stderr="")
        with patch.object(runner.shutil, "which", return_value=str(git)), \
                patch.object(runner.subprocess, "run", return_value=done) as run:
            self.assertEqual(runner.git_bash_temp(), mapped)
        self.assertEqual(run.call_args.args[0], [str(cygpath.resolve()), "-w", "/tmp"])
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="error")
        with patch.object(runner.shutil, "which", return_value=str(git)), \
                patch.object(runner.subprocess, "run", return_value=failed):
            self.assertIsNone(runner.git_bash_temp())
        with patch.object(runner.shutil, "which", return_value=None):
            self.assertIsNone(runner.git_bash_temp())

    @unittest.skipUnless(os.name == "nt", "Windows build runner")
    def test_cleanup_keeps_its_temp_while_git_bash_maps_tmp_there(self):
        root = self.root / "ws"
        for name in ("rxci-101-temp", "rxci-101-rx72n-common", "rxci-102-temp"):
            (root / name).mkdir(parents=True)
        with patch.object(runner, "WORKSPACE_ROOT", root), \
                patch.object(runner, "git_bash_temp", return_value=root / "rxci-101-temp"), \
                patch.object(sys, "argv", ["rxci_runner.py", "cleanup"]), \
                patch.dict(os.environ, {"GITLAB_CI": "true", "CI_JOB_ID": "101"}):
            runner.main()
        self.assertEqual({path.name for path in root.iterdir()}, {"rxci-101-temp", "rxci-102-temp"})

    @unittest.skipUnless(os.name == "nt", "Windows build runner")
    def test_main_creates_the_workspace_root_below_builds_dir(self):
        root = self.root / "b" / "ws"
        (self.root / "b").mkdir()
        with patch.object(runner, "WORKSPACE_ROOT", root), \
                patch.object(runner, "sweep_runner") as sweep_runner, \
                patch.object(sys, "argv", ["rxci_runner.py", "sweep"]), \
                patch.dict(os.environ, {"GITLAB_CI": "true", "CI_JOB_ID": "101"}):
            runner.main()
        self.assertTrue(root.is_dir())
        sweep_runner.assert_called_once_with(root)

    @unittest.skipUnless(os.name == "nt", "Windows cache lock")
    def test_cache_lock_retries_until_released(self):
        from msvcrt import LK_NBLCK, LK_UNLCK, locking

        with (self.root / ".lock").open("a+b") as holder:
            locking(holder.fileno(), LK_NBLCK, 1)
            with patch.object(runner.time, "sleep",
                              side_effect=lambda _: locking(holder.fileno(), LK_UNLCK, 1)) as wait:
                with runner.cache_lock(self.root):
                    wait.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows cache lock")
    def test_cache_lock_reports_wait_timeout(self):
        with runner.cache_lock(self.root):
            with patch.object(runner.time, "monotonic", side_effect=[0, runner.CACHE_LOCK_TIMEOUT]):
                with self.assertRaisesRegex(TimeoutError, "waiting for build cache lock"):
                    with runner.cache_lock(self.root):
                        self.fail("entered the cache while the lock was held")

    def test_cache_retention_uses_both_limits(self):
        for index, length in enumerate((2, 2, 3, 4)):
            entry = self.root / f"{index:040x}"
            entry.mkdir()
            (entry / "data").write_bytes(b"x" * length)
            os.utime(entry, (index + 1, index + 1))
        incomplete = self.root / ("a" * 40 + ".101.tmp")
        incomplete.mkdir()
        with patch.object(rxci_build, "CACHE_MAX_BYTES", 7), patch.object(rxci_build, "CACHE_ENTRIES", 2):
            with runner.cache_lock(self.root):
                rxci_build.trim_cache(self.root)
        self.assertEqual({p.name for p in self.root.iterdir()},
                         {".lock", incomplete.name, f"{2:040x}", f"{3:040x}"})

    def test_low_disk_guard(self):
        with patch.object(shutil, "disk_usage",
                          return_value=SimpleNamespace(free=10)):
            with self.assertRaisesRegex(SystemExit, "At least 50 GB"):
                runner.check_free_space(self.root)

    def test_generated_build_jobs_keep_artifacts_and_cleanup(self):
        registry = rxci.load_registry()
        jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx72n"])
        sweep = rxci.RUNNER_SWEEP
        self.assertIn(sweep, jobs)
        self.assertNotIn("environment", jobs[sweep])
        self.assertNotIn("after_script", jobs["retire benchmark sources"])
        build_jobs = [job for name, job in jobs.items() if name.startswith("build ")]
        self.assertTrue(build_jobs)
        for job in build_jobs:
            self.assertEqual(job["variables"]["FF_ENABLE_JOB_CLEANUP"], "true")
            self.assertIn("prepare", job["script"][0])
            self.assertIn("cleanup", job["after_script"][0])
            self.assertTrue(job["artifacts"]["paths"])
        for name, job in jobs.items():
            if name.startswith("build ") and not name.startswith("build benchmark"):
                self.assertIn({"job": sweep, "artifacts": False}, job["needs"])


    def test_ci_roots_are_below_the_runner_builds_dir(self):
        registry = rxci.load_registry()
        self.assertEqual(runner.WORKSPACE_ROOT, Path("C:/b/ws"))
        self.assertEqual(runner.TEMP_ROOT, Path("C:/b/tmp"))
        self.assertEqual(Path(registry["workspace_root"]), runner.WORKSPACE_ROOT)
        self.assertEqual(Path(registry["temp_root"]), runner.TEMP_ROOT)
        self.assertEqual(runner.LEGACY_WORKSPACE_ROOT, Path("C:/ai/codex/ws"))
        self.assertEqual(runner.LEGACY_TEMP_ROOT, Path("C:/ai/codex/tmp"))

    def test_sweep_runner_covers_new_and_legacy_roots(self):
        with patch.object(runner, "sweep", return_value=0) as sweep, patch.dict(os.environ, {"TEMP": ""}):
            runner.sweep_runner(runner.WORKSPACE_ROOT)
        roots = sweep.call_args.args[0]
        for location in (("ws", runner.WORKSPACE_ROOT), ("tmp", runner.TEMP_ROOT),
                         ("cache", runner.WORKSPACE_ROOT / "rxci-build-cache"),
                         ("legacy_ws", runner.LEGACY_WORKSPACE_ROOT), ("tmp", runner.LEGACY_TEMP_ROOT)):
            self.assertIn(location, roots)
        # The legacy cache is swept as a whole folder, never as entries inside it.
        self.assertNotIn(("cache", runner.LEGACY_WORKSPACE_ROOT / "rxci-build-cache"), roots)

    def test_build_scripts_accept_the_ci_workspace_root(self):
        root = Path(__file__).resolve().parents[2]
        windows_root = str(runner.WORKSPACE_ROOT).replace("/", "\\")
        scripts = ("tools/rx_e2studio_cli.ps1", "tools/build_headless_rx671_wifi.ps1",
                   "tools/build_headless_rx671_bootloader.ps1", "tools/build_rx72n_idt_transport.ps1")
        quoted = re.compile(rf"""['"]{re.escape(windows_root)}\\?['"]""")
        for script in scripts:
            with self.subTest(script=script):
                self.assertRegex((root / script).read_text(encoding="utf-8"), quoted)
        defaults = ("tools/build_headless.bat", "tools/run_rx72n_local_baseline.ps1",
                    *(str(path.relative_to(root)) for path in sorted((root / "tools").glob("build_headless_*.ps1"))))
        for script in defaults:
            with self.subTest(script=script):
                text = (root / script).read_text(encoding="utf-8")
                self.assertNotRegex(text, r'(?i)(\$Workspace|WORKSPACE)\s*=\s*"?C:\\ai\\codex')

    def test_windows_doctor_cleans_its_checkout(self):
        jobs, _ = rxci.child_pipeline(rxci.load_registry(), "doctor", "", 1)
        self.assertEqual(jobs["doctor: build runner"]["variables"]["FF_ENABLE_JOB_CLEANUP"], "true")
        self.assertEqual(jobs["doctor: build runner"]["variables"]["GIT_STRATEGY"], "clone")
        self.assertNotIn("FF_ENABLE_JOB_CLEANUP", jobs["doctor: check runner"]["variables"])


if __name__ == "__main__":
    unittest.main()
