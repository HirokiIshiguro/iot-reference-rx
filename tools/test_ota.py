#!/usr/bin/env python3
"""
OTA observability and log classification helper for iot-reference-rx.

This script has two modes:
1. Live UART monitor mode for CK-RX65N hardware.
2. Offline log analysis mode for previously captured UART logs.

It records progress markers, classifies likely failure points, and can emit:
- raw UART log with wallclock and relative timestamps
- JSON summary for CI artifacts
"""

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Print every line at once in CI. A second stream on the same descriptor would close stdout when it is discarded.
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
    except Exception:
        pass

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None


RL78_G1C_VID_PID = "045B:8111"
# Seconds allowed for the external reset command. A caller whose rfp-cli first
# waits for a host-wide lock passes a longer --reset-timeout.
DEFAULT_RESET_TIMEOUT = 300.0
VERSION_RE = re.compile(r"Application version (\d+)\.(\d+)\.(\d+)")
TLS_VERSION_RE = re.compile(r"TLS handshake successful: version\s+(\S+)")
LOG_PREFIX_RE = re.compile(r"^(?:\[[^\]]+\])?\[\+([0-9]+(?:\.[0-9]+)?)s\]\s?(.*)$")


@dataclass(frozen=True)
class Marker:
    marker_id: str
    stage: str
    pattern: str
    required: bool
    capture_version: bool = False


@dataclass(frozen=True)
class ErrorPattern:
    error_id: str
    classification: str
    pattern: str
    stage: str


MARKERS = [
    Marker("bootloader", "boot", r"==== .*BootLoader", False),
    Marker(
        "rx_secure_boot",
        "boot",
        r"^RX secure boot program\s*$",
        False,
    ),
    Marker("app_version", "boot", r"Application version \d+\.\d+\.\d+", False, True),
    Marker("ota_task_started", "boot", r"Start OTA Update Task", False),
    Marker("request_job_document", "waiting_for_job", r"Request Job Document event Received", False),
    Marker("waiting_for_job", "waiting_for_job", r"Waiting for OTA job", False),
    Marker("job_received", "job_received", r"Received OTA Job\.", True),
    Marker("request_file_block", "download_started", r"Request File Block event Received", False),
    Marker("download_started", "download_started", r"Starting The Download\.", True),
    Marker("file_block_received", "downloading", r"Received File Block event Received", False),
    Marker("block_downloaded", "downloading", r"Downloaded block \d+ of \d+\.", True),
    Marker("close_file", "close_file", r"Close file event Received", False),
    Marker("activate_image", "activate_image", r"Activate Image event Received", False),
    Marker("ota_completed", "activate_image", r"OTA Completed successfully!", False),
    Marker(
        "software_reset",
        "reboot",
        r"^software reset(?: after install area erase)?\.\.\.\s*$",
        False,
    ),
    Marker("selfcheck_mode", "self_test", r"OTA image is in selfcheck mode\.", False),
    Marker("image_state_testing", "self_test", r"Testing\.", False),
    Marker("image_self_test_passed", "self_test", r"Image self-test passed!", False),
    Marker(
        "image_accepted",
        "accepted",
        r"New image has higher version than current image, accepted!",
        True,
    ),
    Marker("image_committed", "accepted", r"Accepted and committed final image\.", False),
    Marker("buffer_area_erased", "accepted", r"Successful to erase the buffer area", False),
]

STRICT_MARKER_IDS = (
    "job_received",
    "download_started",
    "block_downloaded",
    "close_file",
    "activate_image",
    "image_accepted",
)

