"""Memory after an OTA update (rxci_ota_memory.py)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxci_ota_memory as memory  # noqa: E402

STAMP = "[2026-12-31T00:00:00.000000+00:00][+012.345s] "


def log(heap="121384", buffers="3", old_heap="1", old_buffers="0"):
    def start(version, heap, buffers):
        lines = [f"{STAMP}30 18713 [OTA Demo Ta] [INFO] OTA over MQTT demo, Application version {version}\n"]
        if buffers:
            lines.append(f"{STAMP}42 19852 [ETHER_RECEI] Network buffers: {buffers} lowest {buffers}\n")
        if heap:        # the tools of CK-RX65N and EK-RX671 may receive a line in two pieces
            lines.append(f"{STAMP}80 19900 [OTA_Agent] [INFO] Smallest free heap{STAMP} since the start: {heap} bytes\n")
        return "".join(lines)
    return start("0.9.2", old_heap, old_buffers) + start("0.9.3", heap, buffers)


class OtaMemoryTests(unittest.TestCase):
    def test_only_the_new_version_counts(self):
        for board in ("rx72n", "rx65n", "rx671"):
            self.assertEqual([], memory.problems(board, log()))

    def test_too_little_memory_and_missing_lines_fail(self):
        self.assertEqual([], memory.problems("rx72n", log(heap="16384", buffers="1")))
        for values in ({"heap": "16383"}, {"heap": ""}, {"buffers": "0"}, {"buffers": ""}):
            with self.subTest(values=values):
                self.assertEqual(1, len(memory.problems("rx72n", log(**values))))
        self.assertEqual([], memory.problems("rx65n", log(buffers="")))      # no FreeRTOS+TCP

    def test_the_check_stops_the_normal_update_only(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "ota").mkdir()
            (Path(folder) / "ota" / "ota_uart_raw.log").write_text(log(heap="100"), encoding="utf-8")
            memory.check({"feature": "ota-reject", "board": "rx72n"}, folder)
            with self.assertRaisesRegex(RuntimeError, "100 bytes"):
                memory.check({"feature": "ota", "board": "rx72n"}, folder)

    def test_the_firmware_writes_the_line_before_it_accepts_itself(self):
        source = (Path(__file__).resolve().parents[2] / "Demos/OtaOverMqtt/OtaOverMqttDemo.c").read_text(encoding="utf-8")
        self.assertIn('Smallest free heap since the start: %u bytes', source)
        self.assertLess(source.index("Smallest free heap"), source.index("New image has higher version than current image"))
        self.assertIn(memory.START, source)


if __name__ == "__main__":
    unittest.main()
