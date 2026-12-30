"""Times of an OTA update (rxci_ota_times.py)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxci_ota_times as times  # noqa: E402

SEEN = {"download_started": 26.1, "close_file": 60.4, "image_accepted": 95.0}


class OtaTimeTests(unittest.TestCase):
    TEST = {"board": "rx671", "backend": "tsip", "tls": "tls13", "feature": "ota"}

    def test_every_observing_tool(self):
        first = {name: {"first_seen_at": value} for name, value in SEEN.items()}
        plain = {name: {"seen_at": value} for name, value in SEEN.items()}
        expected = {"OTA-TIME-02@RX671": {"tsip": {"value": 34, "unit": "秒"}},
                    "OTA-TIME-04@RX671": {"tsip": {"value": 69, "unit": "秒"}}}
        for tool, summary in (("test_ota", {"markers": first}), ("bg96_ota_monitor", {"detected_markers": plain}),
                              ("test_rx671_ota", {"ota": {"markers": first}})):
            with self.subTest(tool=tool):
                self.assertEqual(expected, times.measured(self.TEST, summary))

    def test_a_lost_line_leaves_its_time_out(self):
        markers = {name: {"seen_at": value} for name, value in SEEN.items()}
        self.assertEqual({"OTA-TIME-02@RX671"}, set(times.measured(self.TEST, {"markers": {**markers, "image_accepted": {"seen_at": None}}})))
        self.assertEqual({}, times.measured(self.TEST, {"markers": {**markers, "download_started": {}}}))

    def test_the_file_is_written_for_the_normal_update_only(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder)
            (logs / "ota").mkdir()
            (logs / "ota" / "ota_summary.json").write_text(json.dumps({"markers": {}}), encoding="utf-8")
            times.write({**self.TEST, "feature": "ota-reject"}, logs)
            self.assertFalse((logs / times.FILE).exists())
            times.write(self.TEST, logs)
            self.assertEqual("{}\n", (logs / times.FILE).read_text(encoding="utf-8"))

    def test_the_table_names_every_condition(self):
        items = times.table(["rx72n", "rx65n"])["items"]
        self.assertEqual(8, len({item["id"] for item in items}))
        self.assertEqual(["更新の確定まで", "TLS 1.3"], items[3]["values"])


if __name__ == "__main__":
    unittest.main()
