"""Test results of a pipeline for the public page (docs/details/ci-pipeline.md).

tools/qc-evidence stores the results and builds the page. This file connects it with the jobs of this repository.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "qc-evidence" / "src"
SPECIFICATION = ROOT / "docs" / "test-coverage.json"
FOLDER = "out/results"
FILE = "results.json"
RELEASE_TAGS = r"v[0-9A-Za-z.-]+-saffti-\d+\.\d+\.\d+"
# The child pipeline has its own number and source, so the plan passes on what the page shows.
RUN_VARIABLES = ("CI_PROJECT_URL", "CI_COMMIT_SHA", "CI_COMMIT_REF_NAME", "CI_PIPELINE_ID", "CI_PIPELINE_SOURCE",
                 "CI_PIPELINE_CREATED_AT")
# The jobs that use the tool check out this submodule only. .gitmodules says "update = none" for it, so that
# no build fetches it; --checkout fetches it here.
CHECKOUT = {"GIT_SUBMODULE_STRATEGY": "normal", "GIT_SUBMODULE_PATHS": "tools/qc-evidence",
            "GIT_SUBMODULE_UPDATE_FLAGS": "--checkout", "GIT_DEPTH": "1"}


def qc_evidence(*command) -> int:
    if not TOOL.is_dir():
        raise SystemExit("Run first: git submodule update --init --checkout tools/qc-evidence")
    return subprocess.run([sys.executable, "-B", "-m", "qc_evidence", *map(str, command)],
                          env={**os.environ, "PYTHONPATH": str(TOOL), "PYTHONUTF8": "1"}).returncode


def with_catalog(catalog: dict, command: list, *options) -> int:
    """Run a command of the tool that reads the requirements and the tests."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "catalog.json"
        path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        return qc_evidence(*command, "--spec", SPECIFICATION, "--catalog", path, *options)


def coverage(action: str, catalog: dict, *options) -> int:
    return with_catalog(catalog, ["coverage", action], *options)


def write_command(number: str, junit: str = "", measured: str = "") -> str:
    """Last step of a job: the result of its test, and the values that the test measured."""
    return (f"PYTHONPATH=tools/qc-evidence/src python3 -B -m qc_evidence results write --folder {FOLDER} --test {number}"
            + (f" --junit {junit}" if junit else "") + (f" --measured {measured}" if measured else ""))


def measurements(benchmarks: Path, number=str) -> dict:
    """number: turns the number of the benchmark project into the one of the page. Condition -> TLS implementation -> value, from the records of the benchmark jobs."""
    found: dict = {}
    for path in sorted(benchmarks.glob("*/records.json")):
        for record in json.loads(path.read_text(encoding="utf-8")):
            if not record.get("comparison_only"):
                found.setdefault(number(record["condition"]), {})[record["backend"]] = {
                    "value": record["value"], "unit": record["unit"], "url": record.get("job_url", "")}
    return found


def store(catalog: dict, number=str) -> int:
    path = ROOT / "out" / "measurements.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(measurements(ROOT / "out" / "benchmarks", number)), encoding="utf-8")
    (ROOT / FOLDER).mkdir(exist_ok=True)
    return with_catalog(catalog, ["results", "store"], "--folder", ROOT / FOLDER, "--measurements", path,
                        "--run", os.environ["RXCI_RUN"], "--out", ROOT / FILE)
