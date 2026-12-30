"""How long an OTA update takes, from the UART summary of the observing tool.

Received: from "Starting The Download." to "Close file event Received".
Confirmed: from "Starting The Download." until the new version accepts itself after the reset. CK-RX65N is reset by
the test 15 s after the activation, and that wait is part of its time.
"""

from __future__ import annotations

import json
from pathlib import Path

FILE = "measured.json"                      # in the log folder of the test; rxci_results.write_command names it
SPANS = (("受信の完了まで", "close_file"), ("更新の確定まで", "image_accepted"))
VERSIONS = (("tls12", "TLS 1.2"), ("tls13", "TLS 1.3"))
CONDITIONS = tuple((f"OTA-TIME-{number:02d}", span, marker, tls, version) for number, (span, marker, tls, version) in enumerate(
    ((span, marker, tls, version) for span, marker in SPANS for tls, version in VERSIONS), 1))


def table(boards: list[str]) -> dict:
    """The conditions, in the form that qc_evidence reads."""
    return {"title": "OTA の時間（ダウンロードの開始から）", "labels": ["区間", "TLS"],
            "series": [{"id": "sw", "title": "software"}, {"id": "tsip", "title": "TSIP"}],
            "items": [{"id": f"{number}@{board.upper()}", "column": board, "values": [span, version]}
                      for board in boards for number, span, _, _, version in CONDITIONS]}


def seen_at(summary: dict, marker: str) -> float | None:
    """The three observing tools write the same markers in different places."""
    markers = summary.get("detected_markers") or summary.get("markers") or (summary.get("ota") or {}).get("markers") or {}
    entry = markers.get(marker) or {}
    return entry.get("seen_at", entry.get("first_seen_at"))


def measured(test: dict, summary: dict) -> dict:
    start = seen_at(summary, "download_started")
    found = {}
    for number, _, marker, tls, _ in CONDITIONS:
        end = seen_at(summary, marker)
        if tls == test["tls"] and start is not None and end is not None and end > start:
            found[f"{number}@{test['board'].upper()}"] = {test["backend"]: {"value": round(end - start), "unit": "秒"}}
    return found


def write(test: dict, logs: Path) -> None:
    """A marker that the UART lost leaves its time out; the verdict of the test does not depend on it."""
    path = Path(logs) / "ota" / "ota_summary.json"
    if test["feature"] == "ota" and path.is_file():
        (Path(logs) / FILE).write_text(json.dumps(measured(test, json.loads(path.read_text(encoding="utf-8"))), ensure_ascii=False)
                                       + "\n", encoding="utf-8")
