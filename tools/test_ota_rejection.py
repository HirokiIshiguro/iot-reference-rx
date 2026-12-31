#!/usr/bin/env python3
"""Observe on the UART that the device does not stay with OTA updates that it must not accept.

Four updates wait for the device: one without a signature, one signed with a key that the device does not know, and two
with a valid signature, whose release number is the one of the running version or an older one. The device must report
each as failed, start none, and keep running the version it started with:

1. It reads the job without a signature, reports the failure and asks for the next job without a reset.
2. It downloads each of the others, finds in the application that the signature is wrong or the release is not newer,
   reports the failure and resets itself.
3. The boot loader checks the received image again, erases it and starts the running version again.
4. After the last one the running version finds no job left.

With --rolled-back-version two newer updates with a valid signature wait instead. One stops at its first instruction, and
one cannot verify the server of AWS IoT Core. The boot loader starts each, and must return to the running version:

1. The first restarts by the watchdog and never confirms itself, so the boot loader takes it back after three starts.
2. The second gives itself up after ten minutes without AWS IoT Core.
3. The running version reports each as failed.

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
def rejected_image(name: str, reason: str) -> tuple:
    """A complete download that first the application and then the boot loader rejects."""
    return tuple((f"{name}: {step}", pattern) for step, pattern in (
        ("job received", r"Received OTA Job\."),
        ("download completed", r"Close file event Received"),
        ("rejected by the application", reason),
        ("failure reported", r"OTA is failed!"),
        ("boot loader restarted", r"^RX secure boot program\s*$"),
        ("rejected by the boot loader", r"integrity check\.\.\.NG"),
        ("running version restarted", VERSION_RE.pattern)))


NOT_NEWER = r"received release (0x[0-9a-f]{8}) is not newer than the running release "
STEPS = (
    ("running version started", VERSION_RE.pattern),
    ("no signature: job rejected", r"Failed to parse the job document!"),
    ("no signature: failure reported", r"OTA is failed!"),
    *rejected_image("unknown signer", r"signature verification failed"),
    *rejected_image("same version", NOT_NEWER + r"\1"),
    *rejected_image("older version", NOT_NEWER + r"(?!\1)0x"),
    ("no job left", r"No pending jobs\."),
)
ACTIVATED = r"Activate Image event Received"
ACCEPTED = r"New image has higher version|The new image is permanent"
ACCEPTED_SIGNATURE = r"signature verification passed"       # right for the last two updates only
SIGNATURE_REJECTED = "unknown signer: rejected by the application"
# Between these two steps the device must take the next job without a restart. Either line shows a restart.
NO_RESTART_FROM, NO_RESTART_UNTIL = "no signature: job rejected", "unknown signer: failure reported"
RESTART = rf"^RX secure boot program\s*$|{VERSION_RE.pattern}"


def rolled_back_image(name: str, running: tuple) -> tuple:
    """An update that the device starts, and then leaves for the version before it."""
    return tuple((f"{name}: {step}", pattern) for step, pattern in (
        ("job received", r"Received OTA Job\."),
        ("activated", ACTIVATED),
        *running,
        ("taken back by the boot loader", r"the update did not confirm itself\. return to the previous firmware\."),
        ("erased by the boot loader", r"the update was taken back"),
        ("running version restarted", VERSION_RE.pattern),
        ("failure reported", r"OTA is failed!")))


TRIAL_START = r"is on trial\. start {} of 3\."
ROLLBACK_STEPS = (
    ("running version started", VERSION_RE.pattern),
    *rolled_back_image("stops at the start", tuple((f"start {number}", TRIAL_START.format(number)) for number in (1, 2, 3))),
    *rolled_back_image("cannot connect", (("start 1", TRIAL_START.format(1)), ("new version started", VERSION_RE.pattern))),
    ("no job left", r"No pending jobs\."),
)
# The application asks for a reset when the communication module does not start.
STARTUP_FAILURES = r"Cellular init failed|Cellular Open Failed"


class RejectionObserver:
    """Judges the UART lines of one test. Feed every line; read finished() and failure."""

    steps = STEPS
    passed = "the device rejected every update"

    def __init__(self, older_version: str, require_tls_version: str = ""):
        self.older_version = older_version
        self.require_tls_version = require_tls_version
        self.failure = ""
        self.reached: list[dict] = []
        self.versions: list[str] = []
        self.tls_versions: list[str] = []
        self.startup_failure = False

    @property
    def next_step(self) -> str:
        return self.steps[len(self.reached)][0] if len(self.reached) < len(self.steps) else ""

    @property
    def starts(self) -> int:
        """Starts of the running version. It connects each time."""
        return sum("running version" in name for name, _ in self.steps)

    def finished(self) -> bool:
        return not self.failure and len(self.reached) == len(self.steps)

    def fail(self, reason: str) -> None:
        self.failure = self.failure or reason

    def consume_line(self, line: str, elapsed: float) -> None:
        line = line.strip()
        self._judge(line, [step["name"] for step in self.reached])
        self.startup_failure = self.startup_failure or bool(re.search(STARTUP_FAILURES, line))
        tls = TLS_VERSION_RE.search(line)
        if tls:
            self.tls_versions.append(tls.group(1))
            if self.require_tls_version and tls.group(1) != self.require_tls_version:
                self.fail(f"TLS version {tls.group(1)} instead of {self.require_tls_version}")
        version = VERSION_RE.search(line)
        if version:
            self._version(".".join(version.groups()))
        if len(self.reached) < len(self.steps) and re.search(self.steps[len(self.reached)][1], line):
            self.reached.append({"name": self.next_step, "seen_at": round(elapsed, 3), "line": line})

    def _judge(self, line: str, names: list[str]) -> None:
        if re.search(ACTIVATED, line):
            self.fail(f"the device activated the image: {line}")
        if SIGNATURE_REJECTED not in names and re.search(ACCEPTED_SIGNATURE, line):
            self.fail(f"the device accepted the signature: {line}")
        if NO_RESTART_FROM in names and NO_RESTART_UNTIL not in names and re.search(RESTART, line):
            self.fail(f"the device restarted before it rejected the second update: {line}")

    def _version(self, version: str) -> None:
        self.versions.append(version)
        if version == self.older_version:
            self.fail(f"the older version {version} started")
        elif version != self.versions[0]:
            self.fail(f"version {version} started instead of {self.versions[0]}")

    def summary(self) -> dict:
        tls_ok = not self.require_tls_version or len(self.tls_versions) >= self.starts
        if self.finished() and not tls_ok:
            self.fail(f"fewer than {self.starts} TLS connections were seen")
        if not self.finished() and not self.failure:
            self.fail(f"not seen: {self.next_step}")
        return {
            "success": not self.failure,
            "failure": self.failure,
            "older_version": self.older_version,
            "versions_seen": self.versions,
            "require_tls_version": self.require_tls_version,
            "tls_versions_seen": self.tls_versions,
            "steps": self.reached,
            "steps_missing": [name for name, _ in self.steps[len(self.reached):]],
        }


class RollbackObserver(RejectionObserver):
    """Judges the test with two updates that do not work. The version argument is the one of the updates."""

    steps = ROLLBACK_STEPS
    passed = "the device returned from every update"

    def _judge(self, line: str, names: list[str]) -> None:
        if re.search(ACCEPTED, line):
            self.fail(f"the device accepted the update: {line}")

    def _version(self, version: str) -> None:
        self.versions.append(version)
        # The update that cannot connect starts, and it can start again before it gives itself up.
        updated = self.next_step in ("cannot connect: new version started", "cannot connect: taken back by the boot loader")
        expected = self.older_version if updated else self.versions[0]
        if version != expected:
            self.fail(f"version {version} started instead of {expected}")

    def summary(self) -> dict:
        summary = super().summary()
        summary["rolled_back_version"] = summary.pop("older_version")
        return summary


class LineSplitter:
    """Turns UART chunks into complete lines."""

    def __init__(self):
        self.pending = ""

    def lines(self, text: str) -> list[str]:
        lines = (self.pending + text).splitlines(keepends=True)
        self.pending = lines.pop() if lines and not lines[-1].endswith(("\r", "\n")) else ""
        return lines


def print_result(summary: dict, passed: str = RejectionObserver.passed) -> None:
    for step in summary["steps"]:
        print(f"[{step['seen_at']:8.3f}s] {step['name']}")
    print(f"[PASS] {passed}" if summary["success"] else f"[FAIL] {summary['failure']}")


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
    parser.add_argument("--timeout", type=float, default=1800.0)
    updates = parser.add_mutually_exclusive_group(required=True)
    updates.add_argument("--older-version", help="Version of the last update, which must not start")
    updates.add_argument("--rolled-back-version", help="Version of the two updates that do not work")
    parser.add_argument("--require-tls-version", choices=("TLSv1.2", "TLSv1.3"), default="")
    parser.add_argument("--raw-log", type=Path, required=True)
    parser.add_argument("--summary-json", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    observer = (RollbackObserver(args.rolled_back_version, args.require_tls_version) if args.rolled_back_version else
                RejectionObserver(args.older_version, args.require_tls_version))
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
        print_result(summary, observer.passed)
    return 0 if summary["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
