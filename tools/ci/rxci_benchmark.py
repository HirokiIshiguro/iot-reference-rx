"""Run a pinned communications benchmark inside the parent's child pipeline."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

import rxci_build
from rxci import enter_venv, load_registry
from rxci_benchmark_diagnostics import publish_diagnostics
from rxci_benchmark_profiles import (
    build_firmware, invoke, measure_firmware, peer_action, read_json,
    rx72n_observation_seconds, set_rx72n_observation_timeout,
)
from rxci_process import run_tree


ROOT = Path(__file__).resolve().parents[2]
RX671_TSIP_DUAL_PROFILE = "lanbench-tls12-dual"
RX671_TSIP_COMBINED_PROFILE = "lanbench-tls12"
RX671_TSIP_TLS13_PROFILE = "lanbench-tls13"
SINGLE_STREAM_PHASES = ("TCP_SINK", "TCP_SOURCE", "TLS_SINK", "TLS_SOURCE")


def git(repo, *args, capture=False):
    command = ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-C", str(repo), *args]
    if capture:
        return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE).stdout.strip("\r\n")
    # A fetch can stand still. run_tree() stops it then.
    run_tree(command, check=True)


def source_path(registry):
    pipeline = os.environ["CI_PIPELINE_ID"]
    if not re.fullmatch(r"[0-9]+", pipeline):
        raise ValueError("Expected a numeric child pipeline ID")
    return Path(registry["workspace_root"]) / f"rxci-bench-src-{pipeline}"



# This retry is limited to benchmark caches whose retire job attempted removal.
# General Runner cleanup also handles caches that never reached that job.
RETIRED_SOURCE_AGE = 60 * 60


def remove_source(destination):
    def remove_readonly(operation, path, failure):
        error = failure[1]
        if os.name != "nt" or not isinstance(error, PermissionError):
            raise error
        info = os.lstat(path)
        if (info.st_mode & stat.S_IWRITE or
                info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise error
        os.chmod(path, stat.S_IWRITE)
        operation(path)

    if destination.is_symlink():
        raise ValueError(f"Refusing to remove a linked benchmark source: {destination.name}")
    if destination.exists():
        shutil.rmtree(destination, onerror=remove_readonly)


def retire_source(destination):
    marker = destination.with_suffix(".retired")
    if destination.exists() or destination.is_symlink():
        marker.touch()
        remove_source(destination)
    marker.unlink(missing_ok=True)


def retry_retired_sources(destination):
    cutoff = time.time() - RETIRED_SOURCE_AGE
    for marker in destination.parent.glob("rxci-bench-src-*.retired"):
        candidate = marker.with_suffix("")
        if (candidate == destination or not re.fullmatch(r"rxci-bench-src-[0-9]+", candidate.name)
                or marker.is_symlink()):
            continue
        try:
            if not marker.is_file() or marker.stat().st_mtime > cutoff:
                continue
            remove_source(candidate)
            marker.unlink(missing_ok=True)
        except (OSError, ValueError) as error:
            print(f"Could not remove retired benchmark source {candidate.name}: {error}", file=sys.stderr)

def server_url(project):
    # Sources are public. Do not put a job token in a fetch URL or a copied Git config.
    return f'{os.environ["CI_SERVER_URL"].rstrip("/")}/{project}.git'


def fetch_source(destination, commit, source):
    destination.mkdir(parents=True, exist_ok=True)
    git(destination, "init", "-q")
    git(destination, "remote", "add", "origin", source)
    git(destination, "fetch", "--no-tags", "--depth=1", "origin", commit)
    git(destination, "checkout", "--quiet", "--detach", "FETCH_HEAD")
    if git(destination, "rev-parse", "HEAD", capture=True) != commit:
        raise ValueError("Source checkout differs from the selected commit")


def check_parent(repo):
    commit = os.environ["CI_COMMIT_SHA"]
    if git(repo, "rev-parse", "HEAD", capture=True) != commit:
        raise ValueError("Parent checkout differs from the pipeline commit")
    return commit


def update_submodules(repo, *paths, recursive=False):
    include = rxci_build.dependency_include()
    config = ["-c", f"include.path={include}"] if include else []
    git(repo, *config, "submodule", "update", "--init", "--depth=1", "--jobs=8",
        *(["--recursive"] if recursive else []), "--", *paths)


def prepare(registry):
    destination = source_path(registry)
    retry_retired_sources(destination)
    ready = destination / ".git" / "rxci-benchmark-source.ready"
    retired = destination.with_suffix(".retired")
    commit = check_parent(ROOT)
    if ready.is_file() and ready.read_text(encoding="ascii") == commit:
        check_parent(destination)
        retired.unlink(missing_ok=True)
        return
    remove_source(destination)
    retired.unlink(missing_ok=True)
    fetch_source(destination, commit, str(ROOT))
    git(destination, "remote", "set-url", "origin", server_url(os.environ["CI_PROJECT_PATH"]))
    rxci_build.fetch_source_dependencies(destination, depth=1)
    rxci_build.init_nested_dependencies(destination, verify=True)
    ready.write_text(commit, encoding="ascii")


def paths(entry):
    name = entry["name"].replace(":", "-")
    output = ROOT / "out" / "benchmarks" / name
    return ROOT / f"bench-{os.environ['CI_JOB_ID']}", output


def benchmark_checkout(repo, entry, *, building=False):
    fetch_source(repo, entry["commit"], server_url(entry["project"]))
    if entry["project_id"] == 142:
        update_submodules(repo, "external/mbedtls-benchmark")
    if building and entry["project_id"] in (190, 221):
        update_submodules(repo, "external/mbedtls_with_TSIP", "external/mbedtls_tsip_tls13", recursive=True)
    return repo / "external" / "iot-reference-rx"


def artifact_commit(directory, expected):
    if json.loads((directory / "build.json").read_text(encoding="utf-8"))["commit"] != expected:
        raise ValueError(f"{directory.name} artifact was built from a different parent commit")


def build(registry, entry):
    repo, output = paths(entry)
    parent = benchmark_checkout(repo, entry, building=True)
    seed = source_path(registry)
    commit = check_parent(seed)
    if (seed / ".git" / "rxci-benchmark-source.ready").read_text(encoding="ascii") != commit:
        raise ValueError("Parent source cache was not fully initialized")
    shutil.copytree(seed, parent, dirs_exist_ok=True)
    check_parent(parent)
    board = ROOT / "out" / entry["board"]
    common, boot = board / "common", board / "software" / "app"
    artifact_commit(common, commit)
    if entry["board"] != "rx671":
        artifact_commit(boot, commit)
    if entry["project_id"] not in (178, 142):
        firmware = output / "firmware"
        firmware.mkdir(parents=True, exist_ok=True)
        if entry["project_id"] == 221:
            overlays = repo / "overlays/iot-reference-rx"
            if not overlays.is_dir():
                raise ValueError("Pinned benchmark overlay is missing")
            shutil.copytree(overlays, parent, dirs_exist_ok=True)
        if entry["project_id"] == 146 and entry["backend"] == "tsip":
            # The shared checkout normally has the runtime TSIP fork. Ensure it is
            # materialized in this isolated build checkout if prepare left it empty.
            if not (parent / "Middleware/3rdparty/mbedtls_with_TSIP/include/mbedtls/ssl.h").is_file():
                update_submodules(parent, "Middleware/3rdparty/mbedtls_with_TSIP")
        build_firmware(repo, parent, firmware, entry, registry)
        check_parent(parent)        # build scripts of the benchmark project may move the submodule
        keep = ("build.json", "public_signer_provisioner.mot", "signer.crt.pem", "signer.pub.pem")
        (firmware / "common").mkdir()
        for name in keep:
            shutil.copyfile(common / name, firmware / "common" / name)
        boot_dir = firmware / "common" if entry["board"] == "rx671" else firmware
        shutil.copyfile((common if entry["board"] == "rx671" else boot) / "bootloader.mot",
                        boot_dir / "bootloader.mot")
        if entry["board"] != "rx671":
            shutil.copyfile(boot / "bootloader_bank1.mot", firmware / "bootloader_bank1.mot")
        if entry["project_id"] == 190:
            shutil.copyfile(boot / "app.rsu", firmware / "restore.rsu")
        write_json(firmware / "source.json", {
            "parent_sha": commit, "benchmark_sha": entry["commit"], "variant": entry["variant"],
            "files": {p.relative_to(firmware).as_posix(): digest(p)
                      for p in sorted(firmware.rglob("*")) if p.is_file()},
        })
        return
    env = {**os.environ, "RXCI_BENCHMARK_COMMON": str(common), "RXCI_BENCHMARK_BOOT": str(boot),
           "CI_COMMIT_BRANCH": ""}
    run_tree([sys.executable, "-B", "tools/build.py"], cwd=repo, env=env, check=True)
    check_parent(parent)
    # Publish only the files that the hardware job consumes. The legacy build
    # directory also contains build logs and other files unrelated to installation.
    for name in ("common", "app"):
        target = output / "firmware" / name
        target.mkdir(parents=True, exist_ok=True)
        files = (
            ("build.json", "public_signer_provisioner.mot", "signer.crt.pem", "signer.pub.pem")
            if name == "common" else ("app.rsu", "bootloader.mot", "bootloader_bank1.mot")
        )
        for filename in files:
            shutil.copyfile(repo / "out" / name / filename, target / filename)
    shutil.copyfile(repo / "out" / "benchmark_build_manifest.json", output / "firmware" / "benchmark_build_manifest.json")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


PEER = ROOT / "out/benchmarks/peer.json"


def peer_path(entry):
    return PEER.with_name("peer-tsip.json") if entry["backend"] == "tsip" else PEER


def benchmark_peer(entry):
    return read_json(peer_path(entry)) if entry["project_id"] == 146 else None


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def newer_measure(registry, entry, finish):
    repo, output = paths(entry)
    firmware = output / "firmware"
    parent = repo / "external/iot-reference-rx"
    if not finish:
        parent = benchmark_checkout(repo, entry)
        commit = check_parent(ROOT)
        fetch_source(parent, commit, str(ROOT))
        git(parent, "remote", "set-url", "origin", server_url(os.environ["CI_PROJECT_PATH"]))
        update_submodules(parent, "tools/provisioning")
        evidence = read_json(firmware / "source.json")
        if (evidence["parent_sha"], evidence["benchmark_sha"], evidence["variant"]) != (
                commit, entry["commit"], entry["variant"]):
            raise ValueError("Firmware does not match the selected source and benchmark profile")
        for name, expected in evidence["files"].items():
            if digest(firmware / name) != expected:
                raise ValueError("Firmware file differs from the build manifest")
        artifact_commit(firmware / "common", commit)
    logs = repo / "results"
    logs.mkdir(parents=True, exist_ok=True)
    measure_firmware(repo, parent, firmware, logs, entry, registry, benchmark_peer(entry), finish=finish)
    if not finish:
        summary = read_json(logs / "summary.json")
        speeds, floor_failures = measured_speeds(registry, entry, summary)
        write_json(output / "measurement/results.json", {
            "parent_sha": check_parent(ROOT), "benchmark_sha": entry["commit"], "speeds": speeds,
            "floor_failures": floor_failures,
        })


def measure(entry, finish=False):
    repo, output = paths(entry)
    venv = repo / ".measure-venv"
    python = venv / "bin" / "python"
    if not finish:
        parent = benchmark_checkout(repo, entry)
        fetch_source(parent, check_parent(ROOT), str(ROOT))
        git(parent, "remote", "set-url", "origin", server_url(os.environ["CI_PROJECT_PATH"]))
        update_submodules(parent, "tools/provisioning")
        shutil.copytree(output / "firmware", repo / "out")
        manifest = json.loads((repo / "out" / "benchmark_build_manifest.json").read_text(encoding="utf-8"))
        if (manifest["parent_sha"], manifest["benchmark_sha"]) != (check_parent(ROOT), entry["commit"]):
            raise ValueError("Firmware manifest disagrees with the pipeline or benchmark checkout")
        artifact_commit(repo / "out" / "common", manifest["parent_sha"])
        if entry["project_id"] == 178:
            seconds = rx72n_observation_seconds(repo, manifest)
            print(f"178 observation budget for all BENCH phases: {seconds} seconds", flush=True)
            set_rx72n_observation_timeout(repo, seconds)
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "-r",
                        str(parent / "tools/ci/requirements.txt")], check=True)
    if not python.is_file():
        return
    args = ["--park-if-needed"] if finish else []
    invoke(repo, [str(python), "-B", "tools/measure.py", *args], log=repo / "measure.log",
           timeout=135 * 60 if not finish else 20 * 60)
    if not finish:
        folder = "hw_smoke" if entry["project_id"] == 178 else "hw_provision"
        data = read_json(repo / "artifacts" / folder / "lanbench_summary.json")
        manifest = data["manifest"]
        if (manifest["parent_sha"], manifest["benchmark_sha"]) != (check_parent(ROOT), entry["commit"]):
            raise ValueError("Measurement source mismatch")
        write_json(output / "measurement/results.json", {
            "parent_sha": manifest["parent_sha"], "benchmark_sha": manifest["benchmark_sha"],
            "speeds": normalized_speeds(entry, data),
        })


def normalized_speeds(entry, summary):
    project = entry["project_id"]
    if not (summary.get("pass") if project in (178, 142, 190) else summary.get("passed")):
        raise ValueError("Benchmark did not pass")

    def speed(value, **extra):
        return {"value": value, "unit": "kbps", **extra}

    if project in (178, 142, 212) or (project == 221 and entry["variant"] in (
        RX671_TSIP_DUAL_PROFILE, RX671_TSIP_COMBINED_PROFILE, RX671_TSIP_TLS13_PROFILE,
    )):
        # Match by BENCH ID because collection order can differ from registry order.
        if project == 212:
            rows = [(row["condition"], speed(row["kbps"])) for row in summary["measurements"]]
        else:
            rows = [(row["condition"], speed(row["metrics"]["mcu_kbps"]["median"]))
                    for row in summary.get("phases", {}).values()]
        rows.extend((row["condition"], speed(row["aggregate_kbps"]["median"],
                                             fairness=row["fairness_x10000"]["median"] / 10000))
                    for row in summary["dual_phases"].values())
        by_condition = dict(rows)
        if len(by_condition) != len(rows) or by_condition.keys() != set(entry["conditions"]):
            raise ValueError("Benchmark summary does not match the BENCH conditions")
        return [by_condition[number] for number in entry["conditions"]]
    if project == 190:
        result = []
        for direction in ("SINK", "SOURCE"):
            single = summary["phases"]["TLS_" + direction]["mcu_kbps"]
            dual = summary["dual_phases"]["DUAL_" + direction]
            result.extend((speed(single["median"]),
                           speed(dual["aggregate_kbps"]["median"],
                                 fairness=dual["fairness_x10000"]["median"] / 10000)))
        return result
    if project == 146:
        tcp_conditions = {"SINK": "BENCH-13", "SOURCE": "BENCH-15"}
        rows = [(tcp_conditions[row["direction"]], speed(row["device_payload_bps"] // 1000))
                for row in summary["measurements"]]
        rows.extend((row["condition"], speed(row["kbps"])) for row in summary["tls_throughput"].values())
        rows.extend((row["condition"], speed(row["aggregate_kbps"]["median"],
                                             fairness=row["fairness_x10000"]["median"] / 10000))
                    for row in summary["dual_directions"].values())
        by_condition = dict(rows)
        if len(by_condition) != len(rows) or by_condition.keys() != set(entry["conditions"]):
            raise ValueError("Cellular benchmark summary does not match the BENCH conditions")
        return [by_condition[number] for number in entry["conditions"]]
    if entry["variant"].startswith("dual-"):
        dual = summary["dual"]
        return [speed(dual["aggregate_kbps"], fairness=dual["fairness_permille"] / 1000)]
    rates = {(item["transport"] + "_" + item["direction"]): item["kbps"] for item in summary["measurements"]}
    phases = {"tcp": SINGLE_STREAM_PHASES[:2], "tls-sink": ("TLS_SINK",),
              "tls-source": ("TLS_SOURCE",)}[entry["variant"]]
    return [speed(rates[p]) for p in phases]



SINGLE_FLOOR_ERROR = re.compile(r"(?:TCP|TLS) (?:SINK|SOURCE) kbps=\d+ below floor=\d+")
DUAL_FLOOR_ERROR = re.compile(r"dual (?:aggregate_kbps|fairness)=\d+ below floor=\d+")


def measured_speeds(registry, entry, summary):
    if entry["project_id"] != 221 or entry["variant"] == RX671_TSIP_TLS13_PROFILE:
        return normalized_speeds(entry, summary), []

    # Accept a complete firmware run with a pure performance failure from
    # the standalone observer. Missing or structurally invalid data still fail
    # the measurement, even if a rate was also below its floor.
    errors = summary["errors"]
    dual = entry["variant"] == RX671_TSIP_DUAL_PROFILE or entry["variant"].startswith("dual-")
    combined = entry["variant"] == RX671_TSIP_COMBINED_PROFILE
    floor_patterns = ((SINGLE_FLOOR_ERROR, DUAL_FLOOR_ERROR) if combined else
                      (DUAL_FLOOR_ERROR,) if dual else (SINGLE_FLOOR_ERROR,))
    if (not summary["firmware_pass_marker"] or summary["passed"] != (not errors)
            or any(not any(pattern.fullmatch(error) for pattern in floor_patterns) for error in errors)):
        raise ValueError("RX671 TSIP benchmark did not produce a complete passing firmware run")
    speeds = normalized_speeds(entry, {**summary, "passed": True})
    if dual:
        return speeds, errors   # Preserve the standalone aggregate and fairness floors.

    floor = registry["benchmark_thresholds"]["rx671:tsip:single_kbps"]
    failures = [error for error in errors if DUAL_FLOOR_ERROR.fullmatch(error)]
    for condition, speed in zip(entry["conditions"], speeds, strict=True):
        if combined and "fairness" in speed:
            continue
        speed["minimum_kbps"] = floor
        if speed["value"] < floor:
            failures.append(f"{condition} kbps={speed['value']} below floor={floor}")
    return speeds, failures

def records(entry, summary, parent_commit, pipeline):
    if (summary["parent_sha"], summary["benchmark_sha"]) != (parent_commit, entry["commit"]):
        raise ValueError("Benchmark summary does not match the source commits")
    result = []
    for condition, speed in zip(entry["conditions"], summary["speeds"], strict=True):
        value = speed["value"]
        if not math.isfinite(value) or value <= 0 or speed["unit"] not in ("bps", "kbps"):
            raise ValueError(f"Invalid measurement for {condition}")
        if "fairness" in speed and not 0 < speed["fairness"] <= 1:
            raise ValueError(f"Invalid fairness for {condition}")
        result.append({
            "condition": condition, "backend": entry["backend"], **speed,
            "build": entry["name"], "benchmark_project_id": entry["project_id"],
            "comparison_only": entry.get("comparison_only", False), "benchmark_commit": entry["commit"],
            "parent_commit": parent_commit, "pipeline": pipeline,
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "retire", "build", "measure", "finish", "record", "peer-up", "peer-down"))
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    registry = load_registry()
    if args.action == "prepare":
        prepare(registry)
        return
    if args.action == "retire":
        retire_source(source_path(registry))
        return
    if len(args.names) != 1:
        parser.error("Choose one benchmark")
    entry = next((e for e in registry["benchmarks"] if e["name"] == args.names[0]), None)
    if entry is None:
        parser.error("Choose an integrated benchmark from tests.json")
    if args.action == "build":
        build(registry, entry)
    elif args.action in ("measure", "finish"):
        legacy = entry["project_id"] in (178, 142)
        if not legacy:
            enter_venv()
        finish = args.action == "finish"
        failed = True
        try:
            if legacy:
                measure(entry, finish=finish)
            else:
                newer_measure(registry, entry, finish=finish)
            failed = False
        finally:
            if not finish:
                repo, output = paths(entry)
                try:
                    publish_diagnostics(repo, output / "measurement/diagnostics",
                                        registry["boards"][entry["board"]], failed=failed)
                except OSError:
                    print("Could not save benchmark diagnostics.", file=sys.stderr)
                    if not failed:
                        raise
    elif args.action in ("peer-up", "peer-down"):
        enter_venv()
        repo, output = paths(entry)
        benchmark_checkout(repo, entry)
        tsip = entry["backend"] == "tsip"
        pipeline = os.environ["CI_PIPELINE_ID"] + ("-tsip" if tsip else "")
        peer_action(repo, args.action, peer_path(entry), pipeline, output / "tls", tsip=tsip)
    else:
        _, output = paths(entry)
        summary = read_json(output / "measurement/results.json")
        result = records(entry, summary, check_parent(ROOT), os.environ["CI_PIPELINE_ID"])
        write_json(output / "records.json", [{**record, "job_url": os.environ.get("CI_JOB_URL", "")} for record in result])
        if failures := summary.get("floor_failures"):
            raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