ERROR_PATTERNS = [
    ErrorPattern("semaphore_create_failed", "resource_init_failed", r"Failed to create semaphore!", "boot"),
    ErrorPattern("mqtt_not_connected", "mqtt_not_connected", r"MQTT not connected, exiting!", "boot"),
    ErrorPattern(
        "thing_name_missing",
        "missing_thing_name",
        r"Thing name is not stored in Data Flash\.|Failed to get thing name!",
        "boot",
    ),
    ErrorPattern("job_doc_fetch_failed", "job_document_error", r"Failed to get job document!", "waiting_for_job"),
    ErrorPattern(
        "job_doc_invalid",
        "job_document_error",
        r"Failed to parse the job document!|The job document cannot be parsed or corrupted!",
        "job_received",
    ),
    ErrorPattern(
        "create_file_failed",
        "create_file_failed",
        r"otaPal_CreateFileForRx: failed!|Unable to create the OTA file",
        "job_received",
    ),
    ErrorPattern(
        "block_decode_failed",
        "download_data_error",
        r"File block decoding error|File ID mismatched|File block size mismatched",
        "downloading",
    ),
    ErrorPattern(
        "flash_write_failed",
        "flash_write_failed",
        r"Flash erase: NG|ota_flash_write_function: NG|Error R_FWUP_EraseArea\(\)",
        "downloading",
    ),
    ErrorPattern(
        "codesign_missing",
        "missing_codesigncert",
        r"No certificate stored in DF!",
        "close_file",
    ),
    ErrorPattern(
        "codesign_load_failed",
        "codesigncert_load_failed",
        r"Failed to store the certificate in dynamic memory",
        "close_file",
    ),
    ErrorPattern(
        "signature_failed",
        "signature_verification_failed",
        r"Failed to decode the image signature to DER format\.|signature verification failed|R_FWUP_VerifyImage returns error|Error ECDSASignature extraction",
        "close_file",
    ),
    ErrorPattern(
        "close_file_failed",
        "close_file_failed",
        r"OTA job failed at OtaAgentEventCloseFile",
        "close_file",
    ),
    ErrorPattern(
        "commit_state_invalid",
        "commit_state_invalid",
        r"Not in commit pending so can not mark image valid",
        "self_test",
    ),
    ErrorPattern("image_rejected", "image_rejected", r"Rejected image\.", "self_test"),
    ErrorPattern("image_aborted", "image_aborted", r"Aborted image\.", "self_test"),
    ErrorPattern(
        "rollback",
        "activate_or_boot_failed",
        r"The new image cannot be booted, rollback to old image",
        "activate_image",
    ),
    ErrorPattern(
        "self_test_failed",
        "self_test_failed",
        r"New image cannot pass self-test|self-test is failed",
        "self_test",
    ),
    ErrorPattern("version_invalid", "version_invalid", r"The image version is invalid", "self_test"),
    ErrorPattern("watchdog_reset", "watchdog_reset", r"Restarted by the watchdog", "self_test"),
    ErrorPattern("ota_failed", "ota_job_marked_failed", r"OTA is failed!", "self_test"),
    ErrorPattern("bootloader_error", "bootloader_error", r"error occurred\. please reset your board\.", "reboot"),
]

STAGE_ORDER = {
    "boot": 1,
    "waiting_for_job": 2,
    "job_received": 3,
    "download_started": 4,
    "downloading": 5,
    "close_file": 6,
    "activate_image": 7,
    "reboot": 8,
    "self_test": 9,
    "accepted": 10,
}


def list_renesas_ports():
    if serial is None:
        return []
    ports = []
    for port_info in serial.tools.list_ports.comports():
        if RL78_G1C_VID_PID in port_info.hwid.upper():
            ports.append((port_info.device, port_info.description, port_info.hwid))
    return ports


def open_serial_port(port, baud):
    if serial is None:
        print("ERROR: pyserial not installed. Run: pip install pyserial")
        return None
    try:
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.5,
        )
    except serial.SerialException as exc:
        print(f"ERROR: Cannot open {port}: {exc}")
        return None

    print(f"Serial port {port} opened @ {baud}bps")
    try:
        print(f"  DSR={ser.dsr}, CTS={ser.cts}, CD={ser.cd}, RI={ser.ri}")
    except (serial.SerialException, OSError):
        print("  (serial line status not available)")
    return ser


def wait_for_cli(ser, max_retries=10, interval=2.0):
    print(f"Waiting for CLI to become responsive (max {max_retries * interval:.0f}s)...")
    for attempt in range(max_retries):
        ser.reset_input_buffer()
        cmd = b"CLI\r\n" if attempt < 3 else b"\r\n"
        ser.write(cmd)
        time.sleep(0.5)
        if ser.in_waiting:
            data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
            print(f"  CLI responded on attempt {attempt + 1}: {data.strip()[:80]}")
            return True
        time.sleep(interval - 0.5)
        if ser.in_waiting:
            data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
            print(
                f"  Device output on attempt {attempt + 1} ({len(data)} bytes): "
                f"{data.strip()[:80]}"
            )
            return True
        print(f"  Attempt {attempt + 1}/{max_retries}: no response")
    print("  WARNING: CLI did not respond after all retries")
    return False


def reset_device_via_uart(ser):
    cli_ready = wait_for_cli(ser)
    if not cli_ready:
        print("Sending 'reset' anyway as last resort...")

    print("Sending UART 'reset' command...")
    ser.reset_input_buffer()
    for ch in "reset":
        ser.write(ch.encode("ascii"))
        time.sleep(0.002)
    ser.write(b"\r\n")
    time.sleep(2.0)
    if ser.in_waiting:
        resp = ser.read(ser.in_waiting).decode("ascii", errors="replace")
        print(f"  Reset response: {resp.strip()[:80]}")
    print("Waiting for device reboot (5s)...")
    time.sleep(5.0)
    return cli_ready


