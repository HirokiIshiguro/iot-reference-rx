"""Exercise the generated benchmark CLI argv without running job actions."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import rxci
import rxci_benchmark


ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / rxci.BENCHMARK_TOOL
VENV_ACTIONS = {"measure", "finish", "peer-up", "peer-down"}


class BenchmarkCliTests(unittest.TestCase):
    def test_all_generated_commands_parse_and_linux_venv_keeps_the_entrypoint(self):
        registry = rxci.load_registry()
        jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=registry["axes"]["board"])
        commands = {}
        for job in jobs.values():
            if not isinstance(job, dict):
                continue
            for command in job.get("script", []) + job.get("after_script", []):
                argv = shlex.split(command)
                if argv[1:2] == [rxci.BENCHMARK_TOOL]:
                    # Prefer the RX65N spelling so measure and finish take the virtualenv path.
                    if argv[2] not in commands or argv[-1] == "rx65n:sw:tls12:speed":
                        commands[argv[2]] = argv
        self.assertEqual({"prepare", "retire", "build", "measure", "finish", "record", "peer-up", "peer-down"},
                         commands.keys())
        with tempfile.TemporaryDirectory() as directory:
            fixtures = Path(directory)
            (fixtures / "sitecustomize.py").write_text(textwrap.dedent("""
                import argparse
                import json
                import os
                from pathlib import Path

                parse = argparse.ArgumentParser.parse_args

                def probe(parser, *args, **kwargs):
                    parsed = parse(parser, *args, **kwargs)
                    Path.home = classmethod(lambda cls: Path(os.environ["RXCI_TEST_HOME"]))
                    if parsed.action in {"measure", "finish", "peer-up", "peer-down"}:
                        from rxci import enter_venv
                        enter_venv()
                    print(json.dumps([parsed.action, parsed.names, parser.prog, os.environ.get("RXCI_VENV")]))
                    raise SystemExit(0)

                argparse.ArgumentParser.parse_args = probe
            """), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(fixtures), "RXCI_TEST_HOME": directory}
            env.pop("RXCI_VENV", None)
            if os.name != "nt":
                digest = hashlib.sha256(TOOL.with_name("requirements.txt").read_bytes()).hexdigest()[:16]
                venv = fixtures / ".cache" / "rxci" / f"venv-{digest}"
                (venv / "bin").mkdir(parents=True)
                (venv / "bin" / "python").symlink_to(sys.executable)
                (venv / "ready").touch()
            for action, argv in commands.items():
                with self.subTest(action=action):
                    result = subprocess.run([sys.executable, *argv[1:]], cwd=ROOT, env=env,
                                            capture_output=True, text=True, timeout=30)
                    self.assertEqual(0, result.returncode, result.stderr)
                    expected_venv = "1" if os.name != "nt" and action in VENV_ACTIONS else None
                    self.assertEqual([action, argv[3:], TOOL.name, expected_venv], json.loads(result.stdout))


class RetiredBenchmarkSourceTests(unittest.TestCase):
    def test_retire_removes_readonly_git_pack(self):
        with tempfile.TemporaryDirectory() as directory:
            seed = Path(directory) / "rxci-bench-src-123"
            pack = seed / ".git" / "objects" / "pack" / "pack-fixture.idx"
            pack.parent.mkdir(parents=True)
            pack.write_bytes(b"fixture")
            pack.chmod(stat.S_IREAD)
            rxci_benchmark.retire_source(seed)
            self.assertFalse(seed.exists())
            self.assertFalse(seed.with_suffix(".retired").exists())

    def test_only_old_marked_benchmark_sources_are_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stale, active, recent, current = (root / f"rxci-bench-src-{n}" for n in range(1, 5))
            for path in (stale, active, recent, current):
                path.mkdir()
            with patch.object(rxci_benchmark, "remove_source", side_effect=PermissionError("fixture")):
                with self.assertRaises(PermissionError):
                    rxci_benchmark.retire_source(stale)
            recent.with_suffix(".retired").touch()
            current.with_suffix(".retired").touch()
            unrelated = root / "rxci-bench-src-foreign"
            unrelated.mkdir()
            unrelated.with_suffix(".retired").touch()
            past = time.time() - rxci_benchmark.RETIRED_SOURCE_AGE - 5
            for path in (stale, current, unrelated):
                os.utime(path.with_suffix(".retired"), (past, past))
            rxci_benchmark.retry_retired_sources(current)
            self.assertFalse(stale.exists())
            self.assertFalse(stale.with_suffix(".retired").exists())
            self.assertTrue(all(path.is_dir() for path in (active, recent, current, unrelated)))

    def test_a_build_that_moves_the_parent_source_fails(self):
        commit = "a" * 40
        for project in (212, 178):
            with self.subTest(project=project), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, seed = root / "repo/external/iot-reference-rx", root / "seed"
                (seed / ".git").mkdir(parents=True)
                (seed / ".git/rxci-benchmark-source.ready").write_text(commit, encoding="ascii")
                heads = {seed: commit, parent: commit}

                def move(*_args, **_kwargs):
                    heads[parent] = "b" * 40

                with (patch.dict(os.environ, {"CI_COMMIT_SHA": commit}),
                      patch.object(rxci_benchmark, "ROOT", root),
                      patch.object(rxci_benchmark, "paths", return_value=(root / "repo", root / "out")),
                      patch.object(rxci_benchmark, "benchmark_checkout", return_value=parent),
                      patch.object(rxci_benchmark, "source_path", return_value=seed),
                      patch.object(rxci_benchmark, "artifact_commit"),
                      patch.object(rxci_benchmark, "git", side_effect=lambda repo, *_a, **_k: heads[repo]),
                      patch.object(rxci_benchmark, "build_firmware", side_effect=move),
                      patch.object(rxci_benchmark, "run_tree", side_effect=move),
                      self.assertRaisesRegex(ValueError, "Parent checkout differs")):
                    rxci_benchmark.build({}, {"name": "fixture", "project_id": project, "board": "rx671",
                                              "backend": "sw", "variant": "fixture", "commit": "c" * 40})

    def test_prepare_reopens_its_own_source_without_leaving_a_retirement_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seed = root / "rxci-bench-src-9"
            ready = seed / ".git" / "rxci-benchmark-source.ready"
            ready.parent.mkdir(parents=True)
            ready.write_text("a" * 40, encoding="ascii")
            marker = seed.with_suffix(".retired")
            marker.touch()
            with (patch.dict(os.environ, {"CI_PIPELINE_ID": "9"}),
                  patch.object(rxci_benchmark, "check_parent", return_value="a" * 40)):
                rxci_benchmark.prepare({"workspace_root": directory})
            self.assertTrue(ready.is_file())
            self.assertFalse(marker.exists())
