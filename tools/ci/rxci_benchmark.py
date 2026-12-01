"""Run a pinned communications benchmark inside the parent's child pipeline."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from rxci import load_registry


ROOT = Path(__file__).resolve().parents[2]
SINGLE_STREAM_PHASES = ("TCP_SINK", "TCP_SOURCE", "TLS_SINK", "TLS_SOURCE")


def git(repo, *args, capture=False):
    result = subprocess.run(
        ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-C", str(repo), *args],
        check=True, text=True, stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout.strip("\r\n") if capture else None


def source_path(registry):
    pipeline = os.environ["CI_PIPELINE_ID"]
    if not re.fullmatch(r"[0-9]+", pipeline):
        raise ValueError("Expected a numeric child pipeline ID")
    return Path(registry["workspace_root"]) / f"rxci-bench-src-{pipeline}"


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
    include = subprocess.run(["git", "-C", str(ROOT), "config", "--get", "include.path"],
                             text=True, capture_output=True, check=False).stdout.strip()
    config = ["-c", f"include.path={include}"] if include else []
    git(repo, *config, "submodule", "update", "--init", "--depth=1", "--jobs=8",
        *(["--recursive"] if recursive else []), "--", *paths)


def prepare(registry):
    destination = source_path(registry)
    ready = destination / ".git" / "rxci-benchmark-source.ready"
    commit = check_parent(ROOT)
    if ready.is_file() and ready.read_text(encoding="ascii") == commit:
        check_parent(destination)
        return
    if destination.exists():
        shutil.rmtree(destination)
    fetch_source(destination, commit, str(ROOT))
    git(destination, "remote", "set-url", "origin", server_url(os.environ["CI_PROJECT_PATH"]))
    update_submodules(destination, recursive=True)
    status = git(destination, "submodule", "status", "--recursive", capture=True)
    if not status or any(not line.startswith(" ") for line in status.splitlines()):
        raise ValueError("The parent source cache has missing or mismatched dependencies")
    ready.write_text(commit, encoding="ascii")


def paths(entry):
    name = entry["name"].replace(":", "-")
    output = ROOT / "out" / "benchmarks" / name
    return ROOT / f"bench-{os.environ['CI_JOB_ID']}", output


def benchmark_checkout(repo, entry):
    fetch_source(repo, entry["commit"], server_url(entry["project"]))
    if entry["project_id"] == 142:
        update_submodules(repo, "external/mbedtls-benchmark")
    return repo / "external" / "iot-reference-rx"


def artifact_commit(directory, expected):
    if json.loads((directory / "build.json").read_text(encoding="utf-8"))["commit"] != expected:
        raise ValueError(f"{directory.name} artifact was built from a different parent commit")


def build(registry, entry):
    repo, output = paths(entry)
    parent = benchmark_checkout(repo, entry)
    seed = source_path(registry)
    commit = check_parent(seed)
    if (seed / ".git" / "rxci-benchmark-source.ready").read_text(encoding="ascii") != commit:
        raise ValueError("Parent source cache was not fully initialized")
    shutil.copytree(seed, parent, dirs_exist_ok=True)
    check_parent(parent)
    board = ROOT / "out" / entry["board"]
    common, boot = board / "common", board / "software" / "app"
    artifact_commit(common, commit)
    artifact_commit(boot, commit)
    env = {**os.environ, "RXCI_BENCHMARK_COMMON": str(common), "RXCI_BENCHMARK_BOOT": str(boot),
           "CI_COMMIT_BRANCH": ""}
    subprocess.run([sys.executable, "-B", "tools/build.py"], cwd=repo, env=env, check=True)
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
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "-r",
                        str(parent / "tools/ci/requirements.txt")], check=True)
    if not python.is_file():
        return
    args = ["--park-if-needed"] if finish else []
    try:
        subprocess.run([str(python), "-B", "tools/measure.py", *args], cwd=repo, check=True)
    finally:
        for folder in (repo / "artifacts").glob("hw_*"):
            shutil.copytree(folder, output / "measurement", dirs_exist_ok=True)


def records(entry, summary, parent_commit, pipeline):
    manifest = summary["manifest"]
    if not summary["pass"] or (manifest["parent_sha"], manifest["benchmark_sha"]) != (parent_commit, entry["commit"]):
        raise ValueError("Benchmark summary failed or does not match the source commits")
    result = []
    for condition, phase in zip(entry["conditions"], SINGLE_STREAM_PHASES, strict=True):
        speed = summary["phases"][phase]["metrics"]["mcu_kbps"]
        value, unit = speed["median"], speed["unit"]
        if not math.isfinite(value) or value <= 0 or unit != "kbps":
            raise ValueError(f"Invalid measurement for {condition}")
        result.append({
            "condition": condition, "backend": entry["backend"], "value": value, "unit": unit,
            "build": entry["name"], "benchmark_commit": entry["commit"],
            "parent_commit": parent_commit, "pipeline": pipeline,
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "prepare", "retire", "build", "measure", "finish", "record"))
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    if args.action == "check":
        raise SystemExit("Benchmark integration pending: " + ", ".join(args.names))
    registry = load_registry()
    if args.action == "prepare":
        prepare(registry)
        return
    if args.action == "retire":
        destination = source_path(registry)
        if destination.exists():
            shutil.rmtree(destination)
        return
    if len(args.names) != 1:
        parser.error("Choose one benchmark")
    entry = next((e for e in registry["benchmarks"] if e["name"] == args.names[0] and e["integrated"]), None)
    if entry is None:
        parser.error("Choose an integrated benchmark from tests.json")
    if args.action == "build":
        build(registry, entry)
    elif args.action in ("measure", "finish"):
        measure(entry, finish=args.action == "finish")
    else:
        _, output = paths(entry)
        summary = json.loads((output / "measurement" / "lanbench_summary.json").read_text(encoding="utf-8"))
        result = records(entry, summary, check_parent(ROOT), os.environ["CI_PIPELINE_ID"])
        (output / "records.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
