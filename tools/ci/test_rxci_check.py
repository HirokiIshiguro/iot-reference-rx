"""The check job also runs the tests of the scripts that the CI calls (Issue #286)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402


class CheckJobTests(unittest.TestCase):
    def test_the_check_job_runs_every_group_of_tests(self):
        jobs, _ = rxci.child_pipeline(rxci.load_registry(), "check", "", 1)
        self.assertEqual(["python3 -B -m unittest discover -s tools/ci -p 'test_rxci*.py' -v",
                          "python3 -B tools/ci/rxci.py check",
                          "python3 -B tools/ci/rxci.py coverage",
                          "PYTHONPATH=tools/qc-evidence/src python3 -B -m qc_evidence results write "
                          "--folder out/results --test CHECK"], jobs["check"]["script"])
        self.assertEqual("tools/qc-evidence", jobs["check"]["variables"]["GIT_SUBMODULE_PATHS"])
        # Without it, Git obeys "update = none" of .gitmodules and the job has no tool.
        self.assertEqual("--checkout", jobs["check"]["variables"]["GIT_SUBMODULE_UPDATE_FLAGS"])

    def test_the_catalog_has_every_test_and_measurement(self):
        registry = rxci.load_registry()
        catalog = rxci.test_catalog(registry)
        self.assertEqual({test["id"] for test in registry["tests"] if test["ready"]} | {"CHECK"}, {test["id"] for test in catalog["tests"]})
        self.assertEqual({rxci.measurement_id(condition) for entry in registry["benchmarks"] for condition in entry["conditions"]},
                         {item["id"] for item in catalog["measurements"][0]["items"]})
        board = {rxci.measurement_id(condition): entry["board"] for entry in registry["benchmarks"] for condition in entry["conditions"]}
        self.assertEqual(board, {item["id"]: item["column"] for item in catalog["measurements"][0]["items"]})

    def test_the_judgement_of_board_tests_is_covered(self):
        self.assertLessEqual({"test_test_ota", "test_tls_version_judgement", "test_monitor_multi_tls"},
                             set(rxci.CHECK_TESTS))
        for name in rxci.CHECK_TESTS:
            with self.subTest(name=name):
                self.assertTrue((rxci.HERE / "tests" / f"{name}.py").is_file())


if __name__ == "__main__":
    unittest.main()
