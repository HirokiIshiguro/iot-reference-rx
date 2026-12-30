"""Memory that is left after an OTA update, from the UART log of the new version.

Heap: the application writes its smallest free heap right before it accepts itself. By then it has made the TLS
connection, which needs the most memory. The limit is one TLS record of the largest size (2^14 bytes, RFC 8446 5.1).
Network buffers: FreeRTOS+TCP of RX72N writes a line when their number changes. They must never run out.
EK-RX671 writes these values and those of the Wi-Fi driver in one line of its own, which tools/test_rx671_ota.py judges.
"""

from __future__ import annotations

import re
from pathlib import Path

MINIMUM_FREE_HEAP = 16384
MINIMUM_FREE_BUFFERS = 1
STAMP = re.compile(r"\[[0-9T:.+-]+\]\[\+[0-9.]+s\] ")        # the observing tools put it before every piece they receive
START = "OTA over MQTT demo, Application version"
HEAP = re.compile(r"Smallest free heap since the start: (\d+) bytes")
BUFFERS = re.compile(r"Network buffers: \d+ lowest (\d+)")


def problems(board: str, log: str) -> list[str]:
    log = STAMP.sub("", log).replace("\r", "")
    new_version = log.rpartition(START)[2]
    found = []
    heap = HEAP.findall(new_version)
    if not heap:
        found.append("the new version did not write its smallest free heap")
    elif int(heap[-1]) < MINIMUM_FREE_HEAP:
        found.append(f"the smallest free heap was {heap[-1]} bytes, less than {MINIMUM_FREE_HEAP}")
    if board == "rx72n":
        buffers = BUFFERS.findall(new_version)
        if not buffers:
            found.append("the new version did not write the number of free network buffers")
        elif int(buffers[-1]) < MINIMUM_FREE_BUFFERS:
            found.append("the network buffers ran out")
    return found


def check(test: dict, logs: Path) -> None:
    if test["feature"] != "ota":
        return
    found = problems(test["board"], (Path(logs) / "ota" / "ota_uart_raw.log").read_text(encoding="utf-8", errors="replace"))
    if found:
        raise RuntimeError("memory after the update: " + "; ".join(found))
