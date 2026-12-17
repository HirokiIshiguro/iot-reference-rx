#!/usr/bin/env python3
"""CI driver for iot-reference-rx.

One tool, four jobs:
  plan   decide which builds and tests to run and write the child pipeline
  build  build one firmware variant on the Windows runner        (added per board)
  test   run one test on a board, from flashing to cleanup       (added per board)
  sweep  delete AWS resources owned by a pipeline                (added with the AWS tests)

The list of tests lives in tools/ci/tests.json. Nothing else decides what runs.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rxci_ota_times  # noqa: E402
import rxci_results  # noqa: E402

PROFILES = ("check", "build", "smoke", "full", "benchmark", "doctor")
TOOL = "tools/ci/rxci.py"
# The shared OIDC setup of the oss group: jobs issue GITLAB_OIDC_TOKEN and assume the
# role named by the protected group variable AWS_ROLE_ARN (see hardware-config, docs/ci-variables.md).
OIDC = {"GITLAB_OIDC_TOKEN": {"aud": "sts.amazonaws.com"}}
REGION = os.environ.get("AWS_DEFAULT_REGION", "ap-northeast-1")
# A test job first waits for its board, which jobs of other projects on the same host also use, and then runs.
# The job timeout is the sum of the two, so that the wait can never use up the time of the test itself.
LOCK_WAIT_SECONDS = 3000
TEST_SECONDS = 2400


# A Windows job that hangs stops itself (rxci_process.py), and a busy PC may take much longer than usual for a build.
# This limit is only for a build that loops for ever.
BUILD_JOB_TIMEOUT = "240 minutes"

# On the Raspberry Pi runners, rfp-cli is a wrapper that lets one rfp-cli run at a time on the host:
# exec flock -w 600 /var/lock/rfp-cli.lock /usr/local/bin/rfp-cli.real "$@". So one rfp-cli call there
# can wait this long for another project's rfp-cli before its own command starts, and the limit of the
# call is this wait plus the time of the command itself. The value comes from WAIT_SECONDS="${WAIT_SECONDS:-600}"
# in scripts/host-setup/install_rfp_cli_lock.sh of oss/experiment/generic/scripts/python/gitlab-runner-handle.
RFP_HOST_LOCK_WAIT_SECONDS = 600
# AWS STS fetches the keys that sign the ID token from GitLab on each call. When GitLab answers late,
# STS gives up with IDPCommunicationError or with InvalidIdentityToken "Couldn't retrieve verification
# key ..."; the token itself is fine. The job then waits and asks again, up to about two minutes in all.
STS_ATTEMPTS = 7
STS_WAIT_SECONDS = 20


# --------------------------------------------------------------------------
# Python environment of the Linux runners
# --------------------------------------------------------------------------

# Tests in tools/ci/tests that the check job runs: they exercise scripts of today's CI and need no submodule.
CHECK_TESTS = (
    # How a test on a board is judged.
    "test_test_ota", "test_test_ota_rejection", "test_tls_version_judgement", "test_monitor_multi_tls", "test_rx671_wifi_uart",
    "test_fleet_junit", "test_fleet_startup_retry", "test_observer_reset_timeouts",
    "test_bg96_ota_monitor_reset_wait", "test_uart_download_errors",
    # Preparation of a board.
    "test_bg96_bootloader_download", "test_bg96_ota_prepare", "test_provision_rx72n_retry",
    "test_provision_rx72n_wait", "test_rfp_cli_locked", "test_idt_targets",
    # Resources on AWS.
    "test_manage_ephemeral_iot_thing", "test_verify_ota_aws_state", "test_ota_aws_evidence_ci_contract",
    # Packaging of the images.
    "test_build_bg96_ota_candidate", "test_build_rx671_fwup_v2_rsu", "test_build_public_signer_provisioner",
    "test_protect_secret_artifact",
)


def enter_venv() -> None:
    """Re-run the calling CLI inside a virtualenv that has tools/ci/requirements.txt.

    The virtualenv is kept per runner user and rebuilt only when the requirements
    change. Windows runners use their own Python and are left alone.
    """
    if os.name == "nt" or os.environ.get("RXCI_VENV") == "1":
        return
    import fcntl

    requirements = HERE / "requirements.txt"
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()[:16]
    root = Path.home() / ".cache" / "rxci"
    root.mkdir(parents=True, exist_ok=True)
    venv = root / f"venv-{digest}"
    python = venv / "bin" / "python"
    with open(root / "venv.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (venv / "ready").exists():
            shutil.rmtree(venv, ignore_errors=True)
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
            subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "-r", str(requirements)], check=True)
            (venv / "ready").write_text(digest)
    os.environ["RXCI_VENV"] = "1"
    os.execv(str(python), [str(python), str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])


# --------------------------------------------------------------------------
# AWS access (OIDC only)
# --------------------------------------------------------------------------

def aws_session():
    """Session of the CI role, obtained from the GitLab ID token of this job."""
    token = os.environ.get("GITLAB_OIDC_TOKEN")
    role = os.environ.get("AWS_ROLE_ARN")
    if not token:
        raise SystemExit("AWS access needs GITLAB_OIDC_TOKEN (id_tokens of the job).")
    if not role:
        raise SystemExit("AWS_ROLE_ARN is not set. It is a protected variable: run on main or full-test (docs/details/ci-pipeline.md).")
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    name = "gitlab-{}-{}-{}".format(os.environ.get("CI_PROJECT_ID", "0"), os.environ.get("CI_PIPELINE_ID", "0"),
                                    os.environ.get("CI_JOB_ID", "0"))
    sts = boto3.client("sts", region_name=REGION, config=Config(signature_version=UNSIGNED))
    credentials = assume_role(sts, RoleArn=role, RoleSessionName=name, WebIdentityToken=token, DurationSeconds=3600)
    return boto3.Session(aws_access_key_id=credentials["AccessKeyId"],
                         aws_secret_access_key=credentials["SecretAccessKey"],
                         aws_session_token=credentials["SessionToken"], region_name=REGION)


def identity_provider_unreachable(error: Exception) -> bool:
    """True when STS failed only because it could not get the keys of the ID token from GitLab."""
    detail = getattr(error, "response", None) or {}
    code = detail.get("Error", {}).get("Code", "")
    message = detail.get("Error", {}).get("Message", "")
    return code == "IDPCommunicationError" or (
        code == "InvalidIdentityToken" and "retrieve verification key" in message)


def assume_role(sts, sleep=None, **request) -> dict:
    """Credentials of AssumeRoleWithWebIdentity, asking again while GitLab cannot be reached by STS."""
    import time
    for attempt in range(1, STS_ATTEMPTS + 1):
        try:
            return sts.assume_role_with_web_identity(**request)["Credentials"]
        except Exception as error:
            if attempt == STS_ATTEMPTS or not identity_provider_unreachable(error):
                raise
            print(f"rxci: AWS STS could not get the keys of the ID token from GitLab "
                  f"(attempt {attempt} of {STS_ATTEMPTS}): {error}; asking again in {STS_WAIT_SECONDS} s",
                  file=sys.stderr, flush=True)
            (sleep or time.sleep)(STS_WAIT_SECONDS)
    raise AssertionError("unreachable")


RX72N_COMPAT_MQTT = "rx72n:compat:tls12:mqtt"
RX72N_RECONNECT = "rx72n:sw:tls12:reconnect"
RX72N_COMPAT_PATTERN = f"^{RX72N_COMPAT_MQTT}$"
RX72N_RECONNECT_PATTERN = f"^{RX72N_RECONNECT}$"
EXACT_EXPERIMENTS = (RX72N_COMPAT_PATTERN, RX72N_RECONNECT_PATTERN)


def load_registry(path: Path | None = None) -> dict:
    registry = json.loads((path or HERE / "tests.json").read_text(encoding="utf-8"))
    axes = registry["axes"]
    ids = registry["ids"]
    tests = []
    for board, backend, tls, feature in itertools.product(
            axes["board"], axes["backend"], axes["tls"], axes["feature"]):
        name = f"{board}:{backend}:{tls}:{feature}"
        number = ids.get(f"{backend}:{tls}:{feature}")
        if number is None and feature in registry["partial_features"]:
            continue        # This feature does not need every combination; ids lists the ones to run.
        if number is None:
            raise SystemExit(f"tests.json has no test number (ids) for {backend}:{tls}:{feature}.")
        tests.append({
            "id": f"{number}@{board.upper()}",
            "name": name,
            "board": board,
            "backend": backend,
            "tls": tls,
            "feature": feature,
            "ready": name in registry["ready"],
            "smoke": name in registry["smoke"],
        })
    registry["tests"] = tests
    registry["experimental_tests"] = [{
        "id": "IREF-EXP-226", "name": RX72N_COMPAT_MQTT, "board": "rx72n",
        "backend": "compat", "tls": "tls12", "feature": "mqtt", "ready": True, "smoke": False,
    }, {
        "id": "IREF-EXP-263", "name": RX72N_RECONNECT, "board": "rx72n",
        "backend": "sw", "tls": "tls12", "feature": "mqtt", "ready": True, "smoke": False,
        "reconnect": True,
    }]
    return registry


def endpoint(registry: dict, tls: str) -> str:
    """AWS IoT endpoint that serves one TLS version: the fixed value of tests.json, or the CI variable it names.

    Every build and every test takes the endpoint from here, so that a test named after a TLS version connects
    to the endpoint of that version and to no other.
    """
    entry = registry["endpoints"][tls]
    value = entry.get("value") or os.environ.get(entry["variable"], "")
    if not value:
        raise SystemExit(f"The AWS IoT endpoint for {tls} is not set ({entry.get('variable')}).")
    return value


def tls_version(tls: str) -> str:
    """Version string that the firmware logs for a test axis value: "tls12" -> "TLSv1.2"."""
    return {"tls12": "TLSv1.2", "tls13": "TLSv1.3"}[tls]


def build_variant(test: dict, registry: dict | None = None) -> str:
    """Application variant a test needs.

    A software build serves both TLS versions unless the board compiles the version in
    (software_build_per_tls in tests.json).
    """
    if test.get("reconnect"):
        return "rx72n/software/reconnect"
    per_tls = bool(registry and registry["boards"][test["board"]].get("software_build_per_tls"))
    if test["backend"] == "sw":
        backend = f"software-{test['tls']}" if per_tls else "software"
    else:
        backend = f"{test['backend']}-{test['tls']}"
    kind = {"mqtt": "app", "ota": "ota", "ota-reject": "ota", "ota-rollback": "ota", "fleet": "fleet"}[test["feature"]]
    if test["feature"] == "mqtt" and mqtt_from_ota_bundle(test, registry):
        kind = "ota"
    return f"{test['board']}/{backend}/{kind}"


def mqtt_from_ota_bundle(test: dict, registry: dict | None) -> bool:
    """A board that keeps its device credentials out of the build starts its MQTT test from the OTA bundle.

    The bundle holds the provisioner, the boot loader and the baseline application, which connects to AWS IoT
    and publishes (tests.json: ota_is_self_contained).
    """
    board = registry["boards"][test["board"]] if registry else {}
    return bool(board.get("ota_is_self_contained"))


def build_variants(test: dict, registry: dict | None = None) -> list[str]:
    """Every build a test needs: the per-commit files of the board and its application.

    An OTA test also needs the normal application: the board starts from it and updates itself
    to the OTA candidate.
    """
    board = registry["boards"][test["board"]] if registry else {}
    ota = test["feature"] in ("ota", "ota-reject", "ota-rollback")
    if (ota and board.get("ota_is_self_contained")) or (
            test["feature"] == "mqtt" and mqtt_from_ota_bundle(test, registry)):
        # One build holds everything of the OTA test: provisioner, boot loader, baseline and candidate.
        return [build_variant(test, registry)]
    variants = [f"{test['board']}/common", build_variant(test, registry)]
    if ota:
        variants.insert(1, build_variant({**test, "feature": "mqtt"}, registry))
    return variants


def select(registry: dict, profile: str, pattern: str) -> tuple[list[dict], list[dict]]:
    """Return (tests to run, tests that matched but are not implemented yet)."""
    tests = registry["tests"]
    if pattern in EXACT_EXPERIMENTS:
        return [t for t in registry["experimental_tests"] if pattern == f"^{t['name']}$"], []
    if pattern:
        regex = re.compile(pattern)
        matched = [test for test in tests if regex.search(test["name"])]
        if not matched:
            raise SystemExit(f"TEST={pattern!r} matches no test. Run '{TOOL} list' to see the names.")
    elif profile == "full":
        matched = list(tests)
    elif profile == "smoke":
        matched = [test for test in tests if test["smoke"]]
    else:
        matched = []
    return ([t for t in matched if t["ready"]],
            [t for t in matched if not t["ready"]])


def benchmark_entries(registry: dict, profile: str) -> list[dict]:
    return [entry for entry in registry.get("benchmarks", [])
            if profile != "full" or not entry.get("comparison_only")]


def benchmark_boards(registry: dict, profile: str, board: str, whole_boards: bool, benchmark: bool) -> list[str]:
    """Boards selected for benchmark measurement.

    PROFILE=benchmark runs only the benchmarks. PROFILE=full includes primary benchmarks unless BENCHMARK=false
    or the selection takes only part of a board (a backend, a TLS version, a feature or TEST): a benchmark
    measures the whole board, and a run that asks for a few tests should not take hours longer.
    """
    if profile not in ("full", "benchmark") or not whole_boards or (profile == "full" and not benchmark):
        return []
    boards = registry["axes"]["board"] if board == "all" else [board]
    eligible = {entry["board"] for entry in benchmark_entries(registry, profile)}
    return [name for name in boards if name in eligible]


RUNNER_TOOL = "tools/ci/rxci_runner.py"
RUNNER_SWEEP = "sweep Windows build directories"
RUNNER_CLEANUP = [f"python {RUNNER_TOOL} cleanup"]
# Keep the runner's original TEMP in after_script. Point compiler children in the
# main script at a short directory owned by this job.
RUNNER_PREPARE = [
    f"$rxTemp = python {RUNNER_TOOL} prepare",
    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
    "$env:TEMP = $rxTemp",
    "$env:TMP = $rxTemp",
    "$env:TMPDIR = $rxTemp",
]
# Submodules of a board test: writing the result, and hiding secrets in the output of tools/provision_rx72n.py.
BOARD_SUBMODULES = "tools/qc-evidence tools/provisioning"
RUNNER_CLEAN_CHECKOUT = {"FF_ENABLE_JOB_CLEANUP": "true", "GIT_STRATEGY": "clone"}


BENCHMARK_TOOL = "tools/ci/rxci_benchmark.py"


def add_benchmark_jobs(jobs: dict, registry: dict, entries: list[dict], lane) -> list[str]:
    """Schedule benchmark builds and measurements in the same groups as the parent jobs."""
    if not entries:
        return []
    source_job = "prepare benchmark sources"
    parent_builds = {name: job["resource_group"] for name, job in jobs.items() if name.startswith("build ")}
    shallow = {"GIT_STRATEGY": "fetch", "GIT_SUBMODULE_STRATEGY": "none", "GIT_DEPTH": "1"}
    windows = {
        "tags": registry["runners"]["build"], "timeout": BUILD_JOB_TIMEOUT,
        "variables": {**shallow, **RUNNER_CLEAN_CHECKOUT,
                      "GIT_CLONE_PATH": "$CI_BUILDS_DIR/rx-$CI_PROJECT_ID/$CI_RUNNER_ID-$CI_CONCURRENT_ID",
                      "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.longpaths", "GIT_CONFIG_VALUE_0": "true",
                      "GIT_CONFIG_KEY_1": "core.autocrlf", "GIT_CONFIG_VALUE_1": "false"},
    }
    jobs[source_job] = {
        **windows, "stage": "build", "resource_group": lane(0),
        "needs": [{"job": "check", "artifacts": False}, {"job": RUNNER_SWEEP, "artifacts": False}],
        "script": [*RUNNER_PREPARE, f"python {BENCHMARK_TOOL} prepare"],
        "after_script": RUNNER_CLEANUP,
    }
    measurements = []
    tsip_tail = {}
    tsip_index = 0
    for index, entry in enumerate(entries):
        name, board = entry["name"], entry["board"]
        build = f"build benchmark {name}"
        measure = f"measure benchmark {name}"
        measurements.append(measure)
        output = f"out/benchmarks/{name.replace(':', '-')}"
        dependencies = [{"job": source_job, "artifacts": False}]
        dependencies.extend({"job": f"build {variant}", "artifacts": True}
                            for variant in benchmark_parent_builds(board))
        build_lane = lane(index)
        if entry["project_id"] == 221:
            build_lane = lane(3 + tsip_index % 2)
            tsip_index += 1
            if previous := tsip_tail.get(build_lane):
                dependencies.append({"job": previous, "artifacts": False})
            else:
                already_needed = {need["job"] for need in dependencies}
                dependencies.extend({"job": job, "artifacts": False} for job, group in parent_builds.items()
                                    if group == build_lane and job not in already_needed)
            tsip_tail[build_lane] = build
        peer_variables = {}
        if entry["project_id"] == 221 and entry["variant"] == "lanbench-tls13":
            # The child does not inherit pipeline variables. Copy this numeric port only.
            key = "RX671_TSIP_LANBENCH_TLS13_PORT"
            value = os.environ.get(key)
            if value is not None:
                if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
                    raise ValueError(f"{key} must be between 1 and 65535")
                peer_variables[key] = str(int(value))
        measure_dependencies = [{"job": build, "artifacts": True}]
        cellular = entry["project_id"] == 146
        cellular_tsip = cellular and entry["backend"] == "tsip"
        if cellular_tsip:
            start_peer, stop_peer = "start TSIP benchmark peer", "stop TSIP benchmark peer"
            if start_peer not in jobs:
                jobs[start_peer] = {
                    "stage": "build", "tags": ["exec-shell", "os-linux", "ef-saffti-001-rpi-linux-004"],
                    # The CA that signs the certificate of the peer is only on this runner.
                    "variables": {**shallow, "LANBENCH_CA_DIR": "/etc/lanbench-ca"}, "id_tokens": OIDC,
                    "needs": [{"job": source_job, "artifacts": False}],
                    "script": [f"python3 {BENCHMARK_TOOL} peer-up {name}"],
                    "artifacts": {"paths": ["out/benchmarks/peer-tsip.json"], "expire_in": "6 hours"},
                }
                jobs[stop_peer] = {
                    "stage": "cleanup", "tags": registry["runners"]["check"], "variables": shallow,
                    "id_tokens": OIDC, "when": "always", "interruptible": False,
                    # A skipped need can release a when:always DAG job early (GitLab #496174).
                    "dependencies": [],
                    "script": [f"python3 {BENCHMARK_TOOL} peer-down {name}"],
                }
            measure_dependencies.append({"job": start_peer, "artifacts": True})
        elif cellular:
            peer_path = "out/benchmarks/peer.json"
            jobs["start benchmark peer"] = {
                "stage": "build", "tags": registry["runners"]["check"], "variables": shallow,
                "id_tokens": OIDC,
                "needs": [{"job": build, "artifacts": True}],
                "script": [f"python3 {BENCHMARK_TOOL} peer-up {name}"],
                "artifacts": {"paths": [peer_path], "expire_in": "6 hours"},
            }
            needs_peer = {"job": "start benchmark peer", "artifacts": True}
            measure_dependencies.append(needs_peer)
            jobs["stop benchmark peer"] = {
                "stage": "cleanup", "tags": registry["runners"]["check"], "variables": shallow,
                "id_tokens": OIDC, "when": "always", "interruptible": False,
                "dependencies": [],
                "script": [f"python3 {BENCHMARK_TOOL} peer-down {name}"],
            }
        build_outputs = [f"{output}/firmware/"]
        if cellular and not cellular_tsip:
            build_outputs.append(f"{output}/tls/")
        jobs[build] = {
            **windows, "stage": "build", "resource_group": build_lane,
            "variables": {**windows["variables"], **peer_variables},
            "needs": dependencies,
            "script": [*RUNNER_PREPARE, f"python {BENCHMARK_TOOL} build {name}"],
            "after_script": RUNNER_CLEANUP,
            "artifacts": {"paths": build_outputs,
                          # Includes credentials of the temporary peer, so keep it only as long as peer.json.
                          "expire_in": "6 hours" if cellular and not cellular_tsip else "3 days"},
        }
        jobs[measure] = {
            "stage": "test", "tags": registry["boards"][board]["runner_tags"],
            "resource_group": registry["boards"][board]["resource_group"],
            "needs": measure_dependencies,
            "variables": {**shallow, **peer_variables, "RUNNER_SCRIPT_TIMEOUT": "185m" if cellular else "135m",
                          "RUNNER_AFTER_SCRIPT_TIMEOUT": "20m"},
            "script": [f"python3 {BENCHMARK_TOOL} measure {name}"],
            "after_script": [f"python3 {BENCHMARK_TOOL} finish {name}"],
            "artifacts": {"when": "always", "paths": [f"{output}/measurement/"], "expire_in": "30 days"},
            "timeout": "210 minutes" if cellular else "155 minutes", "interruptible": False,
        }
        jobs[f"record benchmark {name}"] = {
            "stage": "benchmark", "tags": registry["runners"]["check"], "variables": shallow,
            "needs": [{"job": measure, "artifacts": True}],
            "script": [f"python3 {BENCHMARK_TOOL} record {name}"],
            "artifacts": {"when": "always", "paths": [f"{output}/records.json"], "expire_in": "30 days"},
        }
    jobs["retire benchmark sources"] = {
        **windows, "stage": "cleanup", "resource_group": lane(0), "when": "always",
        # A skipped need can release a when:always DAG job early (GitLab #496174) and delete the
        # sources before the other builds copy them, so follow the stage order instead.
        "dependencies": [],
        "script": [f"python {BENCHMARK_TOOL} retire"],
    }
    return measurements


def benchmark_parent_builds(board: str) -> list[str]:
    builds = [f"{board}/common"]
    if board in ("rx72n", "rx65n"):
        builds.append(f"{board}/software/app")
    return builds


def needs_aws_cleanup(test: dict) -> bool:
    """RX72N and EK-RX671 MQTT use existing credentials and create no AWS resources."""
    return test["feature"] != "mqtt" or test["board"] not in {"rx72n", "rx671"}


def child_pipeline(registry: dict, profile: str, pattern: str, repeat: int,
                   keep: bool = False, rebuild: bool = False, benchmarks: list[str] | None = None,
                   run_info: dict | None = None) -> tuple[dict, dict]:
    """Build the child pipeline (a dict that is dumped as JSON, which GitLab reads as YAML).

    benchmarks: boards selected for benchmark measurements (benchmark_boards).
    run_info: this pipeline, for the page of the results (rxci_results.RUN_VARIABLES).
    """
    run, pending = select(registry, profile, pattern)
    if pattern and pending and not run:
        names = ", ".join(test["name"] for test in pending)
        raise SystemExit(f"Selected tests are not implemented yet: {names}")

    if profile == "build" and pattern in EXACT_EXPERIMENTS:
        variants = [build_variant(test, registry) for test in run]
    elif pattern or profile == "smoke":
        variants = sorted({variant for test in run for variant in build_variants(test, registry)})
    elif profile in ("build", "full"):
        variants = sorted({variant for test in registry["tests"] if test["ready"]
                           for variant in build_variants(test, registry)})
    else:
        variants = []
    if profile == "build":
        # A focused build checks the experiment before any board reservation.
        run = []
        if not pattern:
            variants.extend(build_variant(test, registry) for test in registry.get("experimental_tests", [])
                            if not test.get("reconnect"))

    bench_entries = [entry for entry in benchmark_entries(registry, profile) if entry["board"] in (benchmarks or [])]
    shared_builds = {variant for entry in bench_entries for variant in benchmark_parent_builds(entry["board"])}
    variants = sorted(set(variants) | shared_builds)

    jobs: dict = {
        # The cleanup stops the EC2 peers, so it does not wait until the results are stored.
        "stages": ["check", "build", "test", "benchmark", "cleanup", "report"],
        # GitLab cancels older pipelines of a branch when a newer pipeline is created, child pipelines
        # included. A run that a person or a schedule started (keep) must survive that.
        "workflow": {"auto_cancel": {"on_new_commit": "none" if keep else "interruptible"}},
        "default": {"interruptible": not keep},
        "check": {
            "stage": "check",
            "tags": registry["runners"]["check"],
            "variables": rxci_results.CHECKOUT,
            "script": ["python3 -B -m unittest discover -s tools/ci -p 'test_rxci*.py' -v", f"python3 -B {TOOL} check",
                       f"python3 -B {TOOL} coverage", rxci_results.write_command("CHECK")],
            "artifacts": {"paths": [f"{rxci_results.FOLDER}/"], "expire_in": "14 days"},
        },
    }
    lanes = int(registry.get("build_lanes", 1))

    def lane(index):
        return f"{registry['build_resource_group']}-{index % lanes + 1}"

    if variants or bench_entries:
        jobs[RUNNER_SWEEP] = {
            "stage": "build", "tags": registry["runners"]["build"], "resource_group": lane(0),
            "needs": [], "timeout": BUILD_JOB_TIMEOUT,
            "variables": {**RUNNER_CLEAN_CHECKOUT, "GIT_SUBMODULE_STRATEGY": "none", "GIT_DEPTH": "1"},
            "script": [f"python {RUNNER_TOOL} sweep"],
        }

    for index, variant in enumerate(variants):
        jobs[f"build {variant}"] = {
            "stage": "build",
            "tags": registry["runners"]["build"],
            # The build machine takes a few builds at a time. A lane is a resource group, so the
            # limit also holds across pipelines.
            "resource_group": lane(index),
            "needs": [{"job": RUNNER_SWEEP, "artifacts": False}],
            # A fresh clone keeps the line endings as committed (CC-RX needs them). The job checks out
            # only this repository: the build clones the dependencies itself, and only when it cannot
            # reuse an earlier build with the same inputs (rxci_build.py).
            "variables": {**RUNNER_CLEAN_CHECKOUT, "GIT_SUBMODULE_STRATEGY": "none",
                          "RXCI_REBUILD": "1" if rebuild or variant in shared_builds else "0",
                          "GIT_CONFIG_COUNT": "3",
                          "GIT_CONFIG_KEY_0": "core.longpaths", "GIT_CONFIG_VALUE_0": "true",
                          "GIT_CONFIG_KEY_1": "core.autocrlf", "GIT_CONFIG_VALUE_1": "false",
                          "GIT_CONFIG_KEY_2": "core.eol", "GIT_CONFIG_VALUE_2": "lf"},
            "script": [*RUNNER_PREPARE, f"python {TOOL} build {variant} --out out/{variant}"],
            "after_script": RUNNER_CLEANUP,
            "artifacts": {"when": "always", "paths": [f"out/{variant}/"], "expire_in": "3 days"},
            "timeout": BUILD_JOB_TIMEOUT,
        }
        if variant == "rx72n/compat-tls12/app":
            # Keep the TSIP header paths short for CC-RX and isolate concurrent checkouts.
            jobs[f"build {variant}"]["variables"]["GIT_CLONE_PATH"] = (
                "$CI_BUILDS_DIR/rx-$CI_PROJECT_ID/$CI_RUNNER_ID-$CI_CONCURRENT_ID"
            )
    for test in run:
        board = registry["boards"][test["board"]]
        for index in range(1, repeat + 1):
            suffix = f" #{index}" if repeat > 1 else ""
            jobs[f"{test['name']}{suffix}"] = {
                "stage": "test",
                "tags": board["runner_tags"],
                "resource_group": board["resource_group"],
                "needs": [{"job": f"build {variant}", "artifacts": True} for variant in build_variants(test, registry)],
                "variables": {"GIT_STRATEGY": "fetch", **rxci_results.CHECKOUT,
                              "GIT_SUBMODULE_PATHS": BOARD_SUBMODULES},
                "script": [f"python3 {TOOL} test {test['name']} --out out --log-dir out/logs"],
                # Runs also after a cancelled or timed-out script: parks the board and deletes AWS resources.
                "after_script": [f"python3 {TOOL} finish {test['name']} --log-dir out/logs",
                                 rxci_results.write_command(test["id"], "out/logs/junit.xml",
                                                            f"out/logs/{rxci_ota_times.FILE}" if test["feature"] == "ota" else "")],
                "artifacts": {"when": "always", "paths": ["out/logs/", f"{rxci_results.FOLDER}/"],
                              "reports": {"junit": "out/logs/junit.xml"}, "expire_in": "14 days"},
                "timeout": f"{(LOCK_WAIT_SECONDS + TEST_SECONDS) // 60} minutes",
                "interruptible": False,     # never stop a job that is writing to a board
            }
            if needs_aws_cleanup(test):
                jobs[f"{test['name']}{suffix}"]["id_tokens"] = OIDC
            if test["board"] == "rx671":
                jobs[f"{test['name']}{suffix}"]["before_script"] = [
                    ': "${SAFFTI_001_WIFI_SSID:?SAFFTI_001_WIFI_SSID is required}"',
                    ': "${SAFFTI_001_WIFI_PASSPHRASE:?SAFFTI_001_WIFI_PASSPHRASE is required}"',
                ]
    if any(needs_aws_cleanup(test) for test in run):
        # Removes the AWS resources of this pipeline even when a test job was cancelled, and
        # whatever older pipelines left behind.
        jobs["sweep"] = {
            "stage": "cleanup",
            "tags": registry["runners"]["check"],
            "when": "always",
            # It uses no artifact. Without this, one expired artifact of any earlier job stops the cleanup.
            "dependencies": [],
            "id_tokens": OIDC,
            "variables": {"GIT_STRATEGY": "fetch", "GIT_SUBMODULE_STRATEGY": "none", "GIT_DEPTH": "1"},
            "script": [f"python3 {TOOL} sweep --pipeline $CI_PIPELINE_ID --stale-hours 6"],
            "interruptible": False,
        }

    bench = add_benchmark_jobs(jobs, registry, bench_entries, lane)

    # The page shows only complete runs: a selection would look like tests that did not run.
    if profile == "full" and not pattern and repeat == 1:
        jobs["collect results"] = {
            "stage": "report", "tags": registry["runners"]["check"], "when": "always", "interruptible": False,
            "variables": {**rxci_results.CHECKOUT, "RXCI_RUN": json.dumps(run_info or {})},
            # Without "needs": it must also run after a failure, and "needs" allows only 50 jobs.
            "dependencies": ["check", *(test["name"] for test in run), *(name.replace("measure ", "record ", 1) for name in bench)],
            "script": [f"python3 {TOOL} collect"],
            "artifacts": {"when": "always", "paths": [rxci_results.FILE], "expire_in": "30 days"},
        }

    if profile == "doctor":
        runners = {"check runner": registry["runners"]["check"], "build runner": registry["runners"]["build"]}
        for name, board in registry["boards"].items():
            runners.setdefault("runner of " + "+".join(
                other for other, config in registry["boards"].items()
                if config["runner_tags"] == board["runner_tags"]), board["runner_tags"])
        for name, tags in runners.items():
            python = "python" if "os-windows" in tags else "python3"
            role = "build" if "os-windows" in tags else ("board" if "hw-raspi" in tags else "check")
            jobs[f"doctor: {name}"] = {
                "stage": "check",
                "tags": tags,
                "needs": [],
                "id_tokens": OIDC,
                "variables": {"GIT_STRATEGY": "fetch", "GIT_SUBMODULE_STRATEGY": "none", "GIT_DEPTH": "1",
                              **(RUNNER_CLEAN_CHECKOUT if role == "build" else {})},
                "script": [f"{python} {TOOL} doctor --role {role}"],
            }

    # A job without rules is created only for a branch or a tag. The child of a merge request pipeline
    # runs on the merge request ref, so without rules it would have no job and GitLab could not create it.
    for name, job in jobs.items():
        if name not in ("stages", "workflow", "default"):
            job["rules"] = [{"when": job.pop("when", "on_success")}]

    summary = {
        "profile": profile,
        "test": pattern,
        "repeat": repeat,
        "builds": variants,
        "tests": [test["name"] for test in run],
        "benchmarks": bench,
        "benchmarks_pending": [],
        "not_implemented": [test["name"] for test in pending],
    }
    return jobs, summary


def selection_pattern(registry: dict, board: str, backend: str, tls: str, feature: str, test: str) -> str:
    """Regular expression of the tests that the run variables select; "" when they select nothing.

    BOARD, BACKEND, TLS and FEATURE are the lists of the "New pipeline" page (all = no restriction).
    TEST is free text for what the lists cannot express. Using both at once would be ambiguous.
    """
    chosen = {"BOARD": board, "BACKEND": backend, "TLS": tls, "FEATURE": feature}
    for (name, value), axis in zip(chosen.items(), ("board", "backend", "tls", "feature")):
        allowed = ["all", *registry["axes"][axis]]
        if value not in allowed:
            raise SystemExit(f"{name} must be one of {', '.join(allowed)} (got {value!r})")
    if all(value == "all" for value in chosen.values()):
        return test
    if test:
        raise SystemExit("TEST and BOARD/BACKEND/TLS/FEATURE both select tests. "
                         "Leave the four lists at all, or leave TEST empty.")
    return "^" + ":".join("[^:]+" if value == "all" else re.escape(value) for value in chosen.values()) + "$"


# Run variables of the CI that this one replaced. Nothing here reads them, so a pipeline started with
# one of them would quietly run something else (by default the unit tests only) and look green.
RETIRED_VARIABLE = re.compile(
    r"^(PIPELINE_PROFILE|RUN_[A-Z0-9_]+|IDT_[A-Z0-9_]+|NIGHTLY_[A-Z0-9_]+"
    r"|[A-Z0-9_]+_(TEST_SCOPE|IDT_SCOPE|SKIP_HW_TESTS|SKIP_OTA_TESTS|REQUIRE_TLS_VERSION|TLS_BACKEND|TLS13_0RTT_ENABLE))$")


def retired_variables(environment) -> list[str]:
    """Names of set variables that belonged to the old CI and select nothing in this one."""
    return sorted(name for name, value in environment.items() if value and RETIRED_VARIABLE.match(name))


def command_plan(args: argparse.Namespace) -> int:
    retired = retired_variables(os.environ)
    if retired:
        raise SystemExit(f"{', '.join(retired)}: the CI no longer reads {'this variable' if len(retired) == 1 else 'these variables'}. "
                         f"Choose what runs with PROFILE, BOARD, BACKEND, TLS and FEATURE (docs/details/ci-pipeline.md).")
    if args.profile not in PROFILES:
        raise SystemExit(f"PROFILE must be one of {', '.join(PROFILES)} (got {args.profile!r})")
    if args.repeat < 1 or args.repeat > 50:
        raise SystemExit("REPEAT must be between 1 and 50")
    # Several people share the branch full-test: it can move between the push and the start of the pipeline.
    if args.commit and args.commit != os.environ.get("CI_COMMIT_SHA"):
        raise SystemExit(f"TEST_COMMIT is {args.commit}, but this pipeline has {os.environ.get('CI_COMMIT_SHA')}. "
                         f"Push the commit to the branch again and start a new pipeline.")
    registry = load_registry()
    pattern = selection_pattern(registry, args.board, args.backend, args.tls, args.feature, args.test)
    # A pipeline that looks green but ran nothing of what was asked for is worse than one that stops here.
    whole_boards = not args.test and all(value == "all" for value in (args.backend, args.tls, args.feature))
    if args.profile == "benchmark":
        if not whole_boards:
            raise SystemExit("PROFILE=benchmark runs the benchmarks of whole boards: choose them with BOARD, "
                             "and leave BACKEND, TLS and FEATURE at all and TEST empty.")
        pattern = ""
    elif pattern and args.profile != "full" and not (args.profile == "build" and pattern in EXACT_EXPERIMENTS):
        raise SystemExit(f"BOARD/BACKEND/TLS/FEATURE or TEST select tests, and only PROFILE=full runs a "
                         f"selection (got PROFILE={args.profile}). Set PROFILE=full, or clear the selection.")
    if args.benchmark not in ("true", "false"):
        raise SystemExit(f"BENCHMARK must be true or false (got {args.benchmark!r})")
    if args.repeat > 1 and args.profile not in ("full", "smoke"):
        raise SystemExit(f"REPEAT repeats tests, and PROFILE={args.profile} runs none. "
                         f"Set PROFILE=full, or leave REPEAT at 1.")
    boards = benchmark_boards(registry, args.profile, args.board, whole_boards, args.benchmark == "true")
    if args.profile == "benchmark" and not boards:
        with_benchmarks = [name for name in registry["axes"]["board"]
                           if any(entry["board"] == name for entry in registry.get("benchmarks", []))]
        raise SystemExit(f"PROFILE=benchmark: BOARD={args.board} has no benchmark project in tools/ci/tests.json. "
                         f"Choose one of {', '.join(with_benchmarks) or '(none)'}, or all.")
    jobs, summary = child_pipeline(registry, args.profile, pattern, args.repeat, keep=args.keep == "true",
                                   rebuild=args.rebuild == "true", benchmarks=boards,
                                   run_info={name: os.environ.get(name, "") for name in rxci_results.RUN_VARIABLES})
    Path(args.output).write_text(json.dumps(jobs, indent=2) + "\n", encoding="utf-8")
    Path(args.summary).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"profile={summary['profile']} test={summary['test'] or '(all in profile)'} repeat={summary['repeat']}")
    print(f"builds: {len(summary['builds'])}  tests: {len(summary['tests'])} x {args.repeat}  "
          f"benchmarks: {len(summary['benchmarks'])}")
    for name in summary["tests"]:
        print(f"  run   {name}")
    for name in summary["benchmarks"]:
        print(f"  start {name}")
    for name in summary["benchmarks_pending"]:
        print(f"  todo  benchmark {name}")
    for name in summary["not_implemented"]:
        print(f"  todo  {name}")
    return 0


def command_doctor(args: argparse.Namespace) -> int:
    """Print what this runner has. Touches no board and changes nothing in AWS."""
    enter_venv()
    failures = 0

    def report(ok: bool, label: str, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"{'ok     ' if ok else 'MISSING'}  {label}  {detail}".rstrip())

    print(f"host: {platform.system()} {platform.machine()}  python {platform.python_version()}")
    for module in ("serial", "cryptography", "boto3"):
        try:
            __import__(module)
            report(True, f"python module {module}")
        except ImportError:
            report(False, f"python module {module}")
    registry = load_registry()
    if args.role == "build":
        cli = os.environ.get("E2STUDIO_CLI") or registry["e2studio_cli"]
        report(Path(cli).exists(), "e2 studio command line", cli)
        # Build jobs create the workspace root below the runner's builds_dir (rxci_runner.py).
        workspace_root = Path(registry["workspace_root"])
        report(workspace_root.is_dir() or workspace_root.parent.is_dir(), "workspace root", registry["workspace_root"])
        report(shutil.which("pwsh") is not None, "pwsh")
    if args.role == "board":
        report(shutil.which("rfp-cli") is not None, "rfp-cli on PATH")
        serial_dir = Path("/dev/serial/by-id")
        count = len(list(serial_dir.iterdir())) if serial_dir.is_dir() else 0
        print(f"info     USB serial devices: {count}")
    try:
        session = aws_session()
        identity = session.client("sts").get_caller_identity()
        report(True, "AWS role assumed through OIDC", identity["Arn"].split(":")[-1].split("/")[1])
        session.client("iot").describe_endpoint(endpointType="iot:Data-ATS")
        report(True, "iot:DescribeEndpoint")
    except SystemExit as error:
        report(False, "AWS access", str(error))
    except Exception as error:  # botocore errors carry the reason in their text
        report(False, "AWS access", f"{type(error).__name__}: {str(error)[:160]}")
    return 1 if failures else 0


def command_build(args: argparse.Namespace) -> int:
    import rxci_build

    rxci_build.build(load_registry(), args.variant, Path(args.out).resolve())
    return 0


def command_test(args: argparse.Namespace) -> int:
    enter_venv()
    import rxci_board

    registry = load_registry()
    matches = [test for test in [*registry["tests"], *registry["experimental_tests"]]
               if test["name"] == args.name]
    if not matches:
        raise SystemExit(f"Unknown test: {args.name}")
    test = matches[0]
    out = Path(args.out).resolve()
    builds = [out / variant for variant in build_variants(test, registry)]
    return rxci_board.run_test(registry, test, builds, Path(args.log_dir).resolve())


def command_finish(args: argparse.Namespace) -> int:
    enter_venv()
    import rxci_board

    registry = load_registry()
    test = next(test for test in [*registry["tests"], *registry["experimental_tests"]]
                if test["name"] == args.name)
    return rxci_board.finish_test(registry, test, Path(args.log_dir).resolve(), aws_session)


def command_collect(args: argparse.Namespace) -> int:
    return rxci_results.store(test_catalog(load_registry()), measurement_id)


def command_page(args: argparse.Namespace) -> int:
    return rxci_results.coverage("publish", test_catalog(load_registry()), "--release-tags", rxci_results.RELEASE_TAGS,
                                 "--out", args.out)


def command_sweep(args: argparse.Namespace) -> int:
    enter_venv()
    import rxci_aws

    prefix = f"{rxci_aws.PREFIX}{args.pipeline}-" if args.pipeline else ""
    deleted = rxci_aws.sweep(aws_session(), prefix=prefix, stale_hours=args.stale_hours)
    print(f"sweep: deleted {len(deleted)} thing(s)")
    return 0


def command_check(args: argparse.Namespace) -> int:
    enter_venv()        # some of the scripts import pyserial
    return subprocess.run([sys.executable, "-B", "-m", "unittest", "-v",
                           *(f"tools.ci.tests.{name}" for name in CHECK_TESTS)], cwd=HERE.parents[1]).returncode


FEATURES = {"mqtt": "MQTT で AWS IoT Core に接続し、送受信する", "ota": "OTA で新しい版に更新する",
            "fleet": "Fleet Provisioning で証明書を受け取り、接続し直す",
            "ota-reject": "OTA で受信した、署名の不正な更新と、同じ版・古い版の更新を拒否する",
            "ota-rollback": "OTA で受信した、正しく動かない新しい版から、元の版に戻る"}


MEASUREMENTS = tuple(itertools.product(("TCP", "TLS 1.2", "TLS 1.3"), ("送信", "受信"), ("1", "2")))


def measurement_id(condition: str) -> str:
    """The benchmark projects count BENCH-01 to 36 over the three boards: BENCH-13 -> BENCH-01@RX65N."""
    board, number = divmod(int(condition.removeprefix("BENCH-")) - 1, len(MEASUREMENTS))
    return f"BENCH-{number + 1:02d}@{('RX72N', 'RX65N', 'RX671')[board]}"


def previous_ids() -> dict[str, str]:
    """Number in the results stored until 2026-12 -> number of today. Each board had numbers of its own."""
    boards = ("RX72N", "RX65N", "RX671")
    found = {f"IREF-{key}-{board * 4 + number:03d}": f"IREF-{key}-{number:03d}@{name}"
             for key in ("MQTT", "OTA", "FLEET") for board, name in enumerate(boards) for number in range(1, 5)}
    return {**found, **{f"BENCH-{number:02d}": measurement_id(f"BENCH-{number:02d}") for number in range(1, 37)}}


def test_catalog(registry: dict) -> dict:
    """Every test and measurement, in the form that qc_evidence reads (docs/test-coverage.json maps the requirements)."""
    tests = [{"id": test["id"], "name": test["name"], "title": FEATURES[test["feature"]], "column": test["board"],
              "configuration": f"{test['backend']}:{test['tls']}"} for test in registry["tests"]]
    tests.append({"id": "CHECK", "name": "check", "title": "CI のスクリプトの単体試験"})
    items = []
    for board in registry["axes"]["board"]:
        items += [{"id": f"BENCH-{number:02d}@{board.upper()}", "column": board, "values": list(values)}
                  for number, values in enumerate(MEASUREMENTS, 1)]
    return {"tests": sorted(tests, key=lambda test: (list(FEATURES.values()) + [test["title"]]).index(test["title"])),
            "measurements": [{"title": "通信速度", "labels": ["通信", "向き", "接続数"], "items": items,
                              "series": [{"id": "sw", "title": "software"}, {"id": "tsip", "title": "TSIP"}]},
                             rxci_ota_times.table(registry["axes"]["board"])],
            "previous_ids": previous_ids()}


def command_coverage(args: argparse.Namespace) -> int:
    """Check that every requirement has a test, an issue or a reason, and that the documents show the same."""
    documents = HERE.parents[1] / "docs"
    return rxci_results.coverage("markdown" if args.write else "check", test_catalog(load_registry()),
                                 "--document", documents / "architecture.md",
                                 "--document", documents / "test-specification.md")


def command_list(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(test_catalog(load_registry()), ensure_ascii=False, indent=1))
        return 0
    for test in load_registry()["tests"]:
        state = "ready" if test["ready"] else "todo "
        smoke = " smoke" if test["smoke"] else ""
        print(f"{test['id']}  {state}  {test['name']}{smoke}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    plan = commands.add_parser("plan", help="write the child pipeline")
    plan.add_argument("--profile", default="check")
    plan.add_argument("--board", default="all", help="all, or the board of the tests to run")
    plan.add_argument("--backend", default="all", help="all, sw or tsip")
    plan.add_argument("--tls", default="all", help="all, tls12 or tls13")
    plan.add_argument("--feature", default="all", help="all, mqtt, ota, fleet, ota-reject or ota-rollback")
    plan.add_argument("--test", default="", help="regular expression of test names, instead of the four lists")
    plan.add_argument("--repeat", type=int, default=1)
    plan.add_argument("--keep", default="false", choices=("true", "false"),
                      help="true: newer commits do not cancel this pipeline")
    plan.add_argument("--rebuild", default="false", choices=("true", "false"),
                      help="true: build every firmware again instead of reusing a build with the same inputs")
    plan.add_argument("--benchmark", default="true",
                      help="true: PROFILE=full also starts the benchmark projects of the boards it tests")
    plan.add_argument("--commit", default="",
                      help="the commit that has to be tested; the plan stops when CI_COMMIT_SHA is another one")
    plan.add_argument("--output", default="child-pipeline.yml")
    plan.add_argument("--summary", default="plan.json")
    plan.set_defaults(run=command_plan)

    listing = commands.add_parser("list", help="print every test name")
    listing.add_argument("--json", action="store_true", help="tests and measurements as JSON, for the test result page")
    listing.set_defaults(run=command_list)

    commands.add_parser("collect", help="last job: store the results of the pipeline").set_defaults(run=command_collect)
    page = commands.add_parser("page", help="build the public page from the stored results")
    page.add_argument("--out", default="public")
    page.set_defaults(run=command_page)

    coverage = commands.add_parser("coverage", help="check the requirements and their tests (docs/test-coverage.json)")
    coverage.add_argument("--write", action="store_true", help="rewrite the tables of the documents")
    coverage.set_defaults(run=command_coverage)

    check = commands.add_parser("check", help="run the unit tests of the scripts that the CI calls")
    check.set_defaults(run=command_check)

    doctor = commands.add_parser("doctor", help="print what this runner has (tools, modules, AWS access)")
    doctor.add_argument("--role", choices=("check", "build", "board"), default="check")
    doctor.set_defaults(run=command_doctor)

    build = commands.add_parser("build", help="build one firmware variant (Windows runner)")
    build.add_argument("variant")
    build.add_argument("--out", required=True)
    build.set_defaults(run=command_build)

    finish = commands.add_parser("finish", help="after a test job: park the board and delete its AWS resources")
    finish.add_argument("name")
    finish.add_argument("--log-dir", default="out/logs")
    finish.set_defaults(run=command_finish)

    sweep = commands.add_parser("sweep", help="delete AWS resources that tests of a pipeline created")
    sweep.add_argument("--pipeline", default="", help="pipeline whose resources are deleted")
    sweep.add_argument("--stale-hours", type=float, default=0, help="also delete resources older than this")
    sweep.set_defaults(run=command_sweep)

    test = commands.add_parser("test", help="run one test on its board, from flashing to parking")
    test.add_argument("name")
    test.add_argument("--out", default="out", help="directory that holds the build outputs")
    test.add_argument("--log-dir", default="out/logs")
    test.set_defaults(run=command_test)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
