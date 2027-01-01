"""Judgement of tools/test_ota_rejection.py: the device rejects every update and keeps its version."""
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

START = ["Application version 0.9.3", "TLS handshake successful: version TLSv1.3"]
NOT_NEWER = "[ERROR] The received release {} is not newer than the running release 0x00090003"
SAME, OLDER = NOT_NEWER.format("0x00090003"), NOT_NEWER.format("0x00090002")


def rejected(*reason):
    return ["[INFO] Received OTA Job.", "[INFO] Close file event Received", *reason, "[ERROR] OTA is failed!",
            "RX secure boot program",
            "bank1(temporary area) on code flash integrity check...NG: signature failed or release not newer.",
            "RX secure boot program", *START]


UNSIGNED = ["[ERROR] Failed to parse the job document!", "[ERROR] OTA is failed!"]
UNKNOWN = rejected("[ERROR] prvVerifyReceivedPayload: signature verification failed")
PASSED = "[INFO] prvVerifyReceivedPayload: signature verification passed"
GOOD = [*START, *UNSIGNED, *UNKNOWN, *rejected(PASSED, SAME), *rejected(PASSED, OLDER),
        "[INFO] No pending jobs. Subscribed to $aws/things/x/jobs/notify for new job notifications."]


def judge(lines, older="0.9.2", tls="TLSv1.3"):
    observer = tool.RejectionObserver(older, tls)
    for number, line in enumerate(lines):
        observer.consume_line(line, number)
    return observer.summary()


class JudgementTests(unittest.TestCase):
    def test_every_update_rejected(self):
        summary = judge(GOOD)
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(["0.9.3"] * 4, summary["versions_seen"])

    def test_every_step_is_needed(self):
        optional = ("RX secure boot program", PASSED)       # the second restart, and a line that only must not come early
        for index, line in enumerate(GOOD):
            if line not in optional:
                with self.subTest(missing=index, line=line):
                    self.assertFalse(judge(GOOD[:index] + GOOD[index + 1:])["success"])

    def test_an_accepted_image_fails(self):
        first = len(START) + len(UNSIGNED)
        for index, new, reason in (
                (first + 2, PASSED, "accepted the signature"),
                (first + 5, "bank1(temporary area) on code flash integrity check...OK", "not seen: "),
                (GOOD.index(SAME), "Activate Image event Received", "activated the image"),
                (GOOD.index(OLDER), "Activate Image event Received", "activated the image")):
            with self.subTest(line=new, index=index):
                self.assertIn(reason, judge(GOOD[:index] + [new] + GOOD[index + 1:])["failure"])

    def test_the_two_releases_must_be_the_expected_ones(self):
        swapped = [{SAME: OLDER, OLDER: SAME}.get(line, line) for line in GOOD]
        self.assertIn("not seen: ", judge(swapped)["failure"])

    def test_another_version_must_not_start(self):
        last = len(GOOD) - 1 - GOOD[::-1].index(START[0])
        for version, reason in (("0.9.2", "the older version 0.9.2 started"), ("0.9.4", "0.9.4 started instead of 0.9.3")):
            lines = GOOD[:last] + [f"Application version {version}"] + GOOD[last + 1:]
            self.assertIn(reason, judge(lines)["failure"])

    def test_a_restart_before_the_second_rejection_fails(self):
        restart = ["RX secure boot program", "bank0(main area) on code flash integrity check...OK", *START]
        for index in range(3, 7):       # after each line from the first rejection to the one before the second failure
            for lines in (restart, restart[2:]):
                with self.subTest(after=GOOD[index - 1], first=lines[0]):
                    self.assertIn("restarted before", judge(GOOD[:index] + lines + GOOD[index:])["failure"])

    def test_the_tls_version_is_checked_on_every_connection(self):
        self.assertIn("TLSv1.2 instead of TLSv1.3", judge([line.replace("TLSv1.3", "TLSv1.2") for line in GOOD])["failure"])
        self.assertIn("fewer than 4", judge(GOOD[:1] + GOOD[2:])["failure"])


TAKEN_BACK = ["the update did not confirm itself. return to the previous firmware.", "RX secure boot program",
              "bank1(temporary area) on code flash integrity check...(the update was taken back) OK",
              "RX secure boot program", *START, "[ERROR] OTA is failed!"]
NEW = "Application version 0.9.4"


def started(*lines):
    return ["[INFO] Received OTA Job.", "[INFO] Activate Image event Received", "RX secure boot program", *lines, *TAKEN_BACK]


STOPS = started(*(f"bank0(execute area) is on trial. start {number} of 3." for number in (1, 2, 3)))
OFFLINE = started("bank0(execute area) is on trial. start 1 of 3.", NEW)
RETURNED = [*START, *STOPS, *OFFLINE, "[INFO] No pending jobs."]


def judge_rollback(lines):
    observer = tool.RollbackObserver("0.9.4", "TLSv1.3")
    for number, line in enumerate(lines):
        observer.consume_line(line, number)
    return observer.summary()


