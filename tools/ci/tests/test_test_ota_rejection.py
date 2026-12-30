"""Judgement of tools/test_ota_rejection.py: the device rejects both updates and keeps its version."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[1])]
if sys.platform == "win32":
    sys.modules.setdefault("fcntl", mock.MagicMock())
import test_ota_rejection as tool  # noqa: E402

GOOD = """
Application version 0.9.2
TLS handshake successful: version TLSv1.3
[ERROR] Failed to parse the job document!
[ERROR] OTA is failed!
[INFO] Received OTA Job.
[INFO] Close file event Received
[ERROR] prvVerifyReceivedPayload: signature verification failed
[ERROR] OTA job failed at OtaAgentEventCloseFile.
[ERROR] OTA is failed!
RX secure boot program
bank1(temporary area) on code flash integrity check...NG
update LIFECYCLE_STATE from [LIFECYCLE_STATE_TESTING] to [LIFECYCLE_STATE_INVALID]
RX secure boot program
bank1(temporary area) on code flash integrity check...OK
Application version 0.9.2
TLS handshake successful: version TLSv1.3
[INFO] No pending jobs. Subscribed to $aws/things/x/jobs/notify for new job notifications.
""".strip().splitlines()


def judge(lines, candidate="0.9.3", tls="TLSv1.3"):
    observer = tool.RejectionObserver(candidate, tls)
    for number, line in enumerate(lines):
        observer.consume_line(line, number)
    return observer.summary()


class JudgementTests(unittest.TestCase):
    def replaced(self, old, new):
        self.assertIn(old, "\n".join(GOOD))
        return "\n".join(GOOD).replace(old, new).splitlines()

    def test_both_updates_rejected(self):
        summary = judge(GOOD)
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(["0.9.2", "0.9.2"], summary["versions_seen"])

    def test_every_step_is_needed(self):
        for index in (0, 2, 3, 4, 5, 6, 8, 10, 14, 16):
            with self.subTest(missing=GOOD[index]):
                self.assertFalse(judge(GOOD[:index] + GOOD[index + 1:])["success"])

    def test_an_accepted_image_fails(self):
        for old, new, reason in (
                ("signature verification failed", "signature verification passed", "accepted the signature"),
                ("integrity check...NG", "integrity check...OK", "not seen: image rejected by the boot loader"),
                ("OTA job failed at OtaAgentEventCloseFile.", "Activate Image event Received", "activated the image")):
            with self.subTest(line=new):
                self.assertIn(reason, judge(self.replaced(old, new))["failure"])

    def test_the_candidate_must_not_start(self):
        lines = GOOD[:14] + ["Application version 0.9.3"] + GOOD[15:]
        self.assertIn("rejected version 0.9.3 started", judge(lines)["failure"])

    def test_another_version_must_not_start(self):
        lines = GOOD[:14] + ["Application version 0.9.1"] + GOOD[15:]
        self.assertIn("0.9.1 started instead of 0.9.2", judge(lines)["failure"])

    def test_a_restart_before_the_second_rejection_fails(self):
        restart = ["RX secure boot program", "bank0(main area) on code flash integrity check...OK",
                   "Application version 0.9.2", "TLS handshake successful: version TLSv1.3"]
        for index in range(3, 9):       # After each line from the first rejection to the one before the second failure.
            for lines in (restart, restart[2:]):
                with self.subTest(after=GOOD[index - 1], first=lines[0]):
                    self.assertIn("restarted before", judge(GOOD[:index] + lines + GOOD[index:])["failure"])

    def test_the_tls_version_is_checked_on_both_connections(self):
        self.assertIn("TLSv1.2 instead of TLSv1.3", judge(self.replaced("TLSv1.3", "TLSv1.2"))["failure"])
        self.assertIn("fewer than two", judge(GOOD[:15] + GOOD[16:])["failure"])


class Port:
    in_waiting = 0

    def __init__(self, chunks):
        self.chunks = list(chunks)

    def reset_input_buffer(self):
        pass

    def read(self, size):
        return self.chunks.pop(0) if self.chunks else b""


class ObservationTests(unittest.TestCase):
    def observe(self, chunks, retries=2):
        now = iter(range(100000))
        resets = []
        with tempfile.TemporaryDirectory() as folder:
            args = SimpleNamespace(raw_log=Path(folder) / "raw.log", reset_cmd="rfp-cli -run", reset_timeout=5, timeout=900,
                                   startup_reset_retries=retries)
            observer = tool.RejectionObserver("0.9.3", "TLSv1.3")
            count = tool.observe(args, Port(chunks), observer, reset=lambda command, **kw: resets.append(command),
                                 clock=lambda: next(now))
        self.assertEqual(len(resets), count + 1)
        return observer.summary(), count

    def test_lines_split_between_reads(self):
        text = ("\r\n".join(GOOD) + "\r\n").encode()
        summary, resets = self.observe([text[index:index + 7] for index in range(0, len(text), 7)])
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(0, resets)

    def test_a_cellular_module_that_does_not_start_is_reset(self):
        text = ("\n".join(GOOD) + "\n").encode()
        summary, resets = self.observe([b"Application version 0.9.2\nCellular init failed\n", text])
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(1, resets)
        summary, resets = self.observe([b"Cellular init failed\n"] * 3)
        self.assertIn("did not start after 2 resets", summary["failure"])

    def test_silence_names_the_missing_step(self):
        summary, _ = self.observe([b"Application version 0.9.2\n"])
        self.assertEqual("not seen: job without a signature rejected", summary["failure"])


class UpdateTests(unittest.TestCase):
    def test_the_two_updates(self):
        """One has no signature. The signature of the other is valid, but its key is not the one of the device."""
        import rxci_board
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        commands = []
        board = SimpleNamespace(run=lambda command, **kw: commands.append([str(part) for part in command]))
        with tempfile.TemporaryDirectory() as folder:
            logs, payload = Path(folder), Path(folder) / "candidate.bin"
            payload.write_bytes(b"firmware" * 100)
            rxci_board.create_rejected_updates(board, logs, "thing", payload, logs / "signer.pem", "0.9.3", "bucket", "role",
                                               "prefix", {})
            unsigned, signed = commands
            signature = Path(signed[signed.index("--custom-signature-der") + 1]).read_bytes()
            self.assertIn("--unsigned", unsigned)
            self.assertNotIn("--custom-signature-der", unsigned)
            self.assertNotIn("--unsigned", signed)
            self.assertNotEqual(unsigned[unsigned.index("--artifact-dir") + 1], signed[signed.index("--artifact-dir") + 1])
            with self.assertRaises(InvalidSignature):
                ec.generate_private_key(ec.SECP256R1()).public_key().verify(
                    signature, payload.read_bytes(), ec.ECDSA(hashes.SHA256()))

    def test_aws_must_show_both_jobs_as_failed(self):
        import rxci_board

        def check(statuses):
            client = SimpleNamespace(describe_job_execution=lambda jobId, thingName: {"execution": {"status": statuses[jobId]}})
            session = SimpleNamespace(client=lambda *args, **kw: client)
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(rxci_board.time, "sleep"), mock.patch("builtins.print"):
                for name, job in zip(rxci_board.OTA_FOLDERS, ("one", "two")):
                    (Path(folder) / name).mkdir()
                    (Path(folder) / name / "ota_job_meta.json").write_text(json.dumps({"aws_iot_job_id": job}), encoding="utf-8")
                rxci_board.require_failed_jobs(Path(folder), session, "thing")
        check({"one": "FAILED", "two": "FAILED"})
        with self.assertRaisesRegex(RuntimeError, "as IN_PROGRESS"):
            check({"one": "FAILED", "two": "IN_PROGRESS"})


if __name__ == "__main__":
    unittest.main()
