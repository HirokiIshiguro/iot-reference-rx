#!/usr/bin/env python3
"""Check on the UART that a board refuses a server whose certificate cannot be verified.

Run it on a board that already connects to AWS IoT Core. Only the settings of the CLI are changed; the firmware is not.

  hostname  The endpoint becomes an IPv4 address, which the certificate of the server does not name.
            TLS 1.2: an address of the same AWS IoT server, which sends its normal certificate.
            TLS 1.3: AWS IoT closes the connection of a client that does not name the server. This host then passes
            port 8883 on to Amazon S3 (--relay). S3 speaks TLS 1.3, and its certificate has the same root CA.
  root-ca   The root CA becomes a self-signed certificate made for this run.

Afterwards, also when a case failed, the endpoint and the root CA of the firmware are written back. The board must
then connect again, so it is left running with working settings.

--provisioned: the settings of the one --case are already on the board, whose application has no CLI (EK-RX671).
Only the reset and the UART are used, and nothing is written back.
"""
import argparse
import contextlib
import datetime
from pathlib import Path
import re
import socket
import sys
import threading
import time

import provision_rx72n as cli

CASES = {
    "hostname": re.compile(r"Server certificate verify flags=0x0*4:"),
    # With the TSIP client key the TSIP rejects the root CA itself; otherwise mbed TLS rejects the chain.
    "root-ca": re.compile(r"Server certificate verify flags=0x0*8:|Failed to RootCA certificate verification"),
}
CONNECTED = "TLS handshake successful"
RESTORE = "restore"
PORT = 8883                                                  # the firmware always connects to this port
RELAY_TARGET = ("s3.ap-northeast-1.amazonaws.com", 443)
ROOT_CERTIFICATES = Path(__file__).resolve().parents[1] / "Demos/include/iot_default_root_certificates.h"


def judge(line, case):
    """True: refused for the expected reason. False: connected. None: the line does not decide.

    RESTORE is the opposite: True when the board connects.
    """
    if CONNECTED in line:
        return case == RESTORE
    return True if case != RESTORE and CASES[case].search(line) else None


def other_root_ca():
    """Self-signed RSA-2048 CA that did not sign the certificate of the server. The TSIP takes RSA-2048 roots only."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "TLS rejection test CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                   .sign(key, hashes.SHA256()))
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def firmware_root_ca():
    """The root CA that the firmware uses when its data flash has none (Amazon Root CA 1)."""
    source = ROOT_CERTIFICATES.read_text(encoding="utf-8")
    literal = source.split("tlsATS1_ROOT_CERTIFICATE_PEM[] =", 1)[1].split(";", 1)[0]
    return "".join(re.findall(r'"([^"]*)"', literal)).replace("\\n", "\n")


def own_address():
    """IPv4 address of this host on the network of the boards. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((RELAY_TARGET[0], RELAY_TARGET[1]))
        return probe.getsockname()[0]


class Relay:
    """Passes every connection to PORT of this host on to RELAY_TARGET, byte by byte."""

    def __init__(self, port=PORT, target=RELAY_TARGET):
        self.target = target
        self.listener = socket.create_server(("", port))
        self.port = self.listener.getsockname()[1]

    def __enter__(self):
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.listener.close()

    def _accept(self):
        while True:
            try:
                board, address = self.listener.accept()
            except OSError:
                return
            print(f"relay: {address[0]} -> {self.target[0]}", flush=True)
            try:
                server = socket.create_connection(self.target, timeout=30)
            except OSError as error:
                print(f"relay: {error}", flush=True)
                board.close()
                continue
            server.settimeout(None)
            for source, sink in ((board, server), (server, board)):
                threading.Thread(target=self._copy, args=(source, sink), daemon=True).start()

    @staticmethod
    def _copy(source, sink):
        try:
            while data := source.recv(4096):
                sink.sendall(data)
        except OSError:
            pass
        for side in (source, sink):
            try:
                side.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def other_name(endpoint, relay=False):
    """The endpoint of the hostname case: an address that the certificate of the server does not name."""
    return own_address() if relay else socket.getaddrinfo(endpoint, PORT, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]


