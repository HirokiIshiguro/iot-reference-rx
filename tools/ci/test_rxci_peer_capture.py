import contextlib
import io
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from rxci_peer_capture import CAPTURE_COMMAND, NO_CAPTURE, capture_peer, peer_clients, stop_capture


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

    def test_failed_measurement_stops_capture_and_keeps_only_header_fields(self):
        process = Mock()
        rendered = ("ip.src\tip.dst\ttcp.seq_raw\ttcp.ack_raw\ttcp.window_size\n"
                    "192.168.10.58\t192.168.10.212\t1\t2\t256\n"
                    "192.168.10.212\t192.168.10.64\t1\t2\t256\n")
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
        self.assertIn("shared during the measurement: 192.168.10.58, 192.168.10.64", console.getvalue())

    def test_board_alone_is_not_reported_as_sharing(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / "peer-tcp.tsv"
            table.write_text("ip.src\tip.dst\n192.168.10.58\t192.168.10.212\n192.168.10.212\t192.168.10.58\n")
            self.assertEqual(["192.168.10.58"], peer_clients(table))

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
