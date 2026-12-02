"""Publish safe benchmark diagnostics and protect the original captures."""
import ipaddress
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
REDACTED = "[redacted]"
SECRET_FIELD = (
    r"(?:ssid|passphrase|password|psk|token|api[-_ ]?key|secret|private[-_ ]?key|"
    r"certificate|cert|endpoint|peer(?:[-_ ]?(?:host|address))?|server(?:[-_ ]?(?:host|address))?|"
    r"host(?:name)?|ip(?:[-_ ]?(?:address|identifier))?|ipv[46]|mac(?:[-_ ]?address)?|"
    r"serial(?:[-_ ]?(?:number|no))?|s/n|(?:device|emulator|debugger)[-_ ]?(?:id|serial)|"
    r"thing[-_ ]?name|imei|imsi|iccid)"
)
ASSIGNMENT = re.compile(
    rf"""(?im)(\b{SECRET_FIELD}\b[\t ]*[:=][\t ]*)("[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)"""
)
UNQUOTED_WIFI = re.compile(
    r"""(?im)(\b(?:ssid|passphrase|password)\b[\t ]*[:=][\t ]*)(?!["'\[])([^\r\n]+?)"""
    r"(?=[\t ]+(?:[A-Za-z_][\w-]*=|PASS\b|FAIL\b|connected\b|failed\b)|[,;]|$)"
)
SECRET_KEY = re.compile(rf"^{SECRET_FIELD}$", re.I)
IPV6_CANDIDATE = re.compile(r"(?<![\w:])(?:[0-9a-f]*:){2,}[0-9a-f:]+(?:%[\w.-]+)?(?![\w:])", re.I)
SENSITIVE_PATTERNS = (
    (r"-----BEGIN [A-Z0-9 ]+-----.*?(?:-----END [A-Z0-9 ]+-----|\Z)", REDACTED, re.S),
    (r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/-]+=*", rf"\1{REDACTED}", 0),
    (r"(?i)\b(e2l:|e2lite:|e2ob:)[A-Za-z0-9_-]+", rf"\1{REDACTED}", 0),
    (r"(?i)(-auth\s+id\s+)\S+", rf"\1{REDACTED}", 0),
    (r"""(?i)(/dev/serial/by-(?:id|path)/)[^\s"']+""", rf"\1{REDACTED}", 0),
    (r"(?im)(\b(?:SSID|IP identifier|device serial|emulator serial|debugger serial|S/N|IMEI|IMSI|ICCID)\s+)"
     r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|[A-Za-z0-9_-]+)""", rf"\1{REDACTED}", 0),
    (r"""(?i)\bhttps?://[^\s"'<>]+""", REDACTED, 0),
    (r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b|\b(?:[0-9a-f]{4}\.){2}[0-9a-f]{4}\b", REDACTED, 0),
    (r"(?i)\b(?:0x)?[0-9a-f]{8}(?=ip\b)", REDACTED, 0),
    (r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w|\.[0-9])", REDACTED, 0),
    (r"(?i)\b(?:[a-z0-9-]+\.)+(?:amazonaws\.com|local|internal|lan|com|net|org|io|jp)\b", REDACTED, 0),
    (r"""(?i)\barn:[^\s"',;]+|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b""", REDACTED, 0),
    (r"(?i)\b(?:0x)?[0-9a-f]{32,}\b|(?<![\w/])[A-Za-z0-9+/]{64,}={0,2}(?![\w/])", REDACTED, 0),
)
SECRET_ENV = re.compile(
    r"(?:SSID|PASSPHRASE|PASSWORD|PRIVATE_KEY|(?:^|_)TOKEN(?:$|_)|ENDPOINT|BROKER|THING_NAME|"
    r"PROVISION_BLOB|(?:^|_)CERT(?:$|_))", re.I,
)


def redact_text(text, device_identifiers=()):
    """Replace sensitive values while retaining diagnostic lines and timestamps."""
    values = {value for key, value in os.environ.items()
              if len(value) >= 4 and SECRET_ENV.search(key)}
    values.update(value for value in device_identifiers if value)
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    for pattern, replacement, flags in SENSITIVE_PATTERNS:
        text = re.sub(pattern, replacement, text, flags=flags)

    def redact_ipv6(match):
        try:
            ipaddress.IPv6Address(match[0])
        except ValueError:
            return match[0]  # e.g. an hours:minutes:seconds timestamp
        return REDACTED

    text = IPV6_CANDIDATE.sub(redact_ipv6, text)
    text = UNQUOTED_WIFI.sub(lambda match: match[1] + REDACTED, text)
    return ASSIGNMENT.sub(lambda match: match[1] + REDACTED, text)


def public_summary(text, device_identifiers=()):
    try:
        data = json.loads(text)
    except ValueError:
        return {"invalid_json": True}
    if not isinstance(data, dict):
        return {"invalid_json": True}

    def clean(value):
        if isinstance(value, dict):
            return {redact_text(key, device_identifiers): REDACTED if SECRET_KEY.fullmatch(key) else clean(item)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return redact_text(value, device_identifiers) if isinstance(value, str) else value

    return clean(data)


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
    target_name = board.get("target")
    device_identifiers = ()
    if target_name:
        targets = Path(__file__).resolve().parents[1] / "idt/targets.json"
        target = json.loads(targets.read_text(encoding="utf-8"))["targets"][target_name]
        device_identifiers = (target["e2lite"], target["hostname"])
    private_root = repo.resolve()
    captures = {}
    for name in LOGS:
        source = repo / name
        if source.is_file() and source.resolve().is_relative_to(private_root):
            captures[name] = source.read_text(encoding="utf-8", errors="replace")
    inputs = list(captures)
    # A value identified in a labelled line can reappear elsewhere, for
    # example as part of an otherwise unstructured error message.
    private_values = set(device_identifiers)
    for text in captures.values():
        for pattern in (ASSIGNMENT, UNQUOTED_WIFI):
            for match in pattern.finditer(text):
                if SECRET_ENV.search(match[1].strip(" :=\t")):
                    value = match[2].strip("\"'")
                    if len(value) >= 4 and value != REDACTED:
                        private_values.add(value)
    for name, text in captures.items():
        if name.endswith(".json"):
            lines = json.dumps(public_summary(text, private_values), indent=2).splitlines()
        else:
            lines = redact_text(text, private_values).splitlines()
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