class RollbackTests(unittest.TestCase):
    def test_the_device_returns_from_both_updates(self):
        summary = judge_rollback(RETURNED)
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(["0.9.3", "0.9.3", "0.9.4", "0.9.3"], summary["versions_seen"])

    def test_every_step_is_needed(self):
        for index, line in enumerate(RETURNED):
            if line != "RX secure boot program":
                with self.subTest(missing=index, line=line):
                    self.assertFalse(judge_rollback(RETURNED[:index] + RETURNED[index + 1:])["success"])

    def test_the_update_can_start_again_before_it_gives_up(self):
        index = RETURNED.index(NEW) + 1
        again = ["RX secure boot program", "bank0(execute area) is on trial. start 2 of 3.", NEW]
        self.assertTrue(judge_rollback(RETURNED[:index] + again + RETURNED[index:])["success"])

    def test_an_accepted_update_fails(self):
        index = RETURNED.index(NEW) + 1
        for line in ("[INFO] New image has higher version than current image, accepted!", "[INFO] The new image is permanent."):
            self.assertIn("accepted the update", judge_rollback(RETURNED[:index] + [line] + RETURNED[index:])["failure"])

    def test_the_versions_must_be_the_expected_ones(self):
        last = len(RETURNED) - 1 - RETURNED[::-1].index(START[0])
        for index, version in ((last, "0.9.4"), (RETURNED.index(NEW), "0.9.3"), (RETURNED.index(START[0], 1), "0.9.4")):
            lines = RETURNED[:index] + [f"Application version {version}"] + RETURNED[index + 1:]
            self.assertIn("started instead of", judge_rollback(lines)["failure"])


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
            observer = tool.RejectionObserver("0.9.2", "TLSv1.3")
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
        summary, resets = self.observe([b"Application version 0.9.3\nCellular init failed\n", text])
        self.assertTrue(summary["success"], summary["failure"])
        self.assertEqual(1, resets)
        summary, resets = self.observe([b"Cellular init failed\n"] * 3)
        self.assertIn("did not start after 2 resets", summary["failure"])

    def test_silence_names_the_missing_step(self):
        summary, _ = self.observe([b"Application version 0.9.3\n"])
        self.assertEqual("not seen: no signature: job rejected", summary["failure"])


class UpdateTests(unittest.TestCase):
    def test_the_updates_and_the_image_to_install(self):
        """No signature, a signature of an unknown key, and two that the device accepts: the running release and an older one."""
        import rxci_board
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, utils

        known = serialization.load_pem_private_key(rxci_board.TEST_SIGNING_KEY.read_bytes(), password=None).public_key()

        def signed(signature, image):
            try:
                known.verify(signature, image, ec.ECDSA(hashes.SHA256()))
            except InvalidSignature:
                return False
            return True

        commands = []
        board = SimpleNamespace(run=lambda command, **kw: commands.append([str(part) for part in command]))
        old, new = ((number).to_bytes(4, "little") + b"firmware" * 100 for number in (0x00090002, 0x00090003))
        with tempfile.TemporaryDirectory() as folder:
            logs, payload = Path(folder) / "logs", Path(folder) / "candidate.bin"
            payload.write_bytes(new)
            app = Path(folder) / "app.rsu"
            app.write_bytes(b"Renesas\xfe".ljust(0x200, b"\xff") + old)
            running, older, version = rxci_board.rejection_images(logs, app, payload)
            self.assertEqual("0.9.2", version)
            image = running.read_bytes()
            self.assertEqual((b"Renesas\xfe", new), (image[:8], image[0x200:]))
            raw = image[0x2C:0x6C]
            self.assertTrue(signed(utils.encode_dss_signature(*(int.from_bytes(raw[i:i + 32], "big") for i in (0, 32))), new))

            rxci_board.create_failing_updates(board, logs, "thing", payload, older, logs / "signer.pem", "0.9.3", version,
                                              "bucket", "role", "prefix", {})
            values = [dict(zip(command, command[1:])) for command in commands]
            self.assertEqual([True, False, False, False], ["--unsigned" in command for command in commands])
            self.assertEqual(["0.9.3", "0.9.3", "0.9.3", "0.9.2"], [value["--file-version"] for value in values])
            self.assertEqual([new, new, new, old], [Path(value["--input-payload"]).read_bytes() for value in values])
            self.assertEqual([False, True, True], [signed(Path(value["--custom-signature-der"]).read_bytes(),
                                                          Path(value["--input-payload"]).read_bytes()) for value in values[1:]])
            self.assertEqual(4, len({value["--artifact-dir"] for value in values}))

    def test_aws_must_show_every_job_as_failed(self):
        import rxci_board

        def check(statuses):
            client = SimpleNamespace(describe_job_execution=lambda jobId, thingName: {"execution": {"status": statuses[jobId]}})
            session = SimpleNamespace(client=lambda *args, **kw: client)
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(rxci_board.time, "sleep"), mock.patch("builtins.print"):
                for name, job in zip(rxci_board.REJECTED_FOLDERS, statuses):
                    (Path(folder) / name).mkdir()
                    (Path(folder) / name / "ota_job_meta.json").write_text(json.dumps({"aws_iot_job_id": job}), encoding="utf-8")
                rxci_board.require_failed_jobs(Path(folder), session, "thing", rxci_board.REJECTED_FOLDERS)
        jobs = dict.fromkeys(("one", "two", "three", "four"), "FAILED")
        check(jobs)
        with self.assertRaisesRegex(RuntimeError, "as IN_PROGRESS"):
            check({**jobs, "four": "IN_PROGRESS"})


if __name__ == "__main__":
    unittest.main()
