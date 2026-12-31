"""The logs of a test hold no credentials (rxci_secrets.py)."""
import base64
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxci_secrets  # noqa: E402

BODY = base64.b64encode(bytes(range(256)) * 3).decode()
WRAPPED = "\n".join(BODY[start:start + 64] for start in range(0, len(BODY), 64))
KEY = "-----BEGIN " + "PRIVATE KEY-----\n" + WRAPPED + "\n-----END " + "PRIVATE KEY-----\n"


class SecretTests(unittest.TestCase):
    def test_clean_log(self):
        self.assertEqual([], rxci_secrets.findings("Application version 0.9.2\nTLS handshake successful", {"KEY": KEY, "PASS": "correct horse"}))

    def test_values_of_the_job(self):
        self.assertEqual(["PASS"], rxci_secrets.findings("join ssid=x key=correct horse!", {"KEY": KEY, "PASS": "correct horse"}))
        self.assertEqual([], rxci_secrets.findings("abc", {"SHORT": "abc"}))

    def test_part_of_a_key_with_other_line_breaks(self):
        for text in (WRAPPED[100:220], "\r\n".join(BODY[start:start + 20] for start in range(200, 280, 20)), "x" + BODY[-50:]):
            with self.subTest(text=text[:10]):
                self.assertEqual(["KEY"], rxci_secrets.findings(text, {"KEY": KEY}))

    def test_a_key_of_another_run(self):
        self.assertEqual(["a private key (PEM)"], rxci_secrets.findings(KEY, {}))

    def test_variables_of_type_file_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "key"
            path.write_text(KEY, encoding="utf-8")
            found = rxci_secrets.job_secrets({"AWS_PRIVATE_KEY_X": str(path), "WIFI_PASSPHRASE": "value", "THING_NAME": "board",
                                               "CI_RUNNER_SHORT_TOKEN": "XOdhFzNEc"})
        self.assertEqual({"AWS_PRIVATE_KEY_X": KEY, "WIFI_PASSPHRASE": "value"}, found)

    def test_a_file_with_a_finding_is_replaced_and_the_value_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder)
            (logs / "ota").mkdir()
            (logs / "observe.log").write_text("clean\n", encoding="utf-8")
            (logs / "ota" / "raw.log").write_text("key=correct horse\n", encoding="utf-8")
            reason = rxci_secrets.check_logs(logs, {"PASS": "correct horse"})
            self.assertEqual("ota/raw.log held PASS", reason)
            self.assertNotIn("horse", (logs / "ota" / "raw.log").read_text(encoding="utf-8"))
            self.assertEqual("clean\n", (logs / "observe.log").read_text(encoding="utf-8"))
            self.assertEqual("", rxci_secrets.check_logs(logs, {"PASS": "correct horse"}))


if __name__ == "__main__":
    unittest.main()
