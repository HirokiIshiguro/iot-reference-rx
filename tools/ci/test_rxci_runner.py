"""Exercise cleanup with disposable directories and controlled timestamps."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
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

    def test_functional_sources_are_private_and_work_offline(self):
        import rxci_benchmark

        def git(repo, *args):
            return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

        def repository(name, links):
            repo = self.root / name
            repo.mkdir()
            git(repo, "init", "-q")
            (repo / "body.c").write_text(name)
            git(repo, "add", "body.c")
            for key, path, origin in links:
                git(repo, "config", "-f", ".gitmodules", f"submodule.{key}.path", path)
                git(repo, "config", "-f", ".gitmodules", f"submodule.{key}.url", origin.as_uri())
                git(repo, "add", ".gitmodules")
                git(repo, "update-index", "--add", "--cacheinfo", f"160000,{git(origin, 'rev-parse', 'HEAD')},{path}")
            git(repo, "-c", "user.name=Codex", "-c", "user.email=codex@openai.com", "commit", "-qm", "fixture")
            return repo

        leaf = repository("leaf", [])
        library = repository("library", [("third", "nested", leaf)])
        plain = "Middleware/3rdparty/mbedtls"
        parent = repository("parent", [("plain", plain, leaf), ("library", "Middleware/lib", library)])
        commit = git(parent, "rev-parse", "HEAD")
        registry = {"workspace_root": str(self.root)}
        env = {"CI": "true", "CI_PIPELINE_ID": "42", "CI_COMMIT_SHA": commit,
               "RXCI_SHARED_SOURCES": "1", "RXCI_BENCHMARK_COMMON": "", "GIT_ALLOW_PROTOCOL": "file"}
        with patch.dict(os.environ, env):
            seed = rxci_build.source_path(registry, functional=True)
            self.assertNotEqual(seed, rxci_build.source_path(registry, functional=False))
            for dest in (seed, self.root / "tsip", self.root / "software"):
                rxci_benchmark.fetch_source(dest, commit, str(parent))
            git(seed, "submodule", "update", "--init", "--recursive", "--depth", "1")
            ready = seed / ".git" / rxci_build.SOURCE_READY
            ready.write_text("a" * 40)
            with self.assertRaisesRegex(ValueError, "not prepared"):
                rxci_build.copy_dependencies(seed, self.root / "tsip", [])
            ready.write_text(commit)
            os.environ["GIT_ALLOW_PROTOCOL"] = ""
            for job, variant in (("tsip", "rx72n/tsip-tls12/fleet"), ("software", "rx65n/software/app")):
                root = self.root / job
                with patch.object(rxci_build, "ROOT", root):
                    rxci_build.fetch_dependencies(variant, registry)
                self.assertEqual((root / plain / "body.c").exists(), job == "software")
                dep = root / "Middleware/lib"
                git(dep, "submodule", "update", "--init", "--recursive", "--depth", "1")
                self.assertEqual(git(dep / "nested", "rev-parse", "HEAD"), git(leaf, "rev-parse", "HEAD"))
                self.assertEqual(git(root, "remote", "get-url", "origin"), str(parent))
                self.assertEqual(git(root, "status", "--porcelain"), "")
                self.assertEqual((dep / "nested/body.c").read_text(), "leaf")
                (dep / "nested/body.c").write_text(job)
            self.assertEqual((seed / "Middleware/lib/nested/body.c").read_text(), "leaf")

    def test_shared_source_lifetime_and_single_build(self):
        registry = rxci.load_registry()
        jobs, plan = rxci.child_pipeline(registry, "full", "", 1, rebuild=True)
        for variant in plan["builds"]:
            job = jobs[f"build {variant}"]
            self.assertEqual(job["needs"], [{"job": rxci.BUILD_SOURCES, "artifacts": False}])
            self.assertEqual(job["variables"]["RXCI_SHARED_SOURCES"], "1")
        retire = jobs["retire functional sources"]
        self.assertEqual(retire["stage"], "cleanup")
        self.assertEqual(retire["rules"], [{"when": "always"}])
        self.assertNotIn("needs", retire)
        single, _ = rxci.child_pipeline(registry, "build", rxci.RX72N_COMPAT_PATTERN, 1)
        self.assertNotIn(rxci.BUILD_SOURCES, single)
        self.assertEqual(single["build rx72n/compat-tls12/app"]["variables"]["RXCI_SHARED_SOURCES"], "0")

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
                self.assertIn({"job": rxci.BUILD_SOURCES, "artifacts": False}, job["needs"])
        self.assertIn({"job": sweep, "artifacts": False}, jobs[rxci.BUILD_SOURCES]["needs"])


    def test_windows_doctor_cleans_its_checkout(self):
        jobs, _ = rxci.child_pipeline(rxci.load_registry(), "doctor", "", 1)
        self.assertEqual(jobs["doctor: build runner"]["variables"]["FF_ENABLE_JOB_CLEANUP"], "true")
        self.assertEqual(jobs["doctor: build runner"]["variables"]["GIT_STRATEGY"], "clone")
        self.assertNotIn("FF_ENABLE_JOB_CLEANUP", jobs["doctor: check runner"]["variables"])


if __name__ == "__main__":
    unittest.main()
