"""Exercise cleanup with disposable directories and synthetic job records."""
from datetime import datetime, timezone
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

    def test_sweep_requires_allowlisted_name_age_and_completed_owner(self):
        now = time.time() + 24 * 3600
        old = datetime.fromtimestamp(now - 24 * 3600, tz=timezone.utc).isoformat()
        recent = datetime.fromtimestamp(now - 10, tz=timezone.utc).isoformat()
        names = {
            "rxci-101-rx72n-common": {"id": 101, "status": "success", "finished_at": old},
            "rxci-102-temp": {"id": 102, "status": "running"},
            "rxci-103-temp": {"id": 103, "status": "canceled", "finished_at": recent},
            "rx671-benchmark-normal-801-104": {
                "id": 104, "status": "failed", "finished_at": old, "pipeline": {"id": 802}
            },
            "rx671-benchmark-normal-801-105": {
                "id": 105, "status": "canceled", "finished_at": old, "pipeline": {"id": 801}
            },
            "rxci-106-temp": {},
            "rxci-bench-src-888": {},
            "manual-801-107": {},
        }
        for name in names:
            (self.root / name).mkdir()
        records = {(38 if name.startswith("rxci-") else 221, result["id"]): result
                   for name, result in names.items() if result}
        with patch.object(runner, "cleanup", wraps=runner.cleanup) as cleanup:
            self.assertEqual(runner.sweep([("ws", self.root)], 38,
                                          lambda project, job: records.get((project, job), {}), now=now), 2)
            self.assertEqual({call.args[0].name for call in cleanup.call_args_list},
                             {"rxci-101-rx72n-common", "rx671-benchmark-normal-801-105"})
        self.assertEqual(runner.sweep([("ws", self.root)], 38,
                                      lambda *_: self.fail("a fresh directory reached the API"), now=time.time()), 0)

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

    def test_sweep_token_cannot_be_sent_to_an_overridden_api(self):
        with (
            patch.dict(os.environ, {"RXCI_RUNNER_SWEEP_READ_TOKEN": "test",
                                    "CI_API_V4_URL": "https://invalid.example/api/v4"}),
            patch.object(runner, "get_job") as lookup,
        ):
            with self.assertRaisesRegex(SystemExit, "requires the OSS GitLab API"):
                runner.sweep_runner(self.root)
            lookup.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