def reset_device_via_command(reset_cmd, timeout=DEFAULT_RESET_TIMEOUT):
    print(f"Running reset command: {reset_cmd}")
    try:
        result = subprocess.run(
            reset_cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        print(f"  ERROR: Reset command timed out ({timeout:g}s)")
        return False
    except Exception as exc:
        print(f"  ERROR: Reset command failed: {exc}")
        return False

    if result.stdout:
        for line in result.stdout.strip().splitlines():
            if line.strip():
                print(f"  [reset-cmd] {line}")
    if result.stderr:
        progress_re = re.compile(r"^\d+%\s*\[")
        for line in result.stderr.strip().splitlines():
            stripped = line.strip()
            if stripped and not progress_re.match(stripped):
                print(f"  [reset-cmd stderr] {stripped}")

    if result.returncode != 0:
        print(f"  WARNING: Reset command exited with code {result.returncode}")
        return False

    print("  Reset command completed successfully")
    return True


class OtaLogAnalyzer:
    def __init__(self, expected_version=None, require_tls_version=None):
        self.expected_version = expected_version
        self.require_tls_version = require_tls_version
        self.marker_state = {
            marker.marker_id: {
                "stage": marker.stage,
                "required": marker.required,
                "hits": 0,
                "first_seen_at": None,
                "first_seen_line_number": None,
                "first_line": None,
            }
            for marker in MARKERS
        }
        self.marker_events = {marker.marker_id: [] for marker in MARKERS}
        self.error_state = {}
        self.versions_seen = []
        self.version_events = []
        self.tls_versions_seen = []
        self.tls_events = []
        self.total_lines = 0
        self.last_progress_stage = None
        self.last_observed_at = 0.0

    def consume_line(self, line, elapsed):
        self.total_lines += 1
        stripped = line.rstrip("\r\n")
        self.last_observed_at = max(self.last_observed_at, elapsed)

        for marker in MARKERS:
            match = re.search(marker.pattern, stripped)
            if not match:
                continue
            state = self.marker_state[marker.marker_id]
            state["hits"] += 1
            event = {
                "seen_at": round(elapsed, 3),
                "line_number": self.total_lines,
                "line": stripped,
            }
            self.marker_events[marker.marker_id].append(event)
            if state["first_seen_at"] is None:
                state["first_seen_at"] = round(elapsed, 3)
                state["first_seen_line_number"] = self.total_lines
                state["first_line"] = stripped
            if marker.capture_version:
                version_match = VERSION_RE.search(stripped)
                if version_match:
                    version = ".".join(version_match.groups())
                    self.version_events.append(
                        {
                            "version": version,
                            "seen_at": round(elapsed, 3),
                            "line_number": self.total_lines,
                            "line": stripped,
                        }
                    )
                    if version not in self.versions_seen:
                        self.versions_seen.append(version)
            if self.last_progress_stage is None or STAGE_ORDER[marker.stage] >= STAGE_ORDER.get(self.last_progress_stage, 0):
                self.last_progress_stage = marker.stage

        tls_match = TLS_VERSION_RE.search(stripped)
        if tls_match:
            tls_version = tls_match.group(1)
            self.tls_events.append(
                {
                    "version": tls_version,
                    "seen_at": round(elapsed, 3),
                    "line_number": self.total_lines,
                    "line": stripped,
                }
            )
            if tls_version not in self.tls_versions_seen:
                self.tls_versions_seen.append(tls_version)

        for pattern in ERROR_PATTERNS:
            if not re.search(pattern.pattern, stripped):
                continue
            if pattern.error_id in self.error_state:
                continue
            self.error_state[pattern.error_id] = {
                "classification": pattern.classification,
                "stage": pattern.stage,
                "first_seen_at": round(elapsed, 3),
                "line": stripped,
            }

    def has_marker(self, marker_id):
        return self.marker_state[marker_id]["hits"] > 0

    def observed_reboot_into_new_image(self):
        if not self.marker_events["activate_image"]:
            return False
        activate_event = self.marker_events["activate_image"][0]
        activate_line = activate_event["line_number"]

        if self._first_reboot_boundary_after(activate_line) is not None:
            return True

        if any(
            self._first_event_after(self.marker_events[marker_id], activate_line)
            is not None
            for marker_id in (
                "selfcheck_mode",
                "image_self_test_passed",
                "image_committed",
            )
        ):
            return True

        if self._first_event_after(
            self.marker_events["bootloader"], activate_line
        ) is not None:
            return True

        if self.expected_version:
            return self._first_event_after(
                self.version_events,
                activate_line,
                lambda event: event["version"] == self.expected_version,
            ) is not None

        baseline_version = self.version_events[0]["version"] if self.version_events else None
        return any(
            event["line_number"] > activate_line
            and event["version"] != baseline_version
            for event in self.version_events
        )

    def first_error(self):
        if not self.error_state:
            return None
        return min(self.error_state.values(), key=lambda item: item["first_seen_at"])

    def tls_requirement_ok(self):
        if not self.require_tls_version:
            return True
        return bool(self.tls_versions_seen) and all(
            version == self.require_tls_version for version in self.tls_versions_seen
        )

    @staticmethod
    def _first_event_after(events, line_number, predicate=None):
        for event in events:
            if event["line_number"] <= line_number:
                continue
            if predicate is None or predicate(event):
                return event
        return None

    def _ordered_optional_early_markers(self, baseline_line, block_line):
        """Validate captured early banners without requiring their presence."""
        job_event = None
        if self.marker_events["job_received"]:
            job_event = self._first_event_after(
                self.marker_events["job_received"],
                baseline_line,
            )
            if job_event is None or job_event["line_number"] >= block_line:
                return None

        download_event = None
        if self.marker_events["download_started"]:
            download_event = self._first_event_after(
                self.marker_events["download_started"],
                job_event["line_number"] if job_event else baseline_line,
            )
            if download_event is None or download_event["line_number"] >= block_line:
                return None

        return {
            "job_received": job_event,
            "download_started": download_event,
        }

    def _first_reboot_boundary_after(self, line_number):
        """Return the first recognized reboot boundary after ``line_number``.

        RX targets emit this secure-boot banner both before an OTA starts and after
        bank activation.  A first-hit lookup would therefore select stale
        pre-OTA evidence.  Merge all explicit reset and RX secure-boot
        events by line order, then select only an event after activation.
        """
        boundary_events = []
        for marker_id in ("software_reset", "rx_secure_boot"):
            boundary_events.extend(
                {**event, "marker_id": marker_id}
                for event in self.marker_events[marker_id]
            )
        boundary_events.sort(key=lambda event: event["line_number"])
        return self._first_event_after(boundary_events, line_number)

    def ordered_candidate_acceptance_chain(self):
        """Return strong ordered proof when verbose transition markers are lost.

        A candidate version line is only accepted as an implicit reboot boundary
        when it follows a different baseline version and ordered job/download
        progress, and is itself followed by image acceptance and OTA Job success.
        This deliberately does not accept a generic completion line on its own.
        """
        if not self.expected_version:
            return None

        for baseline_event in self.version_events:
            if baseline_event["version"] == self.expected_version:
                continue

            job_event = self._first_event_after(
                self.marker_events["job_received"],
                baseline_event["line_number"],
            )
            if job_event is None:
                continue
            download_event = self._first_event_after(
                self.marker_events["download_started"],
                job_event["line_number"],
            )
            if download_event is None:
                continue
            block_event = self._first_event_after(
                self.marker_events["block_downloaded"],
                download_event["line_number"],
            )
            if block_event is None:
                continue
            candidate_event = self._first_event_after(
                self.version_events,
                block_event["line_number"],
                lambda event: event["version"] == self.expected_version,
            )
            if candidate_event is None:
                continue
            accepted_event = self._first_event_after(
                self.marker_events["image_accepted"],
                candidate_event["line_number"],
            )
            if accepted_event is None:
                continue
            completed_event = self._first_event_after(
                self.marker_events["ota_completed"],
                accepted_event["line_number"],
            )
            if completed_event is None:
                continue

            return {
                "baseline_version": baseline_event,
                "job_received": job_event,
                "download_started": download_event,
                "block_downloaded": block_event,
                "candidate_version": candidate_event,
                "image_accepted": accepted_event,
                "ota_completed": completed_event,
            }

        return None

    def ordered_candidate_acceptance_proof_ok(self):
        return self.ordered_candidate_acceptance_chain() is not None

    def ordered_post_download_lifecycle_chain(self):
        """Return fail-closed proof when early OTA banners are not captured.

        A UART capture gap can lose the job-received and download-started
        banners even though later OTA lifecycle events remain visible.  Do not
        infer those events from a generic completion message.  Instead require
        a different baseline version followed, in strict line order, by a file
        block, close, activation, a recognized reboot boundary, the expected
        candidate version, image acceptance, and OTA completion.  A reboot
        boundary is either an explicit software-reset line or an RX secure-
        boot banner observed after activation.
        """
        if not self.expected_version:
            return None

        for baseline_event in self.version_events:
            if baseline_event["version"] == self.expected_version:
                continue

            block_event = self._first_event_after(
                self.marker_events["block_downloaded"],
                baseline_event["line_number"],
            )
            if block_event is None:
                continue
            early_events = self._ordered_optional_early_markers(
                baseline_event["line_number"],
                block_event["line_number"],
            )
            if early_events is None:
                continue
            close_event = self._first_event_after(
                self.marker_events["close_file"],
                block_event["line_number"],
            )
            if close_event is None:
                continue
            activate_event = self._first_event_after(
                self.marker_events["activate_image"],
                close_event["line_number"],
            )
            if activate_event is None:
                continue
            reboot_boundary = self._first_reboot_boundary_after(
                activate_event["line_number"]
            )
            if reboot_boundary is None:
                continue
            candidate_event = self._first_event_after(
                self.version_events,
                reboot_boundary["line_number"],
                lambda event: event["version"] == self.expected_version,
            )
            if candidate_event is None:
                continue
            accepted_event = self._first_event_after(
                self.marker_events["image_accepted"],
                candidate_event["line_number"],
            )
            if accepted_event is None:
                continue
            completed_event = self._first_event_after(
                self.marker_events["ota_completed"],
                accepted_event["line_number"],
            )
            if completed_event is None:
                continue

            chain = {
                "baseline_version": baseline_event,
                "block_downloaded": block_event,
                "close_file": close_event,
                "activate_image": activate_event,
                "reboot_boundary": reboot_boundary,
                "candidate_version": candidate_event,
                "image_accepted": accepted_event,
                "ota_completed": completed_event,
            }
            chain.update(early_events)
            return chain

        return None

    def ordered_post_download_lifecycle_proof_ok(self):
        return self.ordered_post_download_lifecycle_chain() is not None

    def strict_marker_chain(self):
        """Return the ordered strict-path evidence chain, if complete."""
        for job_event in self.marker_events["job_received"]:
            download_event = self._first_event_after(
                self.marker_events["download_started"],
                job_event["line_number"],
            )
            if download_event is None:
                continue
            block_event = self._first_event_after(
                self.marker_events["block_downloaded"],
                download_event["line_number"],
            )
            if block_event is None:
                continue
            close_event = self._first_event_after(
                self.marker_events["close_file"],
                block_event["line_number"],
            )
            if close_event is None:
                continue
            activate_event = self._first_event_after(
                self.marker_events["activate_image"],
                close_event["line_number"],
            )
            if activate_event is None:
                continue

            candidate_events = [
                event
                for event in self.version_events
                if event["line_number"] > activate_event["line_number"]
                and (
                    not self.expected_version
                    or event["version"] == self.expected_version
                )
            ]
            for candidate_event in candidate_events:
                baseline_event = None
                if not self.expected_version:
                    baseline_event = next(
                        (
                            event
                            for event in self.version_events
                            if event["line_number"] < job_event["line_number"]
                            and event["version"] != candidate_event["version"]
                        ),
                        None,
                    )
                    if baseline_event is None:
                        continue

                accepted_event = self._first_event_after(
                    self.marker_events["image_accepted"],
                    candidate_event["line_number"],
                )
                if accepted_event is None:
                    continue

                return {
                    "baseline_version": baseline_event,
                    "job_received": job_event,
                    "download_started": download_event,
                    "block_downloaded": block_event,
                    "close_file": close_event,
                    "activate_image": activate_event,
                    "candidate_version": candidate_event,
                    "image_accepted": accepted_event,
                }

        return None

    def strict_marker_proof_ok(self):
        return self.strict_marker_chain() is not None

    def post_reboot_completion_chain(self):
        """Return strong end-to-end proof when verbose close/activate lines are lost.

        RX72N can emit enough always-on multi-TLS traffic that individual verbose
        OTA callback lines are not captured.  This alternate proof still requires
        download progress and an ordered transition from a different baseline
        version through the OTA software reset into the expected version, followed
        by the post-reboot completion message.
        """
        if not self.expected_version:
            return None

        for baseline_event in self.version_events:
            if baseline_event["version"] == self.expected_version:
                continue
            job_event = self._first_event_after(
                self.marker_events["job_received"],
                baseline_event["line_number"],
            )
            if job_event is None:
                continue
            download_event = self._first_event_after(
                self.marker_events["download_started"],
                job_event["line_number"],
            )
            if download_event is None:
                continue
            block_event = self._first_event_after(
                self.marker_events["block_downloaded"],
                download_event["line_number"],
            )
            if block_event is None:
                continue
            reset_event = self._first_event_after(
                self.marker_events["software_reset"],
                block_event["line_number"],
            )
            if reset_event is None:
                continue
            candidate_event = self._first_event_after(
                self.version_events,
                reset_event["line_number"],
                lambda event: event["version"] == self.expected_version,
            )
            if candidate_event is None:
                continue
            completed_event = self._first_event_after(
                self.marker_events["ota_completed"],
                candidate_event["line_number"],
            )
            if completed_event is None:
                continue

            return {
                "baseline_version": baseline_event,
                "job_received": job_event,
                "download_started": download_event,
                "block_downloaded": block_event,
                "software_reset": reset_event,
                "candidate_version": candidate_event,
                "ota_completed": completed_event,
            }

        return None

    def post_reboot_completion_proof_ok(self):
        return self.post_reboot_completion_chain() is not None

    def success_proof(self):
        if self.first_error() is not None or not self.tls_requirement_ok():
            return None
        if self.strict_marker_proof_ok():
            return "strict_markers"
        if self.post_reboot_completion_proof_ok():
            return "post_reboot_version_and_completion"
        if self.ordered_candidate_acceptance_proof_ok():
            return "ordered_candidate_acceptance_and_completion"
        if self.ordered_post_download_lifecycle_proof_ok():
            return "ordered_post_download_lifecycle"
        return None

    def is_success(self):
        return self.success_proof() is not None

    def classify_timeout(self, total_bytes):
        if total_bytes == 0 or self.total_lines == 0:
            return "no_uart_output"
        download_evidence_seen = any(
            self.has_marker(marker_id)
            for marker_id in (
                "request_file_block",
                "download_started",
                "file_block_received",
                "block_downloaded",
            )
        )
        if not self.has_marker("job_received") and not download_evidence_seen:
            return "waiting_for_ota_job"
        if not self.has_marker("block_downloaded"):
            return "download_not_started"
        if not self.has_marker("close_file"):
            return "download_incomplete"
        if not self.has_marker("activate_image"):
            return "close_or_signature_phase"
        if not self.observed_reboot_into_new_image():
            return "reboot_or_selfcheck_missing"
        if not self.has_marker("image_accepted"):
            return "acceptance_not_observed"
        if self.expected_version and self.expected_version not in self.versions_seen:
            return "expected_version_not_observed"
        if not self.expected_version and len(self.versions_seen) < 2:
            return "new_version_not_observed"
        if not self.tls_requirement_ok():
            return "required_tls_version_not_observed"
        if (
            self.has_marker("block_downloaded")
            and (
                not self.has_marker("job_received")
                or not self.has_marker("download_started")
            )
        ):
            return "incomplete_ordered_lifecycle_proof"
        return "timeout_after_unknown_stage"

    def build_summary(self, total_bytes, elapsed, success):
        error = self.first_error()
        if error is not None:
            classification = error["classification"]
        elif success:
            classification = "success"
        else:
            classification = self.classify_timeout(total_bytes)

        duration_seconds = round(max(elapsed, self.last_observed_at), 3)
        legacy_required_markers_missing = [
            marker.marker_id
            for marker in MARKERS
            if marker.required and self.marker_state[marker.marker_id]["hits"] == 0
        ]
        strict_markers_missing = [
            marker_id
            for marker_id in STRICT_MARKER_IDS
            if not self.has_marker(marker_id)
        ]
        success_proof = self.success_proof() if success else None
        lifecycle_chain = (
            self.ordered_post_download_lifecycle_chain()
            if success_proof == "ordered_post_download_lifecycle"
            else None
        )
        boundary_event = (
            lifecycle_chain["reboot_boundary"] if lifecycle_chain else None
        )
        reboot_boundary = (
            {
                "marker_id": boundary_event["marker_id"],
                "line_number": boundary_event["line_number"],
                "seen_at": boundary_event["seen_at"],
            }
            if boundary_event
            else None
        )
        return {
            "success": success,
            "classification": classification,
            "success_proof": success_proof,
            "reboot_boundary": reboot_boundary,
            "last_progress_stage": self.last_progress_stage,
            "expected_version": self.expected_version,
            "versions_seen": self.versions_seen,
            "version_events": self.version_events,
            "require_tls_version": self.require_tls_version,
            "tls_versions_seen": self.tls_versions_seen,
            "tls_version_ok": self.tls_requirement_ok(),
            "tls_events": self.tls_events,
            "total_lines": self.total_lines,
            "total_bytes": total_bytes,
            "duration_seconds": duration_seconds,
            "last_observed_at": round(self.last_observed_at, 3),
            # Preserve this established field as an observation of missing
            # legacy required markers, including on alternate-proof success.
            "required_markers_missing": legacy_required_markers_missing,
            "strict_markers_missing": strict_markers_missing,
            "first_error": error,
            "markers": self.marker_state,
            "errors": self.error_state,
        }


def ensure_parent(path_str):
    if not path_str:
        return None
    path = Path(path_str)
    if path.parent != Path("."):
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def append_timestamped_log(log_file, elapsed, text, force_newline=False):
    if log_file is None:
        return
    if text == "":
        return
    now = datetime.now(timezone.utc).isoformat()
    if force_newline and not text.endswith(("\n", "\r")):
        text = text + "\n"
    with log_file.open("a", encoding="utf-8") as handle:
        prefix = f"[{now}][+{elapsed:07.3f}s] "
        handle.write(prefix + text)


def parse_logged_line(line):
    match = LOG_PREFIX_RE.match(line.rstrip("\r\n"))
    if not match:
        return 0.0, line
    return float(match.group(1)), match.group(2)


def analyze_log_file(path, expected_version=None, require_tls_version=None):
    analyzer = OtaLogAnalyzer(expected_version=expected_version, require_tls_version=require_tls_version)
    total_bytes = 0
    elapsed = 0.0
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            total_bytes += len(line.encode("utf-8", errors="replace"))
            elapsed, payload = parse_logged_line(line)
            analyzer.consume_line(payload, elapsed)
    summary = analyzer.build_summary(
        total_bytes=total_bytes,
        elapsed=elapsed,
        success=analyzer.is_success(),
    )
    return analyzer, summary


def monitor_uart(port, baud, timeout, expected_version=None, reset_cmd=None,
                 skip_reset=False, reset_after_open=False, raw_log_path=None, require_tls_version=None,
                 reset_timeout=DEFAULT_RESET_TIMEOUT):
    analyzer = OtaLogAnalyzer(expected_version=expected_version, require_tls_version=require_tls_version)
    total_bytes = 0
    raw_log_file = ensure_parent(raw_log_path)

    if reset_cmd and not reset_after_open:
        if not reset_device_via_command(reset_cmd, reset_timeout):
            print("WARNING: Reset command failed, continuing to monitor anyway...")
        print("Waiting 5s for USB-Serial bridge recovery...")
        time.sleep(5.0)

    ser = open_serial_port(port, baud)
    if ser is None:
        summary = analyzer.build_summary(total_bytes=0, elapsed=0.0, success=False)
        summary["classification"] = "cannot_open_uart"
        return summary

    if reset_cmd and reset_after_open:
        print("Issuing external reset while keeping UART open...")
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        if not reset_device_via_command(reset_cmd, reset_timeout):
            print("WARNING: Reset command failed, continuing to monitor anyway...")

    if skip_reset:
        print("Skipping device reset")
    else:
        if reset_cmd:
            print("Device already booted after external reset command.")
            print("Sending UART 'reset' to reboot and capture full output...")
        cli_ready = reset_device_via_uart(ser)
        if not cli_ready and reset_cmd:
            print("Reopening serial port (recovery attempt)...")
            ser.close()
            time.sleep(2.0)
            ser = open_serial_port(port, baud)
            if ser is None:
                summary = analyzer.build_summary(total_bytes=0, elapsed=0.0, success=False)
                summary["classification"] = "cannot_reopen_uart"
                return summary
            reset_device_via_uart(ser)

    print(f"Monitoring OTA UART ({port} @ {baud}bps, timeout={timeout}s)")
    print("=" * 60)
    start = time.time()
    last_progress_print = start
    failure_detected_at = None
    partial_line = ""

    try:
        while time.time() - start < timeout:
            if ser.in_waiting:
                try:
                    data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
                except serial.SerialException:
                    print("ERROR: Serial port read failed")
                    break

                total_bytes += len(data)
                elapsed = time.time() - start
                full_text = partial_line + data
                lines = full_text.splitlines(True)
                if lines and not lines[-1].endswith(("\n", "\r")):
                    partial_line = lines.pop()
                else:
                    partial_line = ""

                for line in lines:
                    append_timestamped_log(raw_log_file, elapsed, line)
                    sys.stdout.write(f"[+{elapsed:07.3f}s] {line}")
                    analyzer.consume_line(line, elapsed)
                sys.stdout.flush()

                if failure_detected_at is None and analyzer.first_error() is not None:
                    failure_detected_at = time.time()
                    error = analyzer.first_error()
                    print(
                        f"\n>>> [ERROR DETECTED] {error['classification']} "
                        f"at +{error['first_seen_at']:.3f}s <<<"
                    )

                if analyzer.is_success():
                    print("\nAll required OTA markers found.")
                    time.sleep(2.0)
                    break

                if failure_detected_at is not None and (time.time() - failure_detected_at) >= 3.0:
                    break
            else:
                now = time.time()
                if now - last_progress_print >= 15:
                    elapsed = now - start
                    print(
                        f"  [WAITING] {elapsed:.0f}s elapsed, "
                        f"{total_bytes} bytes received, "
                        f"last_stage={analyzer.last_progress_stage}"
                    )
                    last_progress_print = now
            time.sleep(0.1)
    finally:
        ser.close()

    if partial_line:
        elapsed = time.time() - start
        append_timestamped_log(raw_log_file, elapsed, partial_line, force_newline=True)
        sys.stdout.write(f"[+{elapsed:07.3f}s] {partial_line}\n")
        analyzer.consume_line(partial_line, elapsed)
        sys.stdout.flush()

    elapsed = time.time() - start
    print("=" * 60)
    print(f"Monitoring completed in {elapsed:.1f}s")
    print(f"Total UART bytes received: {total_bytes}")

    return analyzer.build_summary(total_bytes=total_bytes, elapsed=elapsed, success=analyzer.is_success())


def write_summary(summary_path, summary):
    if not summary_path:
        return
    path = ensure_parent(summary_path)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=True)
        handle.write("\n")


