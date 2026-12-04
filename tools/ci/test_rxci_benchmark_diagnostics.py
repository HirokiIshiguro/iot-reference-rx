"""The benchmark stage retains evidence without publishing plaintext logs."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import rxci
import rxci_benchmark
import rxci_benchmark_diagnostics as diagnostics


class BenchmarkDiagnosticsTests(unittest.TestCase):
    def test_failure_of_either_measurement_path_keeps_a_safe_tail_and_artifact(self):
        for project, name, operation, log in (
            (178, "rx72n:sw:speed", "measure", "measure.log"),
            (221, "rx671:tsip:tls12:tcp", "newer_measure", "observe.log"),
        ):
            with self.subTest(project=project), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                repo, output = root / "bench", root / "out"
                repo.mkdir()
                secret = "fixture-secret-with-unrecognizable-content"

                def fail(*_args, **_kwargs):
                    (repo / log).write_text(f"password={secret}\nmissing DUAL SUMMARY\n", encoding="utf-8")
                    (repo / "lanbench.log").write_text(f"peer=192.0.2.15 password={secret}\n[LANBENCH] FAIL\n", encoding="utf-8")
                    (repo / "results").mkdir()
                    (repo / "results/summary.json").write_text(
                        json.dumps({"passed": False, "errors": [f"missing firmware PASS marker: {secret}"]}),
                        encoding="utf-8",
                    )
                    raise RuntimeError("fixture measurement failed")

                registry = {"boards": {name.split(":")[0]: {}}, "benchmarks": [
                    {"project_id": project, "name": name, "board": name.split(":")[0]},
                ]}
                console = io.StringIO()
                with (patch.object(sys, "argv", ["rxci_benchmark.py", "measure", name]),
                      patch.object(rxci_benchmark, "load_registry", return_value=registry),
                      patch.object(rxci_benchmark, "enter_venv"),
                      patch.object(rxci_benchmark, "paths", return_value=(repo, output)),
                      patch.object(rxci_benchmark, operation, side_effect=fail),
                      redirect_stdout(console),
                      self.assertRaisesRegex(RuntimeError, "fixture measurement failed")):
                    rxci_benchmark.main()

                artifact = output / "measurement/diagnostics"
                capture = json.loads((artifact / "capture.json").read_text(encoding="utf-8"))
                self.assertTrue(capture["measurement_failed"])
                self.assertFalse(capture["originals_encrypted"])
                self.assertCountEqual([log, "lanbench.log", "results/summary.json"], capture["files"])
                self.assertIn("missing DUAL SUMMARY", console.getvalue())
                self.assertIn("missing firmware PASS marker", console.getvalue())
                self.assertIn("peer=192.0.2.15", console.getvalue())
                self.assertIn("peer=192.0.2.15", (artifact / "lanbench.log").read_text(encoding="utf-8"))
                self.assertNotIn(secret, console.getvalue())
                for path in artifact.rglob("*"):
                    if path.is_file():
                        self.assertNotIn(secret, path.read_text(encoding="utf-8"))
                self.assertIn(secret, (repo / log).read_text(encoding="utf-8"))

    def test_provision_timeout_reason_survives_a_tail_full_of_heartbeats(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            reason = "TimeoutError: prompt not observed after command: CLI"
            heartbeats = "\n".join(f"alive tick={tick}" for tick in range(diagnostics.TAIL_LINES + 1))
            (repo / "provision.log").write_text(f"{reason}\n{heartbeats}\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()) as console:
                diagnostics.publish_diagnostics(repo, repo / "out", {}, failed=True)
            self.assertIn(reason, console.getvalue())
            self.assertIn(f"alive tick={diagnostics.TAIL_LINES}", console.getvalue())

    def test_certificate_failure_keeps_cli_selection_before_the_tail(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            milestones = [
                "Press CLI and enter", "[cli] select on console readiness",
                "[cli] host UART wrote 5/5 selection bytes",
                "[CLI_RX] selection expired queued=0 queue_drops=0 sci_errors=0",
            ]
            lines = milestones + ["alive tick=1"] * diagnostics.TAIL_LINES
            (repo / "certificate.log").write_text("\n".join(lines), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as console:
                diagnostics.publish_diagnostics(repo, repo / "out", {}, failed=True)
            for message in milestones:
                self.assertIn(message, console.getvalue())

    def test_success_protects_complete_capture_and_keeps_console_quiet(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("Artifact protection requires cryptography")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "bench"
            repo.mkdir()
            path = root / "fixture-key"
            path.write_bytes(b"test-only key")
            log = b'password="full original contents"\n[LANBENCH] PASS\n'
            (repo / "observe.log").write_bytes(log)
            protected = root / "artifact"
            with patch.dict(os.environ, {"RXCI_TEST_FILE": str(path)}), redirect_stdout(io.StringIO()) as console:
                diagnostics.publish_diagnostics(repo, protected, {"private_key_variable": "RXCI_TEST_FILE"},
                                                failed=False)
            self.assertEqual("", console.getvalue())
            capture = json.loads((protected / "capture.json").read_text(encoding="utf-8"))
            self.assertTrue(capture["originals_encrypted"])
            self.assertNotIn("full original contents", (protected / "observe.log").read_text(encoding="utf-8"))
            helper = Path(diagnostics.__file__).with_name("protect_secret_artifact.py")
            archive = root / "decrypted.zip"
            subprocess.run([sys.executable, str(helper), "decrypt", "--input",
                            str(protected / "diagnostics.zip.enc"), "--output", str(archive),
                            "--secret-env", "RXCI_TEST_FILE", "--context", "benchmark-measurement"],
                           env={**os.environ, "RXCI_TEST_FILE": str(path)}, check=True, capture_output=True)
            with zipfile.ZipFile(archive) as bundle:
                self.assertEqual(log, bundle.read("observe.log"))

    def test_redaction_keeps_network_and_device_fields_and_hides_credentials(self):
        text = (
            "2026-12-02T03:21:15 [LANBENCH] phase=TLS_SINK kbps=4400 PASS "
            "connect [2001:db8::7]:5443 ok endpoint=fixture.example.com\n"
            "03:21:16 FAIL error=0x1234 handshake rejected host=192.0.2.15 "
            'MAC=aa:bb:cc:dd:ee:ff SSID="fixture network"\n'
            "DHCP offer C0000207ip accepted\n"
            "Established TCP connection with 192.0.2.9.\n"
            "rfp-cli -t e2l:FIXTURE123 -auth id fixture-auth\n"
            "passphrase=fixture wifi password connected phase=POST_JOIN\n"
            "Authorization: Bearer fixture-bearer\n"
            "Cellular bearer context connected\n"
            "https://user:fixture-url-password@fixture.example.com/\n"
            "-----BEGIN PRIVATE KEY-----\nfixture-private-body\n-----END PRIVATE KEY-----\n"
            "-----BEGIN CERTIFICATE-----\nfixture-public-certificate\n-----END CERTIFICATE-----\n"
            "build child reported fixture-ci-token\n"
        )
        with patch.dict(os.environ, {
            "RXCI_TEST_SESSION_TOKEN": "fixture-ci-token",
            "RXCI_TEST_ENDPOINT": "fixture.example.com",
            "RXCI_TEST_SSID": "fixture network",
        }):
            safe = diagnostics.redact_text(text)
        for expected in ("03:21:15", "phase=TLS_SINK", "kbps=4400", "PASS", "5443 ok",
                         "FAIL error=0x1234 handshake rejected", "2001:db8::7", "192.0.2.15",
                         "fixture.example.com", "aa:bb:cc:dd:ee:ff", "fixture network", "C0000207ip",
                         "192.0.2.9.", "e2l:FIXTURE123", "connected phase=POST_JOIN",
                         "fixture-public-certificate", "Cellular bearer context connected"):
            self.assertIn(expected, safe)
        for secret in ("fixture-auth", "fixture wifi password", "fixture-bearer",
                       "fixture-url-password", "fixture-private-body", "fixture-ci-token"):
            self.assertNotIn(secret, safe)

        data = diagnostics.public_summary(json.dumps({
            "errors": ["connect failed with errno -8 peer=fixture.example.com"],
            "device_id": 123456, "password": "fixture-password",
            "measurements": [{"phase": "TLS_SINK", "kbps": 4400}],
        }))
        self.assertEqual(123456, data["device_id"])
        self.assertEqual("[redacted]", data["password"])
        self.assertIn("peer=fixture.example.com", data["errors"][0])
        self.assertEqual([{"phase": "TLS_SINK", "kbps": 4400}], data["measurements"])

    @unittest.skipIf(os.name == "nt", "The board runner uses Linux locks")
    def test_board_rfp_console_and_failure_keep_emulator_identity_and_hide_auth(self):
        from rxci_board import Board

        board = Board.__new__(Board)
        argv = ["rfp-cli", "-t", "e2l:FIXTURE123", "-auth", "id", "fixture-auth", "-sig"]
        process = subprocess.CompletedProcess(argv, 1, stdout="tool FIXTURE123 found; error=0x1234\n")
        with (patch("rxci_board.subprocess.run", return_value=process),
              redirect_stdout(io.StringIO()) as console,
              self.assertRaises(subprocess.CalledProcessError) as raised):
            board.run(argv, label="fixture")
        self.assertIn("error=0x1234", console.getvalue())
        self.assertIn("FIXTURE123", console.getvalue())
        self.assertIn("FIXTURE123", str(raised.exception))
        self.assertNotIn("fixture-auth", console.getvalue())
        self.assertNotIn("fixture-auth", str(raised.exception))

    def test_empty_capture_still_has_an_always_uploaded_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            diagnostics.publish_diagnostics(root / "missing", root / "out", {}, failed=True)
            capture = json.loads((root / "out/capture.json").read_text(encoding="utf-8"))
            self.assertEqual([], capture["files"])
            self.assertTrue(capture["measurement_failed"])
        registry = rxci.load_registry()
        jobs, summary = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=registry["axes"]["board"])
        for name in summary["benchmarks"]:
            with self.subTest(job=name):
                self.assertEqual("always", jobs[name]["artifacts"]["when"])
                self.assertEqual("maintainer", jobs[name]["artifacts"]["access"])
                self.assertTrue(jobs[name]["artifacts"]["paths"][0].endswith("/measurement/"))
