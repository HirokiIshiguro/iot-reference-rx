"""Results of the single jobs, collected for the public page (Issue #316)."""
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402
import rxci_results as results  # noqa: E402

if sys.platform == "win32":
    with mock.patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl")}):
        import rxci_board  # noqa: E402
else:
    import rxci_board  # noqa: E402

ENVIRONMENT = {"CI_PROJECT_URL": "https://example.com/p", "CI_COMMIT_SHA": "a" * 40, "CI_PIPELINE_ID": "7",
               "CI_PIPELINE_CREATED_AT": "2026-12-30T04:03:00+09:00", "CI_PIPELINE_SOURCE": "schedule"}


def stored(number, commit="a" * 40, result="pass", measurements=()):
    return {"run": {"id": number, "commit": commit, "created": f"2026-12-{number}T04:03:00+09:00", "nightly": True},
            "tests": {"T": {"result": result}}, "measurements": dict.fromkeys(measurements, {})}


class ResultFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_the_verdict_comes_from_the_junit_file_of_the_test(self):
        junit = self.root / "junit.xml"
        with mock.patch.dict("os.environ", {"CI_JOB_URL": "https://example.com/job"}):
            rxci_board.write_junit(junit, "rx72n:sw:tls12:mqtt", 61.5, "")
            self.assertEqual({"url": "https://example.com/job", "result": "pass", "seconds": 61.5},
                             results.write(self.root / "results", "IREF-MQTT-001", junit))
            rxci_board.write_junit(junit, "rx72n:sw:tls12:mqtt", 5, "no <answer>")
            self.assertEqual("no <answer>", results.write(self.root / "results", "IREF-MQTT-001", junit)["reason"])

    def test_a_job_without_a_verdict_failed(self):
        self.assertEqual("fail", results.write(self.root, "IREF-MQTT-001", self.root / "missing.xml")["result"])

    def test_collect_joins_tests_and_measurements(self):
        results.write(self.root / "results", "CHECK")
        records = [{"condition": "BENCH-01", "backend": "sw", "value": 5, "unit": "kbps", "job_url": "https://example.com/j"},
                   {"condition": "BENCH-01", "backend": "tsip", "value": 9, "unit": "kbps", "comparison_only": True}]
        (self.root / "benchmarks" / "one").mkdir(parents=True)
        (self.root / "benchmarks" / "one" / "records.json").write_text(json.dumps(records), encoding="utf-8")
        run = results.run_of_this_pipeline(ENVIRONMENT)
        whole = results.collect(self.root / "results", self.root / "benchmarks", run)
        self.assertEqual(["CHECK"], list(whole["tests"]))
        self.assertEqual({"BENCH-01": {"sw": {"value": 5, "unit": "kbps", "url": "https://example.com/j"}}},
                         whole["measurements"])
        self.assertTrue(whole["run"]["nightly"])


class ReleaseTests(unittest.TestCase):
    def test_the_best_result_of_the_tagged_commit_is_kept(self):
        tags = [{"name": "v1-saffti-1.6.0", "commit": {"id": "a" * 40}}, {"name": "v1-saffti-1.5.0", "commit": {"id": "b" * 40}},
                {"name": "other", "commit": {"id": "a" * 40}}]
        runs = [stored("12", result="fail"), stored("11", measurements=["BENCH-01"]), stored("10")]
        with mock.patch.object(results, "request", return_value=json.dumps(tags)), \
                mock.patch.object(results, "stored", return_value=None), mock.patch.object(results, "store") as store:
            self.assertEqual({"v1-saffti-1.6.0": runs[1]}, results.release_runs(runs))
        store.assert_called_once_with(runs[1], results.RELEASE_PACKAGE, "v1-saffti-1.6.0")


class PipelineTests(unittest.TestCase):
    def jobs(self, *selection, **options):
        return rxci.child_pipeline(rxci.load_registry(), *selection, **options)[0]

    def test_a_complete_run_collects_every_result(self):
        jobs = self.jobs("full", "", 1, benchmarks=["rx72n", "rx65n", "rx671"], run_info={"id": "7"})
        collect = jobs["collect results"]
        self.assertEqual([{"when": "always"}], collect["rules"])
        self.assertNotIn("needs", collect)
        self.assertEqual({"id": "7"}, json.loads(collect["variables"]["RXCI_RUN"]))
        self.assertEqual(1 + 36 + 10, len(collect["dependencies"]))
        for name in collect["dependencies"]:
            with self.subTest(name=name):
                paths = jobs[name]["artifacts"]["paths"]
                self.assertTrue(any(path in ("out/results/",) or path.endswith("records.json") for path in paths))

    def test_a_partial_run_is_not_stored(self):
        self.assertNotIn("collect results", self.jobs("full", "^rx72n:.*$", 1))
        self.assertNotIn("collect results", self.jobs("full", "", 3))
        self.assertNotIn("collect results", self.jobs("smoke", "", 1))


if __name__ == "__main__":
    unittest.main()