def print_summary(summary):
    print("\n--- OTA Summary ---")
    print(f"Success:        {summary['success']}")
    print(f"Classification: {summary['classification']}")
    print(f"Success proof:  {summary['success_proof'] or '(none)'}")
    print(f"Last stage:     {summary['last_progress_stage']}")
    print(f"Versions seen:  {', '.join(summary['versions_seen']) or '(none)'}")
    print(f"TLS versions:   {', '.join(summary['tls_versions_seen']) or '(none)'}")
    if summary["require_tls_version"]:
        status = "PASS" if summary["tls_version_ok"] else "FAIL"
        print(f"TLS required:   {summary['require_tls_version']} ({status})")
    print(f"Total bytes:    {summary['total_bytes']}")
    print(f"Duration:       {summary['duration_seconds']}s")
    if summary["required_markers_missing"]:
        print(f"Missing req.:   {', '.join(summary['required_markers_missing'])}")
    if summary["strict_markers_missing"]:
        print(f"Missing strict: {', '.join(summary['strict_markers_missing'])}")

    print("\nMarkers:")
    for marker in MARKERS:
        state = summary["markers"][marker.marker_id]
        status = "HIT" if state["hits"] else "MISS"
        required = " required" if marker.required else ""
        print(f"  - {marker.marker_id}: {status}{required}")
        if state["first_seen_at"] is not None:
            print(f"    first_seen_at=+{state['first_seen_at']:.3f}s")

    if summary["errors"]:
        print("\nErrors:")
        for error_id, state in summary["errors"].items():
            print(
                f"  - {error_id}: {state['classification']} "
                f"(stage={state['stage']}, +{state['first_seen_at']:.3f}s)"
            )


