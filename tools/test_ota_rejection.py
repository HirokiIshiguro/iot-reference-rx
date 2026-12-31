#!/usr/bin/env python3
"""Observe on the UART that the device rejects OTA updates whose signature it must not accept.

Two updates wait for the device. The first has no signature, the second is signed with a key that the device does
not know. The device must report both as failed, start neither, and keep running the version it started with:

1. It reads the job without a signature, reports the failure and asks for the next job without a reset.
2. It downloads the second update, finds that the signature is wrong, reports the failure and resets itself.
3. The boot loader checks the received image again and rejects it. It then exchanges the banks and back, and checks
   the old image on the way ("integrity check...OK"). It starts the old version.
4. The old version connects again and finds no job left.

RX72N and RX65N use this file as a tool. test_rx671_ota.py installs its baseline first and then uses RejectionObserver.
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
import time
from pathlib import Path

from rx671_ota_host import BufferedSerialReader, TimestampLog, open_serial, run_checked, write_json
from test_ota import TLS_VERSION_RE, VERSION_RE

# (name, pattern): what the UART must show, in this order.
STEPS = (
    ("old version started", VERSION_RE.pattern),
    ("job without a signature rejected", r"Failed to parse the job document!"),
    ("first failure reported", r"OTA is failed!"),
    ("job with an unknown signer received", r"Received OTA Job\."),
    ("download completed", r"Close file event Received"),
    ("signature rejected", r"signature verification failed"),
    ("second failure reported", r"OTA is failed!"),
    ("boot loader restarted", r"^RX secure boot program\s*$"),
    ("image rejected by the boot loader", r"integrity check\.\.\.NG"),
    ("old version restarted", VERSION_RE.pattern),
    ("no job left", r"No pending jobs\."),
)
FORBIDDEN = {
    "the device accepted the signature": r"signature verification passed",
    "the device activated the image": r"Activate Image event Received",
}
# Between these two steps the device must take the next job without a restart. Either line shows a restart.
NO_RESTART_FROM, NO_RESTART_UNTIL = "job without a signature rejected", "second failure reported"
RESTART = rf"^RX secure boot program\s*$|{VERSION_RE.pattern}"
# The application asks for a reset when the communication module does not start.
STARTUP_FAILURES = r"Cellular init failed|Cellular Open Failed"


class RejectionObserver:
    """Judges the UART lines of one test. Feed every line; read finished() and failure."""

    def __init__(self, candidate_version: str, require_tls_version: str = ""):
        self.candidate_version = candidate_version
        self.require_tls_version = require_tls_version
        self.failure = ""
        self.reached: list[dict] = []
        self.versions: list[str] = []
        self.tls_versions: list[str] = []
        self.startup_failure = False

    @property
    def next_step(self) -> str:
        return STEPS[len(self.reached)][0] if len(self.reached) < len(STEPS) else ""

    def finished(self) -> bool:
        return not self.failure and len(self.reached) == len(STEPS)

    def fail(self, reason: str) -> None:
        self.failure = self.failure or reason

    def consume_line(self, line: str, elapsed: float) -> None:
        line = line.strip()
        for reason, pattern in FORBIDDEN.items():
            if re.search(pattern, line):
                self.fail(f"{reason}: {line}")
        names = [step["name"] for step in self.reached]
        if NO_RESTART_FROM in names and NO_RESTART_UNTIL not in names and re.search(RESTART, line):
            self.fail(f"the device restarted before it rejected the second update: {line}")
        self.startup_failure = self.startup_failure or bool(re.search(STARTUP_FAILURES, line))
        tls = TLS_VERSION_RE.search(line)
        if tls:
            self.tls_versions.append(tls.group(1))
            if self.require_tls_version and tls.group(1) != self.require_tls_version:
                self.fail(f"TLS version {tls.group(1)} instead of {self.require_tls_version}")
        version = VERSION_RE.search(line)
        if version:
            self._version(".".join(version.groups()))
        if len(self.reached) < len(STEPS) and re.search(STEPS[len(self.reached)][1], line):
            self.reached.append({"name": self.next_step, "seen_at": round(elapsed, 3), "line": line})

    def _version(self, version: str) -> None:
        self.versions.append(version)
        if version == self.candidate_version:
            self.fail(f"the rejected version {version} started")
        elif version != self.versions[0]:
            self.fail(f"version {version} started instead of {self.versions[0]}")

    def summary(self) -> dict:
        tls_ok = not self.require_tls_version or len(self.tls_versions) >= 2
        if self.finished() and not tls_ok:
            self.fail("fewer than two TLS connections were seen")
        if not self.finished() and not self.failure:
            self.fail(f"not seen: {self.next_step}")
        return {
            "success": not self.failure,
            "failure": self.failure,
            "candidate_version": self.candidate_version,
            "versions_seen": self.versions,
            "require_tls_version": self.require_tls_version,
            "tls_versions_seen": self.tls_versions,
            "steps": self.reached,
            "steps_missing": [name for name, _ in STEPS[len(self.reached):]],
        }


class LineSplitter:
    """Turns UART chunks into complete lines."""

    def __init__(self):
        self.pending = ""

    def lines(self, text: str) -> list[str]:
        lines = (self.pending + text).splitlines(keepends=True)
        self.pending = lines.pop() if lines and not lines[-1].endswith(("\r", "\n")) else ""
        return lines


def print_result(summary: dict) -> None:
    for step in summary["steps"]:
        print(f"[{step['seen_at']:8.3f}s] {step['name']}")
    print("[PASS] the device rejected both updates" if summary["success"] else f"[FAIL] {summary['failure']}")


def observe(args: argparse.Namespace, port, observer: RejectionObserver, *, reset=run_checked,
            clock=time.monotonic) -> int:
    """Reset the board and read the UART until the test is decided. Returns the number of resets after the first."""
    log, splitter = TimestampLog(args.raw_log), LineSplitter()
    command = shlex.split(args.reset_cmd)
    started = clock()
    resets = 0
    port.reset_input_buffer()
    reset(command, label="reset the board", timeout=args.reset_timeout)
    deadline = clock() + args.timeout
    while clock() < deadline:
        chunk = port.read(port.in_waiting or 1)
        if not chunk:
            continue
        text = chunk.decode("utf-8", errors="replace")
        log.write(text)
        for line in splitter.lines(text):
            observer.consume_line(line, clock() - started)
        if observer.failure or observer.finished():
            break
        if observer.startup_failure:
            observer.startup_failure = False
            if resets >= args.startup_reset_retries:
                observer.fail(f"the communication module did not start after {resets} resets")
                break
            resets += 1
            log.write(f"\n[HOST] the communication module did not start; reset {resets}/{args.startup_reset_retries}\n")
            waited = clock()
            reset(command, label="reset the board again", timeout=args.reset_timeout)
            deadline += clock() - waited     # The wait for the rfp-cli lock is not part of the observation.
    return resets


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, required=True)
    parser.add_argument("--reset-cmd", required=True, help="Command that resets the board and lets it run")
    parser.add_argument("--reset-timeout", type=float, default=300.0)
    parser.add_argument("--startup-reset-retries", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--candidate-version", required=True, help="Version of the updates that must not start")
    parser.add_argument("--require-tls-version", choices=("TLSv1.2", "TLSv1.3"), default="")
    parser.add_argument("--raw-log", type=Path, required=True)
    parser.add_argument("--summary-json", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    observer = RejectionObserver(args.candidate_version, args.require_tls_version)
    port = BufferedSerialReader(open_serial(args.port, args.baud))
    resets = 0
    try:
        port.start()
        resets = observe(args, port, observer)
    except Exception as error:
        observer.fail(f"{type(error).__name__}: {error}")
    finally:
        port.close()
        summary = {**observer.summary(), "startup_resets": resets}
        write_json(args.summary_json, summary)
        print_result(summary)
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
