"""Test results of a pipeline, from the single jobs to the public page.

- A test job writes out/results/<test number>.json (``write``).
- The last job of the child pipeline puts all of them into one file and stores it in the
  package registry (``collect``, ``store``), because job artifacts expire.
- The nightly pipeline builds the page from the stored files (``build_page``).

The form of the stored file is described in tools/qc-evidence/src/qc_evidence/coverage_page.py.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = "out/results"
PACKAGE = "test-results"                    # version: number of the pipeline
RELEASE_PACKAGE = "test-results-release"    # version: tag
FILE = "results.json"
NIGHTS = 14                                 # runs on the page
RELEASE_TAG = re.compile(r"v[0-9A-Za-z.-]+-saffti-\d+\.\d+\.\d+")


def write(folder: Path, number: str, junit: Path | None = None) -> dict:
    """Result of this job. junit: written by the test process; without it the job stopped before the verdict."""
    result = {"url": os.environ.get("CI_JOB_URL", "")}
    if junit is None:
        result["result"] = "pass"
    elif junit.is_file():
        case = ET.parse(junit).getroot().find("testcase")
        failure = case.find("failure")
        result.update(result="pass" if failure is None else "fail", seconds=float(case.get("time")))
        if failure is not None:
            result["reason"] = failure.get("message", "")
    else:
        result.update(result="fail", reason="the job stopped before the test process wrote its verdict")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{number}.json").write_text(json.dumps(result) + "\n", encoding="utf-8")
    return result


def collect(folder: Path, benchmarks: Path, run: dict) -> dict:
    """One file for the whole pipeline. A test without a file did not run, and the page says so."""
    tests = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))}
    measurements: dict = {}
    for path in sorted(benchmarks.glob("*/records.json")):
        for record in json.loads(path.read_text(encoding="utf-8")):
            if not record.get("comparison_only"):
                measurements.setdefault(record["condition"], {})[record["backend"]] = {
                    "value": record["value"], "unit": record["unit"], "url": record.get("job_url", "")}
    return {"schema": 1, "run": run, "tests": tests, "measurements": measurements}


def run_of_this_pipeline(environment) -> dict:
    """Read in the parent pipeline: the child pipeline has its own number and source."""
    project, commit = environment["CI_PROJECT_URL"], environment["CI_COMMIT_SHA"]
    nightly = environment.get("CI_PIPELINE_SOURCE") == "schedule"
    return {"id": environment["CI_PIPELINE_ID"], "url": f"{project}/-/pipelines/{environment['CI_PIPELINE_ID']}",
            "commit": commit, "commit_url": f"{project}/-/commit/{commit}", "ref": environment.get("CI_COMMIT_REF_NAME", ""),
            "created": environment["CI_PIPELINE_CREATED_AT"], "nightly": nightly,
            "title": "夜の定期実行" if nightly else "手動の実行"}


# --------------------------------------------------------------------------
# Package registry
# --------------------------------------------------------------------------

def request(path: str, data: bytes | None = None):
    """GitLab API with the token of the job. Returns the bytes, or None when the address does not exist."""
    address = f"{os.environ['CI_API_V4_URL']}/projects/{os.environ['CI_PROJECT_ID']}/{path}"
    query = urllib.request.Request(address, data=data, method="GET" if data is None else "PUT",
                                   headers={"JOB-TOKEN": os.environ["CI_JOB_TOKEN"]})
    try:
        with urllib.request.urlopen(query, timeout=60) as answer:
            return answer.read()
    except urllib.error.HTTPError as error:
        if data is None and error.code == 404:
            return None
        raise


def store(result: dict, package: str = PACKAGE, version: str | None = None) -> None:
    request(f"packages/generic/{package}/{version or result['run']['id']}/{FILE}",
            json.dumps(result, ensure_ascii=False).encode())


def stored(package: str, version: str) -> dict | None:
    data = request(f"packages/generic/{package}/{version}/{FILE}")
    return json.loads(data) if data else None


def stored_runs() -> list[dict]:
    """The last stored runs, newest first."""
    packages = json.loads(request(f"packages?package_type=generic&package_name={PACKAGE}"
                                  "&order_by=created_at&sort=desc&per_page=50"))
    # package_name is a search: it also finds the packages of the releases.
    runs = [stored(PACKAGE, package["version"]) for package in packages if package["name"] == PACKAGE]
    return sorted(filter(None, runs), key=lambda run: run["run"]["created"], reverse=True)


def release_runs(runs: list[dict]) -> dict[str, dict]:
    """Tag -> its result. The first page after a release stores the result of the tagged commit for good."""
    found = {}
    for tag in json.loads(request("repository/tags?search=saffti&per_page=100")):
        name = tag["name"]
        if not RELEASE_TAG.fullmatch(name):
            continue
        result = stored(RELEASE_PACKAGE, name)
        if result is None:
            same = [run for run in runs if run["run"]["commit"] == tag["commit"]["id"]]
            if not same:
                continue        # a release from before the results were stored
            result = max(same, key=lambda run: (sum(test["result"] == "pass" for test in run["tests"].values()),
                                                len(run["measurements"])))
            store(result, RELEASE_PACKAGE, name)
        found[name] = result
    return found


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------

def part_results(specification: dict) -> dict[str, dict]:
    """results.json of every part that publishes its own page. A part that cannot be read counts as unpublished."""
    found = {}
    for part in specification["parts"]:
        if part.get("results_url", "").endswith("/"):
            try:
                with urllib.request.urlopen(part["results_url"] + FILE, timeout=30) as answer:
                    found[part["id"]] = json.loads(answer.read())
            except (OSError, ValueError) as error:
                print(f"{part['id']}: no result ({error})", file=sys.stderr)
    return found


def page(output: Path, runs: list[dict], parts: dict[str, dict], catalog: dict, title: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        def file(name: str, value) -> str:
            path = Path(folder) / f"{name}.json"
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            return str(path)

        command = [sys.executable, "-B", "-m", "qc_evidence", "coverage", "page", "--out", str(output), "--title", title,
                   "--spec", str(ROOT / "docs" / "test-coverage.json"), "--catalog", file("catalog", catalog)]
        for index, run in enumerate(runs):
            command += ["--run", file(f"run-{index}", run)]
        for name, value in parts.items():
            command += ["--part", f"{name}={file(f'part-{name}', value)}"]
        subprocess.run(command, check=True, env={**os.environ, "PYTHONUTF8": "1",
                                                 "PYTHONPATH": str(ROOT / "tools" / "qc-evidence" / "src")})


def build_page(output: Path, catalog: dict) -> None:
    specification = json.loads((ROOT / "docs" / "test-coverage.json").read_text(encoding="utf-8"))
    runs, parts = stored_runs(), part_results(specification)
    nights = [run for run in runs if run["run"].get("nightly")][:NIGHTS]
    if not nights:
        raise SystemExit("The package registry has no result of a nightly pipeline.")
    name = specification["project"]["name"]
    page(output, nights, parts, catalog, f"試験結果 {name}")
    for tag, run in release_runs(runs).items():
        page(output / "releases" / tag, [run], parts, catalog, f"試験結果 {name} {tag}")
