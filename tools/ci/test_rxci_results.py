"""Results of the jobs for the public page (Issue #316). tools/qc-evidence has the tests of the page itself."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rxci  # noqa: E402
import rxci_results  # noqa: E402


class ResultTests(unittest.TestCase):
    def jobs(self, *selection, **options):
        return rxci.child_pipeline(rxci.load_registry(), *selection, **options)[0]

    def test_a_complete_run_stores_every_result(self):
        jobs = self.jobs("full", "", 1, benchmarks=["rx72n", "rx65n", "rx671"], run_info={"CI_PIPELINE_ID": "7"})
        store = jobs["collect results"]
        self.assertEqual([{"when": "always"}], store["rules"])
        self.assertNotIn("needs", store)
        self.assertEqual({"CI_PIPELINE_ID": "7"}, json.loads(store["variables"]["RXCI_RUN"]))
        self.assertEqual(1 + 48 + 10, len(store["dependencies"]))
        for name in store["dependencies"]:
            with self.subTest(name=name):
                self.assertTrue(any(path == "out/results/" or path.endswith("records.json")
                                    for path in jobs[name]["artifacts"]["paths"]))

    def test_the_cleanup_does_not_wait_for_the_results(self):
        jobs = self.jobs("full", "", 1, benchmarks=["rx72n", "rx65n", "rx671"])
        stages = jobs["stages"]
        for name in ("sweep", "stop benchmark peer", "stop TSIP benchmark peer", "retire benchmark sources"):
            with self.subTest(name=name):
                self.assertLess(stages.index(jobs[name]["stage"]), stages.index(jobs["collect results"]["stage"]))

    def test_a_partial_run_is_not_stored(self):
        for selection in (("full", "^rx72n:.*$", 1), ("full", "", 3), ("smoke", "", 1)):
            with self.subTest(selection=selection):
                self.assertNotIn("collect results", self.jobs(*selection))

    def test_a_board_test_checks_out_the_submodules_its_tools_import(self):
        for board in ("rx72n", "rx65n", "rx671"):
            variables = self.jobs("full", "", 1)[f"{board}:sw:tls12:mqtt"]["variables"]
            self.assertEqual("tools/qc-evidence tools/provisioning", variables["GIT_SUBMODULE_PATHS"])

    def test_the_cleanup_of_a_board_comes_before_its_result(self):
        finish, result = self.jobs("full", "", 1)["rx671:tsip:tls13:mqtt"]["after_script"]
        self.assertIn("rxci.py finish rx671:tsip:tls13:mqtt", finish)
        self.assertIn("--test IREF-MQTT-004@RX671 --junit out/logs/junit.xml", result)
        self.assertNotIn("--measured", result)
        result = self.jobs("full", "", 1)["rx671:tsip:tls13:ota"]["after_script"][1]
        self.assertTrue(result.endswith("--measured out/logs/measured.json"))

    def test_measurements_of_the_comparison_builds_are_left_out(self):
        records = [{"condition": "BENCH-13", "backend": "sw", "value": 5, "unit": "kbps", "job_url": "https://example.com/j"},
                   {"condition": "BENCH-13", "backend": "tsip", "value": 9, "unit": "kbps", "comparison_only": True}]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "one").mkdir()
            (Path(folder) / "one" / "records.json").write_text(json.dumps(records), encoding="utf-8")
            self.assertEqual({"BENCH-01@RX65N": {"sw": {"value": 5, "unit": "kbps", "url": "https://example.com/j"}}},
                             rxci_results.measurements(Path(folder), rxci.measurement_id))


if __name__ == "__main__":
    unittest.main()
