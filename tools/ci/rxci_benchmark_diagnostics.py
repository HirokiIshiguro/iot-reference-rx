"""Publish safe benchmark diagnostics and protect the original captures."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile


LOGS = (
    "measure.log", "observe.log", "summary.log", "lanbench.log", "bg96-uart.log",
    "certificate.log", "provision.log", "uart-download.log", "results/summary.json",
    "artifacts/hw_smoke/monitor.log", "artifacts/hw_smoke/lanbench_uart.log",
    "artifacts/hw_smoke/lanbench_summary.json",
    "artifacts/hw_provision/monitor.log", "artifacts/hw_provision/lanbench_uart.log",
    "artifacts/hw_provision/lanbench_summary.json",
)
TAIL_LINES = 25
REDACTED = "[restricted details omitted]"
# Only copy known messages and numeric measurement fields. UART and free-form
# errors can contain a peer address, device identity, Wi-Fi or provisioning data.
PUBLIC_MESSAGE = re.compile(
    r"\[LANBENCH(?:-SUMMARY)?\]\s+(?:PASS|FAIL|TCP (?:SINK|SOURCE)|TLS(?:13)? (?:SINK|SOURCE)|DUAL (?:SUMMARY|RESOURCES))"
    r"|missing (?:DUAL SUMMARY|DUAL RESOURCES|firmware PASS marker|(?:TCP|TLS) (?:SINK|SOURCE) result)"
    r"|(?:TCP|TLS) (?:SINK|SOURCE) (?:kbps|bytes)=[0-9]+ (?:below floor|expected)=[0-9]+"
    r"|dual (?:aggregate_kbps|fairness|mode)=[0-9]+ (?:below floor|expected)=[0-9]+"
    r"|(?:aggregate_kbps|fairness_permille|fairness_x10000|kbps|elapsed_ms)=[0-9]{1,12}(?![A-Za-z0-9_.:-])"
    r"|(?:HardFault|assertion failed|timed out|timeout|SerialException|PermissionError|ModuleNotFoundError|"
    r"RuntimeError|ValueError|ConnectionError|TimeoutError|unrecognized arguments|"
    r"Firmware manifest disagrees|A firmware artifact differs from the build manifest|LAN benchmark did not pass|"
    r"FreeRTOS|Wi-Fi join failed|DHCP lease acquired)"
    r"|(?:check|phase)\s*[:=]\s*(?:TCP|TLS|TLS13|DUAL)[_-](?:SINK|SOURCE)"
    r"|\bBENCH-[0-9]{2}\b",
    re.IGNORECASE,
)


def public_line(line):
    if not line.strip():
        return ""
    return " | ".join(match.group() for match in PUBLIC_MESSAGE.finditer(line)) or REDACTED


def public_summary(text):
    try:
        data = json.loads(text)
    except ValueError:
        return {"invalid_json": True}
    if not isinstance(data, dict):
        return {"invalid_json": True}
    summary = {name: data[name] for name in ("pass", "passed", "firmware_pass_marker")
               if isinstance(data.get(name), bool)}
    for name in ("errors", "failures"):
        if isinstance(data.get(name), list):
            summary[name] = [public_line(json.dumps(item)) for item in data[name]]
    return summary


def protect_logs(repo, output, inputs, board):
    secret = board.get("image_secret_variable", {}).get("app") or board.get("private_key_variable")
    value = os.environ.get(secret, "") if secret else ""
    if not value or not Path(value).is_file():
        return False

    # Legacy jobs have their own virtualenv. Newer jobs already use the
    # parent's virtualenv. Both have the existing artifact protection tool's
    # dependency without requiring any new CI variable.
    python = repo / ".measure-venv/bin/python"
    if not python.is_file():
        python = Path(sys.executable)
    helper = Path(__file__).with_name("protect_secret_artifact.py")
    with tempfile.TemporaryDirectory(dir=repo) as temporary:
        archive = Path(temporary) / "diagnostics.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name in inputs:
                bundle.write(repo / name, name)
        result = subprocess.run(
            [str(python), str(helper), "encrypt", "--input", str(archive),
             "--output", str(output / "diagnostics.zip.enc"), "--secret-env", secret,
             "--context", "benchmark-measurement"],
            capture_output=True, timeout=60,
        )
    return result.returncode == 0


def publish_diagnostics(repo, output, board, *, failed):
    """Preserve all shareable diagnostics, even when the subprocess failed."""
    output.mkdir(parents=True, exist_ok=True)
    inputs = []
    private_root = repo.resolve()
    for name in LOGS:
        source = repo / name
        if not source.is_file() or not source.resolve().is_relative_to(private_root):
            continue
        inputs.append(name)
        text = source.read_text(encoding="utf-8", errors="replace")
        if source.suffix == ".json":
            lines = json.dumps(public_summary(text), indent=2).splitlines()
        else:
            lines = [public_line(line) for line in text.splitlines()]
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if failed:
            print(f"--- {name}: shareable diagnostic tail ---", flush=True)
            print("\n".join(lines[-TAIL_LINES:]), flush=True)

    protected = False
    if inputs:
        try:
            protected = protect_logs(repo, output, inputs, board)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("Could not protect the original benchmark diagnostics.", file=sys.stderr)
    (output / "capture.json").write_text(json.dumps({
        "measurement_failed": failed, "files": inputs, "originals_encrypted": protected,
    }, indent=2) + "\n", encoding="utf-8")