def configure(ser, case, endpoint, relay=False):
    """Write the settings of one case through the CLI and save them."""
    if case == "hostname":
        endpoint = other_name(endpoint, relay)
    if cli.send_command(ser, f"conf set endpoint {endpoint}", cli.DEFAULT_CHAR_DELAY, cli.DEFAULT_LINE_DELAY,
                        required_tokens=("OK",)) is None:
        return False
    root_ca = {"root-ca": (other_root_ca, "self-signed test CA"), RESTORE: (firmware_root_ca, "Amazon Root CA 1")}
    if case in root_ca:
        make, label = root_ca[case]
        if not cli.send_pem_content_command(ser, "rootca", make(), label, cli.DEFAULT_CHAR_DELAY,
                                            cli.DEFAULT_LINE_DELAY):
            return False
    ser.reset_input_buffer()
    cli.send_chars(ser, "conf commit", cli.DEFAULT_CHAR_DELAY)
    ser.write(b"\r\n")
    return cli.wait_for_response_tokens(ser, cli.DEFAULT_COMMIT_TIMEOUT, ("Configuration save",)) is not None


def observe(ser, case, timeout):
    """Read the UART until a line decides the case."""
    deadline = time.monotonic() + timeout
    buffer = ""
    while time.monotonic() < deadline:
        buffer += ser.read(ser.in_waiting or 1).decode("ascii", errors="replace")
        *lines, buffer = buffer.split("\n")
        for line in lines:
            print(cli.mask_sensitive_output(line.rstrip("\r")))
            result = judge(line, case)
            if result is not None:
                return result
    expected = "no connection" if case == RESTORE else "neither a refusal nor a connection"
    print(f"ERROR: {expected} within {timeout}s")
    return False


def run_case(ser, args, case):
    print(f"=== {case} ===")
    if not args.provisioned:
        if not cli.run_reset_command(args.reset_cmd, "Reset the board to enter the CLI..."):
            return False
        boot, _ = cli.wait_for_boot(ser, cli.DEFAULT_BOOT_WAIT,
                                    stop_tokens=cli.CLI_INVITE_MARKERS + cli.CLI_READY_MARKERS)
        if not cli.enter_cli_mode(ser, cli.DEFAULT_CHAR_DELAY, cli.DEFAULT_LINE_DELAY, cli.DEFAULT_CLI_TIMEOUT,
                                  cli.DEFAULT_CLI_RETRY_INTERVAL, initial_output=boot):
            return False
        if not configure(ser, case, args.endpoint, args.relay):
            return False
    ser.reset_input_buffer()
    if not cli.run_reset_command(args.reset_cmd, "Reset the board to connect with these settings..."):
        return False
    return observe(ser, case, args.timeout)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, default=cli.DEFAULT_BAUD)
    parser.add_argument("--endpoint", help="AWS IoT endpoint of the TLS version of the firmware")
    parser.add_argument("--provisioned", action="store_true", help="the board already has the settings of the one --case")
    parser.add_argument("--relay", action="store_true", help="hostname case for TLS 1.3: this host passes port 8883 on to S3")
    parser.add_argument("--reset-cmd", required=True, help="command that resets the board and starts the application")
    parser.add_argument("--timeout", type=float, default=180, help="seconds to wait for the result of a case")
    parser.add_argument("--case", choices=CASES, action="append", help="default: all cases")
    args = parser.parse_args()
    if args.provisioned and len(args.case or ()) != 1:
        parser.error("--provisioned needs exactly one --case")
    if not args.provisioned and not args.endpoint:
        parser.error("--endpoint is required without --provisioned")

    cli.reset_run_stats()
    failed = []
    with cli.serial.Serial(args.port, args.baud, timeout=1.0) as ser, Relay() if args.relay else contextlib.nullcontext():
        def run(case):
            passed = run_case(ser, args, case)
            print(f"[{'PASS' if passed else 'FAIL'}] {case}")
            if not passed:
                failed.append(case)

        try:
            for case in args.case or CASES:
                run(case)
        finally:
            if not args.provisioned:
                run(RESTORE)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
