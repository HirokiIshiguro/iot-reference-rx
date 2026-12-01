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
                    (repo / log).write_text(f"SSID={secret}\nmissing DUAL SUMMARY\n", encoding="utf-8")
                    (repo / "lanbench.log").write_text(f"IP identifier {secret}\n[LANBENCH] FAIL\n", encoding="utf-8")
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
                self.assertNotIn(secret, console.getvalue())
                for path in artifact.rglob("*"):
                    if path.is_file():
                        self.assertNotIn(secret, path.read_text(encoding="utf-8"))
                self.assertIn(secret, (repo / log).read_text(encoding="utf-8"))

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
            log = b"full original contents\n[LANBENCH] PASS\n"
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