def main():
    parser = argparse.ArgumentParser(description="Analyze or monitor OTA progress for CK-RX65N")
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--input-log", help="Analyze an existing UART log file")
    source_group.add_argument("--port", help="Serial port (for live UART monitor, e.g. COM6)")

    parser.add_argument("--baud", type=int, default=115200, help="Baud rate for live UART mode")
    parser.add_argument("--timeout", type=int, default=420, help="Total live monitoring timeout in seconds")
    parser.add_argument(
        "--reset-cmd",
        default=None,
        help="External reset/recovery command; runs before opening UART unless --reset-after-open is set",
    )
    parser.add_argument("--reset-after-open", action="store_true",
                        help="Open UART first, then execute --reset-cmd before monitoring")
    parser.add_argument("--reset-timeout", type=float, default=DEFAULT_RESET_TIMEOUT,
                        help=f"Seconds allowed for --reset-cmd (default: {DEFAULT_RESET_TIMEOUT:g})")
    parser.add_argument("--no-reset", action="store_true", help="Skip UART reset in live mode")
    parser.add_argument(
        "--expected-version",
        default=None,
        help="Expected post-OTA version (e.g. 0.9.3). If omitted, two distinct versions are required.",
    )
    parser.add_argument("--require-tls-version", default=None, help="Require all observed TLS handshakes to use this version")
    parser.add_argument("--raw-log", default=None, help="Write timestamped UART log to this path")
    parser.add_argument("--summary-json", default=None, help="Write JSON summary to this path")
    args = parser.parse_args()
    if args.reset_timeout <= 0:
        parser.error("--reset-timeout must be positive")

    print("=" * 60)
    print("iot-reference-rx OTA Observability Helper")
    print("=" * 60)
    if args.input_log:
        print(f"Mode:        offline analysis")
        print(f"Input log:   {args.input_log}")
    else:
        print(f"Mode:        live UART monitor")
        print(f"Port:        {args.port}")
        print(f"Baud:        {args.baud}")
        print(f"Timeout:     {args.timeout}s")
        if args.reset_cmd and args.reset_after_open and args.no_reset:
            print("Reset:       external command after UART open; UART 'reset' skipped")
        elif args.reset_cmd and args.no_reset:
            print("Reset:       external command only (UART 'reset' skipped)")
        elif args.reset_cmd and args.reset_after_open:
            print("Reset:       external command after UART open + UART 'reset'")
        elif args.reset_cmd:
            print("Reset:       external command + UART 'reset'")
        elif args.no_reset:
            print("Reset:       disabled (--no-reset)")
        else:
            print("Reset:       UART 'reset' command")

        rl78_ports = list_renesas_ports()
        if rl78_ports:
            print("\nRenesas RL78/G1C ports detected:")
            for port, desc, hwid in rl78_ports:
                primary = " <-- primary" if port == args.port else ""
                print(f"  {port}: {desc}{primary}")
                print(f"       {hwid}")
        else:
            print("\nWARNING: No Renesas RL78/G1C ports detected!")

    print(f"Expected ver:{args.expected_version or '(auto detect)'}")
    print(f"Required TLS:{args.require_tls_version or '(not enforced)'}")
    print(f"Raw log:     {args.raw_log or '(disabled)'}")
    print(f"Summary:     {args.summary_json or '(disabled)'}")
    print("=" * 60)

    if args.port and serial is None:
        print("ERROR: pyserial not installed. Run: pip install pyserial")
        return 1

    if args.input_log:
        _, summary = analyze_log_file(
            args.input_log,
            expected_version=args.expected_version,
            require_tls_version=args.require_tls_version,
        )
    else:
        summary = monitor_uart(
            port=args.port,
            baud=args.baud,
            timeout=args.timeout,
            expected_version=args.expected_version,
            reset_cmd=args.reset_cmd,
            skip_reset=args.no_reset,
            reset_after_open=args.reset_after_open,
            raw_log_path=args.raw_log,
            require_tls_version=args.require_tls_version,
            reset_timeout=args.reset_timeout,
        )

    write_summary(args.summary_json, summary)
    print_summary(summary)

    if summary["success"]:
        print("\nOTA OBSERVATION PASSED")
        return 0

    print("\nOTA OBSERVATION FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
