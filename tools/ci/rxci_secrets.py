"""The logs that a test keeps hold no private key, password or token.

The values come from the CI variables of the job and from the keys that the test made. A finding names the file and
the kind of the value, never the value, and the file is replaced, because the logs become artifacts of the job.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from rxci_benchmark_diagnostics import SECRET_ENV

KEY_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
KEY_BODY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(.*?)-----END", re.S)
FRAGMENT, STEP = 32, 16     # Characters of a key that count as a leak, and the distance between two fragments.
MINIMUM_VALUE = 8           # A shorter value would also match ordinary text.
NOT_SECRET = ("CI_RUNNER_SHORT_TOKEN",)     # an identifier that GitLab prints in every job log and uses in folder names
SUFFIXES = (".log", ".txt", ".json", ".xml")


def job_secrets(environment=os.environ) -> dict[str, str]:
    """Name -> value of every CI variable that holds a secret. A variable of type File is a path."""
    found = {}
    for name, value in environment.items():
        if SECRET_ENV.search(name) and name not in NOT_SECRET and value:
            path = Path(value) if len(value) < 1024 and "\n" not in value else None
            try:
                found[name] = path.read_text(encoding="utf-8") if path and path.is_file() else value
            except (OSError, ValueError):
                found[name] = value
    return found


def fragments(value: str) -> list[str]:
    """What to look for in a log without white space: the value, or parts of the body of a private key."""
    body = KEY_BODY.search(value)
    text = re.sub(r"\s+", "", body[1] if body else value)
    if not body:
        return [text] if len(text) >= MINIMUM_VALUE else []
    return [text[start:start + FRAGMENT] for start in range(0, max(1, len(text) - FRAGMENT + 1), STEP)]


def findings(text: str, secrets: dict[str, str]) -> list[str]:
    """Names of the secrets in the text."""
    found = ["a private key (PEM)"] if KEY_BEGIN.search(text) else []
    joined = re.sub(r"\s+", "", text)
    return found + [name for name, value in sorted(secrets.items()) if any(part in joined for part in fragments(value))]


def check_logs(logs: Path, secrets: dict[str, str]) -> str:
    """Reason of the failure, or an empty string. A file with a finding is replaced by a note."""
    problems = []
    for path in sorted(Path(logs).rglob("*")):
        if path.is_file() and path.suffix in SUFFIXES:
            found = findings(path.read_text(encoding="utf-8", errors="replace"), secrets)
            if found:
                name = path.relative_to(logs).as_posix()
                path.write_text(f"The content was removed: it held {', '.join(found)}.\n", encoding="utf-8")
                problems.append(f"{name} held {', '.join(found)}")
    return "; ".join(problems)
