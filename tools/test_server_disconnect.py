#!/usr/bin/env python3
"""Check on the UART that a board connects again, at growing intervals, after the server closed its connection.

Run it on a board that is connected to AWS IoT Core. The certificate of the board is made inactive in AWS IoT, which
then refuses every new connection, but keeps the present one for more than 10 minutes. So this host connects with the
client ID of the board and another certificate: the server closes the connection of the board. When the intervals have
grown, the certificate is made active again, and the board must connect without a reset. The firmware and its settings
are not changed.

The ID of the certificate stays in --record while the certificate is inactive, so the caller can undo it
(rxci_aws.activate_certificate) when this tool is stopped.
"""
import argparse
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import time

from test_mqtt_rx72n import BOOT_MARKERS, open_serial_port, tls_requirement_ok

# Demos/mqtt_agent/mqtt_agent_task.c: each wait is random, from 0 to a limit that doubles from BASE to LONGEST.
BASE_MS, LONGEST_MS = 500, 5000
GROWN_MS = 2000                 # only the fourth and later waits can be longer
RETRY = re.compile(r"Retrying connection in (\d+) ms")
CONNECTED = "Successfully connected to MQTT broker"
TLS = re.compile(r"TLS handshake successful: version\s+(\S+)")


def longest_wait(number):
    """The limit of the wait number 1, 2, ... after a connection was lost."""
    limit = BASE_MS
    for _ in range(number - 1):
        limit = limit * 2 if limit < LONGEST_MS // 2 else LONGEST_MS
    return limit


class RetryTrace:
    def __init__(self):
        self.waits = []
        self.tls_versions = []
        self.active = False         # the certificate is active again
        self.connected = True
        self.passed = False
        self.error = None

    @property
    def grown(self):
        return any(wait > GROWN_MS for wait in self.waits)

    def feed(self, line):
        if self.error or self.passed:
            return
        if any(marker in line for marker in BOOT_MARKERS):
            self.error = f"The board started again: {line}"
        elif tls := TLS.search(line):
            self.tls_versions.append(tls[1])
        elif retry := RETRY.search(line):
            self.connected = False
            self.waits.append(int(retry[1]))
            limit = longest_wait(len(self.waits))
            if self.waits[-1] > limit:
                self.error = f"Wait {len(self.waits)} is {self.waits[-1]} ms, longer than {limit} ms"
        elif CONNECTED in line:
            self.connected = True
            if self.active:
                self.passed = True
            else:
                self.waits.clear()  # a part of AWS IoT did not know yet that the certificate is inactive


def watch(ser, trace, seconds, done):
    """Feed the UART lines to the trace until done() or an error. Returns the seconds used, or None after the limit."""
    start, buffer = time.monotonic(), b""
    while time.monotonic() - start < seconds:
        buffer += ser.read(ser.in_waiting or 1)
        while b"\n" in buffer:
            raw, buffer = buffer.split(b"\n", 1)
            line = raw.decode("ascii", errors="replace").strip()
            if line:
                print(f"{time.monotonic() - start:6.1f} {line}", flush=True)
                trace.feed(line)
            if trace.error or done():
                return time.monotonic() - start
    return None


def connect_packet(client):
    """MQTT 3.1.1 CONNECT with a clean session and a keep-alive of 30 s."""
    name = client.encode("utf-8")
    body = b"\x00\x04MQTT\x04\x02\x00\x1e" + len(name).to_bytes(2, "big") + name
    length, rest = bytearray(), len(body)
    while True:
        rest, digit = divmod(rest, 128)
        length.append(digit | (0x80 if rest else 0))
        if not rest:
            return b"\x10" + bytes(length) + body


def take_over(server, client, certificate, key, attempts=10):
    """Connect once with the client ID of the board: the server closes the older connection with this ID."""
    context = ssl.create_default_context()
    context.load_cert_chain(certificate, key)
    for attempt in range(attempts):
        try:
            with socket.create_connection((server, 8883), timeout=10) as plain, \
                    context.wrap_socket(plain, server_hostname=server) as connection:
                connection.sendall(connect_packet(client))
                if connection.recv(4) == b"\x20\x02\x00\x00":
                    connection.sendall(b"\xe0\x00")
                    print("This host took over the client ID.", flush=True)
                    return
                reason = "the server did not accept the connection"
        except OSError as error:
            reason = error
        print(f"Attempt {attempt + 1}: {reason}", flush=True)
        time.sleep(3)           # a certificate made for this run is not known everywhere at once
    raise RuntimeError("This host could not connect with the client ID of the board.")


def watch_refusals(ser, trace, seconds, close):
    """Until the waits have grown. A part of AWS IoT can accept the certificate once more: then the server closes again."""
    end = time.monotonic() + seconds
    while not (trace.grown or trace.error) and time.monotonic() < end:
        close()
        trace.connected = False
        watch(ser, trace, end - time.monotonic(), lambda: trace.grown or trace.connected)
    return trace.grown


def check(ser, trace, iot, close, certificate, record, seconds):
    """Returns the reason of the failure, or an empty string."""
    record.write_text(certificate, encoding="ascii")
    iot.update_certificate(certificateId=certificate, newStatus="INACTIVE")
    print("The certificate is inactive.", flush=True)
    try:
        refused = watch_refusals(ser, trace, seconds, close)
    finally:
        trace.active = True
        iot.update_certificate(certificateId=certificate, newStatus="ACTIVE")
        record.unlink()
    print(f"The certificate is active. Waits before this: {trace.waits} ms", flush=True)
    if trace.error:
        return trace.error
    if not refused:
        return f"No wait longer than {GROWN_MS} ms within {seconds} s"
    connected = watch(ser, trace, seconds, lambda: trace.passed)
    if trace.error:
        return trace.error
    if connected is None:
        return f"No MQTT connection within {seconds} s after the certificate became active"
    print(f"The board connected again {connected:.1f} s after the certificate became active.", flush=True)
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, required=True)
    parser.add_argument("--certificate-id", required=True, help="ID of the certificate of the board in AWS IoT")
    parser.add_argument("--client-id-env", required=True, help="variable with the MQTT client ID of the board")
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--other-certificate", required=True, help="PEM file with an active certificate of another thing")
    parser.add_argument("--other-key", required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=300, help="seconds for the disconnection, and for the connection")
    parser.add_argument("--require-tls-version", required=True)
    args = parser.parse_args()
    import boto3

    trace = RetryTrace()
    ser = open_serial_port(args.port, args.baud)
    if ser is None:
        return 1
    try:
        ser.reset_input_buffer()
        failure = check(ser, trace, boto3.client("iot"), lambda: take_over(
            args.endpoint, os.environ[args.client_id_env], args.other_certificate, args.other_key),
            args.certificate_id, args.record, args.timeout)
    finally:
        ser.close()
    if not failure and not tls_requirement_ok(args.require_tls_version, trace.tls_versions):
        failure = f"TLS versions {trace.tls_versions}, expected {args.require_tls_version}"
    print(f"[FAIL] {failure}" if failure else "[PASS] The board connected again at growing intervals", flush=True)
    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(main())
