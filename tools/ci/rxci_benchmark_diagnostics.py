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
    "peer-capture.log", "peer-tcp.tsv",
    "artifacts/hw_smoke/monitor.log", "artifacts/hw_smoke/lanbench_uart.log",
    "artifacts/hw_smoke/lanbench_summary.json",
    "artifacts/hw_provision/monitor.log", "artifacts/hw_provision/lanbench_uart.log",
    "artifacts/hw_provision/lanbench_summary.json",
)
TAIL_LINES = 25
REDACTED = "[redacted]"
SECRET_FIELD = (
    r"(?:passphrase|password|psk|token|jwt|access[-_ ]?token|refresh[-_ ]?token|api[-_ ]?key|"
    r"session[-_ ]?token|secret|client[-_ ]?secret|(?:aws[-_ ]?)?secret[-_ ]?access[-_ ]?key|"
    r"(?:client[-_ ]?)?private[-_ ]?key(?:[-_ ]?(?:pem|hex))?)"
)
ASSIGNMENT = re.compile(
    rf"""(?im)(\b{SECRET_FIELD}\b[\t ]*[:=][\t ]*)("[^"\r\n]*"|'[^'\r\n]*'|[^\s,;&]+)"""
)
UNQUOTED_PASSWORD = re.compile(
    r"""(?im)(\b(?:passphrase|password)\b[\t ]*[:=][\t ]*)(?!["'\[])([^\r\n]+?)"""
    r"(?=[\t ]+(?:[A-Za-z_][\w-]*=|PASS\b|FAIL\b|connected\b|failed\b)|[,;]|$)"
)
SECRET_KEY = re.compile(rf"^{SECRET_FIELD}$", re.I)
PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S,
)
AUTH_ARGUMENT = re.compile(r"(?i)(\bAuthorization[ \t]*[:=][ \t]*Bearer[ \t]+|-auth[ \t]+id[ \t]+)\S+")
URL_PASSWORD = re.compile(r"(?i)(\bhttps?://[^:/@\s]+:)[^/@\s]+(?=@)")
SECRET_ENV = re.compile(
    r"(?:^|_)(?:PASSPHRASE|PASSWORD|PSK|TOKEN|JWT|SECRET|API_KEY|PRIVATE_KEY|PRIVATE_HEX|"
    r"KEY_UPDATE_(?:KEY|CBC_AES128|CBC_MAC_AES128)_HEX)(?:$|_)", re.I,
)


def redact_text(text, private_values=()):
    """Mask reusable credentials, leaving network and device diagnostics readable."""
    values = {value for key, value in os.environ.items()
              if len(value) >= 4 and SECRET_ENV.search(key)}
    values.update(value for value in private_values if value)
    text = PRIVATE_KEY_BLOCK.sub(REDACTED, text)
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    text = AUTH_ARGUMENT.sub(lambda match: match[1] + REDACTED, text)
    text = URL_PASSWORD.sub(lambda match: match[1] + REDACTED, text)
    text = UNQUOTED_PASSWORD.sub(lambda match: match[1] + REDACTED, text)
    return ASSIGNMENT.sub(lambda match: match[1] + REDACTED, text)


def public_summary(text, private_values=()):
    try:
        data = json.loads(text)
    except ValueError:
        return {"invalid_json": True}
    if not isinstance(data, dict):
        return {"invalid_json": True}

    def clean(value):
        if isinstance(value, dict):
            return {redact_text(key, private_values): REDACTED if SECRET_KEY.fullmatch(key) else clean(item)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return redact_text(value, private_values) if isinstance(value, str) else value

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
    private_root = repo.resolve()
    captures = {}
    for name in LOGS:
        source = repo / name
        if source.is_file() and source.resolve().is_relative_to(private_root):
            captures[name] = source.read_text(encoding="utf-8", errors="replace")
    inputs = list(captures)
    # A value identified in a labelled line can reappear elsewhere, for
    # example as part of an otherwise unstructured error message.
    private_values = set()
    for text in captures.values():
        for match in ASSIGNMENT.finditer(text):
            value = (UNQUOTED_PASSWORD.match(text, match.start()) or match)[2].strip("\"'")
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
            if name == "provision.log":
                # A provisioning exception can include a multiline UART reply.
                # Keep its reason even when the following heartbeat fills the tail.
                for line in lines[:-TAIL_LINES]:
                    if line.startswith(("TimeoutError: ", "RuntimeError: ", "subprocess.TimeoutExpired: ")):
                        print(line, flush=True)
            if name == "certificate.log":
                for line in lines[:-TAIL_LINES]:
                    if any(marker in line for marker in (
                        "[cli]", "[CLI_RX]", "Press CLI and enter", "CLI provisioning mode active",
                        "Going to FreeRTOS-CLI !",
                    )):
                        print(line, flush=True)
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
