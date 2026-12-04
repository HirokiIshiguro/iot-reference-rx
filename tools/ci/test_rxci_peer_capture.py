import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from rxci_peer_capture import capture_peer, stop_capture


class PeerCaptureTests(unittest.TestCase):
    def test_failed_measurement_stops_capture_and_keeps_only_header_fields(self):
        process = Mock()
        rendered = "tcp.seq_raw\ttcp.ack_raw\ttcp.window_size\n1\t2\t256\n"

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
                  self.assertRaisesRegex(RuntimeError, "observer failed")):
                with capture_peer(repo):
                    raise RuntimeError("observer failed")
            self.assertEqual(rendered, (repo / "peer-tcp.tsv").read_text())
            self.assertFalse(list(repo.rglob("*.pcap")))
        process.stdin.close.assert_called_once()
        process.wait.assert_called_once_with(timeout=8)

    def test_ssh_failure_does_not_change_the_measurement_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            with patch("rxci_peer_capture.subprocess.Popen", side_effect=OSError("fixture")):
                with capture_peer(repo):
                    self.assertTrue((repo / "peer-capture.log").is_file())
            self.assertIn("could not start", (repo / "peer-capture.log").read_text())
            self.assertFalse((repo / "peer-tcp.tsv").exists())

    def test_unresponsive_local_ssh_process_is_reaped(self):
        process = Mock()
        process.wait.side_effect = [subprocess.TimeoutExpired("ssh", 8), 0]
        stop_capture(process)
        process.kill.assert_called_once()
        self.assertEqual(2, process.wait.call_count)
