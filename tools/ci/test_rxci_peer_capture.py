import contextlib
import io
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from rxci_peer_capture import CAPTURE_COMMAND, CUT_SHORT, NO_CAPTURE, PEER, SHARED, capture_peer, peer_use, stop_capture

BOARD, OTHER = "192.168.10.58", "192.168.10.64"
HEADER = "frame.time_epoch\tip.src\tip.dst\ttcp.srcport\ttcp.dstport\ttcp.flags\n"
SYN, SYN_ACK, ACK, FIN, RST = "0x0002", "0x0012", "0x0010", "0x0011", "0x0004"


def packet(moment, client, port, flags, reply=False, peer_port=5001):
    """Render one tshark row for a packet to the peer, or from it."""
    ends = [(client, port), (PEER, peer_port)]
    (source, source_port), (target, target_port) = reversed(ends) if reply else ends
    return f"{moment:.6f}\t{source}\t{target}\t{source_port}\t{target_port}\t{flags}\n"


class PeerCaptureTests(unittest.TestCase):
    def test_peer_account_follows_the_account_of_the_runner(self):
        self.assertIn("192.168.10.103", CAPTURE_COMMAND)
        self.assertFalse([argument for argument in CAPTURE_COMMAND if "@" in argument or argument == "-l"])

    def test_refused_connection_is_reported_in_the_job_log(self):
        process = Mock()
        process.poll.return_value = 255
        console = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            with (patch("rxci_peer_capture.subprocess.Popen", return_value=process),
                  contextlib.redirect_stdout(console), capture_peer(repo)):
                pass
            self.assertIn("did not open eth0", (repo / "peer-capture.log").read_text())
            self.assertFalse((repo / "peer-tcp.tsv").exists())
        self.assertEqual(f"{NO_CAPTURE}\n", console.getvalue())

    def test_capture_that_reached_a_cap_is_reported(self):
        def launch(_command, *, stdout, **_options):
            stdout.write(b"\0" * 24)
            stdout.flush()
            return process

        def decode(argv, *, stdout, **_options):
            stdout.write(HEADER + packet(100, BOARD, 1, SYN) + packet(100, OTHER, 1, SYN) + packet(102, BOARD, 1, FIN))
            return subprocess.CompletedProcess(argv, 0)

        for name, state, expected in (("running", None, []), ("ended by itself", 0, [CUT_SHORT])):
            process, console = Mock(), io.StringIO()
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                with (patch("rxci_peer_capture.subprocess.Popen", side_effect=launch),
                      patch("rxci_peer_capture.subprocess.run", side_effect=decode),
                      contextlib.redirect_stdout(console), capture_peer(Path(directory))):
                    process.poll.return_value = state
                self.assertEqual([*expected, f"{SHARED} for 2.0 s: {BOARD}, {OTHER}"], console.getvalue().splitlines())

    def test_failed_measurement_stops_capture_and_keeps_only_header_fields(self):
        process = Mock()
        process.poll.return_value = None
        rendered = HEADER + "".join((
            packet(100, OTHER, 1, SYN), packet(103, BOARD, 2, SYN),
            packet(104.5, OTHER, 1, FIN, reply=True), packet(106, BOARD, 2, FIN)))
        console = io.StringIO()

        def launch(_command, *, stdout, **_options):
            stdout.write(b"pcap header plus private wire bytes")
            stdout.flush()
            return process

        def decode(argv, *, stdout, **_options):
            self.assertIn("tcp.seq_raw", argv)
            self.assertIn("tcp.ack_raw", argv)
            self.assertIn("tcp.window_size", argv)
            self.assertNotIn("tcp.payload", argv)
            stdout.write(rendered)
            return subprocess.CompletedProcess(argv, 0)

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            with (patch("rxci_peer_capture.subprocess.Popen", side_effect=launch),
                  patch("rxci_peer_capture.subprocess.run", side_effect=decode),
                  contextlib.redirect_stdout(console),
                  self.assertRaisesRegex(RuntimeError, "observer failed")):
                with capture_peer(repo):
                    raise RuntimeError("observer failed")
            self.assertEqual(rendered, (repo / "peer-tcp.tsv").read_text())
            self.assertFalse(list(repo.rglob("*.pcap")))
        process.stdin.close.assert_called_once()
        process.wait.assert_called_once_with(timeout=8)
        self.assertEqual(f"{SHARED} for 1.5 s: {BOARD}, {OTHER}\n", console.getvalue())

    def test_unusable_extraction_is_reported_without_changing_the_verdict(self):
        header, row = HEADER, packet(100, BOARD, 1, SYN)
        cases = {
            "no packets": (header, 0, "holds no lanbenchd packets"),
            "no output": ("", 0, "holds no lanbenchd packets"),
            "tshark error": (header + row, 1, "exited with 1"),
            "timeout": (header + row, subprocess.TimeoutExpired("tshark", 25), "extraction failed"),
            "tshark missing": ("", OSError("fixture"), "extraction failed"),
            "cut row": (header + row + "101.0\t192.168", 0, "not readable"),
        }

        def launch(_command, *, stdout, **_options):
            stdout.write(b"\0" * 24)
            stdout.flush()
            return Mock()

        for name, (rendered, outcome, reason) in cases.items():
            def decode(argv, *, stdout, **_options):
                stdout.write(rendered)
                if isinstance(outcome, Exception):
                    raise outcome
                return subprocess.CompletedProcess(argv, outcome)

            console = io.StringIO()
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                repo = Path(directory)
                with (patch("rxci_peer_capture.subprocess.Popen", side_effect=launch),
                      patch("rxci_peer_capture.subprocess.run", side_effect=decode),
                      contextlib.redirect_stdout(console), capture_peer(repo)):
                    pass
                self.assertEqual(f"{NO_CAPTURE}\n", console.getvalue())
                self.assertIn(reason, (repo / "peer-capture.log").read_text())

    def test_unreadable_table_keeps_the_measurement_result(self):
        def launch(_command, *, stdout, **_options):
            stdout.write(b"\0" * 24)
            stdout.flush()
            return Mock()

        def measure(repo, failure):
            with capture_peer(repo):
                if failure:
                    raise failure

        errors = (OSError("fixture"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "fixture"), KeyError("ip.src"))
        for error in errors:
            for failure in (None, RuntimeError("observer failed")):
                console = io.StringIO()
                with self.subTest(error=error, failure=failure), tempfile.TemporaryDirectory() as directory:
                    repo = Path(directory)
                    with (patch("rxci_peer_capture.subprocess.Popen", side_effect=launch),
                          patch("rxci_peer_capture.subprocess.run", return_value=Mock(returncode=0)),
                          patch("rxci_peer_capture.peer_use", side_effect=error),
                          contextlib.redirect_stdout(console)):
                        if failure:
                            with self.assertRaisesRegex(RuntimeError, "observer failed"):
                                measure(repo, failure)
                        else:
                            measure(repo, failure)
                    self.assertEqual(f"{NO_CAPTURE}\n", console.getvalue())
                    self.assertIn("not readable", (repo / "peer-capture.log").read_text())

    def test_only_the_time_with_two_connected_clients_counts_as_shared(self):
        board = [packet(100, BOARD, 1, SYN), packet(100.1, BOARD, 1, SYN_ACK, reply=True),
                 packet(105, BOARD, 1, ACK), packet(110, BOARD, 1, FIN)]
        cases = {
            "board alone": ([], 0),
            "two connections of the board": ([packet(104, BOARD, 2, SYN), packet(108, BOARD, 2, FIN)], 0),
            "other client before": ([packet(90, OTHER, 3, SYN), packet(99, OTHER, 3, FIN)], 0),
            "other client after": ([packet(111, OTHER, 3, SYN), packet(112, OTHER, 3, RST)], 0),
            "inside": ([packet(104, OTHER, 3, SYN), packet(106.5, OTHER, 3, FIN)], 2.5),
            "partly": ([packet(95, OTHER, 3, SYN), packet(101, OTHER, 3, FIN)], 1),
            "two parallel connections": ([packet(104, OTHER, 3, SYN), packet(104, OTHER, 4, SYN),
                                          packet(106, OTHER, 3, FIN), packet(107, OTHER, 4, FIN)], 3),
            "opened before the capture": ([packet(103, OTHER, 3, FIN)], 3),
            "never closed": ([packet(108, OTHER, 3, SYN)], 2),
            "between two connections from one port": (
                [packet(112, OTHER, 1, SYN), packet(115, OTHER, 1, RST),
                 packet(180, BOARD, 1, SYN), packet(180.1, BOARD, 1, SYN_ACK, reply=True),
                 packet(185, BOARD, 1, RST)], 0),
            "between connections from one port to two peer ports": (
                [packet(112, OTHER, 1, SYN), packet(115, OTHER, 1, RST),
                 packet(180, BOARD, 1, SYN, peer_port=5443), packet(185, BOARD, 1, RST, peer_port=5443)], 0),
            "during the second connection from one port": (
                [packet(180, BOARD, 1, SYN), packet(181, OTHER, 1, SYN),
                 packet(183, OTHER, 1, FIN), packet(185, BOARD, 1, FIN)], 2),
            "opened before the capture and again from the same port": (
                [packet(102, OTHER, 3, FIN), packet(107, OTHER, 3, SYN), packet(108, OTHER, 3, FIN)], 3),
        }
        for name, (rows, seconds) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                table = Path(directory) / "peer-tcp.tsv"
                table.write_text(HEADER + "".join(board + rows))
                clients, shared = peer_use(table)
                self.assertEqual([BOARD, OTHER] if any(OTHER in row for row in rows) else [BOARD], clients)
                self.assertAlmostEqual(seconds, shared, places=3)

    def test_ssh_failure_does_not_change_the_measurement_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            console = io.StringIO()
            with (patch("rxci_peer_capture.subprocess.Popen", side_effect=OSError("fixture")),
                  contextlib.redirect_stdout(console), capture_peer(repo)):
                self.assertTrue((repo / "peer-capture.log").is_file())
            self.assertEqual(f"{NO_CAPTURE}\n", console.getvalue())
            self.assertIn("could not start", (repo / "peer-capture.log").read_text())
            self.assertFalse((repo / "peer-tcp.tsv").exists())

    def test_unresponsive_local_ssh_process_is_reaped(self):
        process = Mock()
        process.wait.side_effect = [subprocess.TimeoutExpired("ssh", 8), 0]
        stop_capture(process)
        process.kill.assert_called_once()
        self.assertEqual(2, process.wait.call_count)
