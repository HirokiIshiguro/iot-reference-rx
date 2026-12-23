"""The check job also runs the tests of the scripts that the CI calls (Issue #286)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402


class CheckJobTests(unittest.TestCase):
    def test_the_check_job_runs_both_groups_of_tests(self):
        jobs, _ = rxci.child_pipeline(rxci.load_registry(), "check", "", 1)
        self.assertEqual(["python3 -B -m unittest discover -s tools/ci -p 'test_rxci*.py' -v",
                          "python3 -B tools/ci/rxci.py check"], jobs["check"]["script"])

    def test_the_judgement_of_board_tests_is_covered(self):
        self.assertLessEqual({"test_test_ota", "test_tls_version_judgement", "test_monitor_multi_tls"},
                             set(rxci.CHECK_TESTS))
        for name in rxci.CHECK_TESTS:
            with self.subTest(name=name):
                self.assertTrue((rxci.HERE / "tests" / f"{name}.py").is_file())


if __name__ == "__main__":
    unittest.main()
