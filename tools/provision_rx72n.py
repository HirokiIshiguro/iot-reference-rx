#!/usr/bin/env python3
"""
Provision phase8b credentials to RX72N Envision Kit over the short-lived CLI.

This is the RX72N-specific variant of the iot-reference-rx provisioning flow.
The phase8b firmware exposes the FreeRTOS CLI for roughly 10 seconds after boot,
so CI sometimes needs to open the UART first and then reset the device to catch
the short-lived CLI window.
"""

import argparse
import json
import os
import subprocess
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True, errors="backslashreplace")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "provisioning"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "test_scripts"))

try:
    import serial
except ImportError:
    print("ERROR: pyserial not installed. Run: pip install pyserial")
    sys.exit(1)

from provisioning.security import mask_sensitive_output
from device_config_loader import load_device_config, get_cert_env_var_name, get_key_env_var_name


# phase8b app の短時間 CLI は SCI7 / CN6 のログ UART と共用される。
DEFAULT_PORT = os.environ.get("RX72N_LOG_PORT", os.environ.get("UART_PORT", "COM7"))
DEFAULT_BAUD = int(os.environ.get("UART_BAUD_RATE", "921600"))
DEFAULT_CHAR_DELAY = 0.002
DEFAULT_LINE_DELAY = 0.5
DEFAULT_RESPONSE_TIMEOUT = 10.0
RC_FAILED_AFTER_FORMAT = 2
# When a PEM command gets neither OK nor Error, the CLI input line is aborted and the same
# PEM is sent again (no reset, so what format wrote stays). At most this many times.
DEFAULT_PEM_RETRIES = 2
DEFAULT_PROMPT_TIMEOUT = 3.0
# Upper bound for waiting until the echo of what was just sent has all arrived.
ECHO_DRAIN_LIMIT = 0.2
DEFAULT_BOOT_WAIT = 3.0
DEFAULT_CLI_TIMEOUT = 15.0
DEFAULT_CLI_RETRY_INTERVAL = 1.0
DEFAULT_COMMIT_TIMEOUT = 15.0
DEFAULT_SHADOW_BAUD = int(os.environ.get("COMMAND_BAUD_RATE", "115200"))
DEFAULT_ATTEMPTS = 1
CLI_READY_MARKERS = ("Going to FreeRTOS-CLI",)
CLI_INVITE_MARKERS = (
    "Press CLI and enter to switch to CLI mode",
    "FreeRTOS command server.",
)
APP_START_MARKERS = CLI_READY_MARKERS + CLI_INVITE_MARKERS + (
    "IP Address:",
    "Creating a TLS connection",
    "A clean MQTT connection is established.",
)
BOOTLOADER_JUMP_MARKER = "jump to user program"
BOOTLOADER_MARKERS = (
    "send image(*.rsu) via UART.",
    "send \"userprog.rsu\" via UART.",
    "error occurred. please reset your board.",
)


def send_chars(ser, text, char_delay):
    for ch in text:
        ser.write(ch.encode("ascii"))
        time.sleep(char_delay)


def wait_for_command_result(ser, timeout, success_tokens, error_tokens=("Error",)):
    """Read until a success or error token arrives (or timeout); return (text, seconds waited)."""
    start = time.monotonic()
    collected = ""
    while True:
        waiting = ser.in_waiting
        if waiting:
            collected += ser.read(waiting).decode("ascii", errors="replace")
            if any(token in collected for token in (*success_tokens, *error_tokens)):
                break
        if time.monotonic() - start >= timeout:
            break
        time.sleep(0.02)
    return collected, time.monotonic() - start


def report_after_another_line_end(ser):
    """Show what the board does with one more line end after a command without an answer.

    A board that missed the line end runs the command only now. A board that stopped shows nothing.
    """
    ser.write(b"\r\n")
    text, _ = wait_for_command_result(ser, DEFAULT_PROMPT_TIMEOUT, (">",), error_tokens=())
    print(f"  After another line end: {mask_sensitive_output(text.strip()) or 'nothing received'}")


def send_command(ser, command, char_delay, line_delay, expect_ok=True, required_tokens=None,
                 response_timeout=DEFAULT_RESPONSE_TIMEOUT):
    ser.reset_input_buffer()
    send_chars(ser, command, char_delay)
    ser.write(b"\r\n")
    if required_tokens:
        response, waited = wait_for_command_result(ser, response_timeout, required_tokens)
    else:
        time.sleep(line_delay)
        response = ser.read(ser.in_waiting or 1024).decode("ascii", errors="replace")
        waited = line_delay

    if expect_ok and "Error" in response:
        print(f"  ERROR in response: {mask_sensitive_output(response.strip())}")
        return None

    if required_tokens and not any(token in response for token in required_tokens):
        print(f"  ERROR: expected one of {required_tokens} within {waited:.1f}s, "
              f"got: {mask_sensitive_output(response.strip()) or 'No response'}")
        report_after_another_line_end(ser)
        return None

    return response


RUN_STATS = {}


def reset_run_stats():
    RUN_STATS.clear()
    RUN_STATS.update({"pem_commands": 0, "pem_retries": 0, "pem_retried_keys": [],
                      "pem_echo_mismatches": 0, "pem_failed_keys": []})


reset_run_stats()


def write_summary(path):
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(RUN_STATS, f, indent=2, sort_keys=True)
        f.write("\n")


def send_chars_counting_echo(ser, text, char_delay):
    """Send text one character at a time; return how many bytes came back meanwhile."""
    echoed = 0
    for ch in text:
        ser.write(ch.encode("ascii"))
        time.sleep(char_delay)
        waiting = ser.in_waiting
        if waiting:
            echoed += len(ser.read(waiting))
    return echoed


def drain_echo(ser, echoed, expected, limit=ECHO_DRAIN_LIMIT):
    """Count the echo still in flight; returns as soon as `expected` bytes have arrived."""
    deadline = time.monotonic() + limit
    while echoed < expected and time.monotonic() < deadline:
        waiting = ser.in_waiting
        if waiting:
            echoed += len(ser.read(waiting))
            continue
        time.sleep(0.005)
    return echoed


def recover_cli_prompt(ser, timeout):
    """Terminate whatever is in the board's input line and confirm that the prompt comes back."""
    ser.reset_input_buffer()
    ser.write(b"\r\n")
    text, _ = wait_for_command_result(ser, timeout, (">",), error_tokens=())
    return ">" in text


def send_pem_command(ser, key_name, pem_path, char_delay, line_delay, response_timeout=DEFAULT_RESPONSE_TIMEOUT,
                     retries=DEFAULT_PEM_RETRIES):
    with open(pem_path, "r", encoding="utf-8") as f:
        pem_content = f.read()

    return send_pem_content_command(ser, key_name, pem_content, pem_path, char_delay, line_delay,
                                    response_timeout, retries)


def send_pem_content_command(ser, key_name, pem_content, source_label, char_delay, line_delay,
                             response_timeout=DEFAULT_RESPONSE_TIMEOUT, retries=DEFAULT_PEM_RETRIES,
                             prompt_timeout=DEFAULT_PROMPT_TIMEOUT):
    pem_content = pem_content.replace("\r\n", "\n").replace("\r", "\n").strip()
    head = f"conf set {key_name} "
    total_len = len(head) + len(pem_content)
    if total_len > 4090:
        print(f"  WARNING: Command length ({total_len}) near buffer limit (4096)")

    print(f"  Sending: conf set {key_name} <{source_label}> ({len(pem_content)} bytes)")
    RUN_STATS["pem_commands"] += 1
    retried = 0
    while True:
        ser.reset_input_buffer()
        echoed = send_chars_counting_echo(ser, head + pem_content, char_delay)
        echoed = drain_echo(ser, echoed, total_len)
        # Only counts are printed, never the content. Fewer echoed than sent means the board
        # missed characters on receive or its echo was lost on transmit.
        mismatch = echoed != total_len
        if mismatch:
            RUN_STATS["pem_echo_mismatches"] += 1
        print(f"  Echo count: sent={total_len} echoed={echoed}" + (" (MISMATCH)" if mismatch else ""))
        # Drop the echo of the text just sent so base64 data cannot be mistaken for a reply.
        ser.reset_input_buffer()
        ser.write(b"\r\n")
        response, waited = wait_for_command_result(ser, response_timeout, ("OK",))

        if "OK" in response:
            print("  OK")
            return True
        if "Error" in response:
            print(f"  ERROR: {mask_sensitive_output(response.strip())}")
            RUN_STATS["pem_failed_keys"].append(key_name)
            return False

        reply = mask_sensitive_output(response.strip()) or "No response"
        failure = (f"  ERROR: no OK or Error within {waited:.1f}s, got: {reply} "
                   f"(retries used: {retried}/{retries})")
        if retried >= retries:
            print(failure)
            RUN_STATS["pem_failed_keys"].append(key_name)
            return False
        print(f"  WARNING: no OK or Error within {waited:.1f}s for conf set {key_name}; "
              f"aborting the input line to get the prompt back")
        if not recover_cli_prompt(ser, prompt_timeout):
            print(f"  No CLI prompt within {prompt_timeout:.1f}s after the abort line; not retrying")
            print(failure)
            RUN_STATS["pem_failed_keys"].append(key_name)
            return False
        retried += 1
        RUN_STATS["pem_retries"] += 1
        RUN_STATS["pem_retried_keys"].append(key_name)
        print(f"  RETRY {retried}/{retries}: prompt is back; sending conf set {key_name} again")


def derive_public_key_from_certificate(cert_path):
    with open(cert_path, "rb") as f:
        cert_pem = f.read()

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        return derive_public_key_from_certificate_with_openssl(cert_path)

    try:
        cert = x509.load_pem_x509_certificate(cert_pem)
        public_key_pem = cert.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    except ValueError as exc:
        print(f"  WARNING: failed to parse code signing certificate for bootloader public key: {exc}")
        return None

    return public_key_pem.decode("ascii")


def derive_public_key_from_certificate_with_openssl(cert_path):
    try:
        result = subprocess.run(
            ["openssl", "x509", "-pubkey", "-noout", "-in", cert_path],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"  WARNING: failed to derive bootloader public key with openssl: {exc}")
        return None

    public_key_pem = result.stdout.strip()
    if "-----BEGIN PUBLIC KEY-----" not in public_key_pem:
        print("  WARNING: openssl did not return a public key PEM")
        return None

    return public_key_pem


def wait_for_response_tokens(ser, timeout, success_tokens, error_tokens=("Error",)):
    start = time.time()
    collected = ""

    while time.time() - start < timeout:
        if ser.in_waiting:
            data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
            collected += data
            sys.stdout.write(mask_sensitive_output(data))
            sys.stdout.flush()

            if any(token in collected for token in error_tokens):
                return None

            if any(token in collected for token in success_tokens):
                return collected

        time.sleep(0.1)

    return None


def wait_for_boot(ser, timeout, shadow_ser=None, shadow_name="shadow", stop_tokens=None):
    print(f"Waiting for device boot ({timeout}s timeout)...")
    start = time.time()
    collected = ""
    shadow_collected = ""
    while time.time() - start < timeout:
        if ser.in_waiting:
            data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
            collected += data
            sys.stdout.write(mask_sensitive_output(data))
            sys.stdout.flush()
            if stop_tokens and any(token in collected for token in stop_tokens):
                break
        shadow_collected = read_shadow_data(shadow_ser, shadow_name, shadow_collected)
        time.sleep(0.1)
    return collected, shadow_collected


def read_shadow_data(shadow_ser, shadow_name, collected):
    if not shadow_ser or not shadow_ser.in_waiting:
        return collected

    data = shadow_ser.read(shadow_ser.in_waiting).decode("ascii", errors="replace")
    collected += data
    sys.stdout.write(f"[{shadow_name}] {mask_sensitive_output(data)}")
    sys.stdout.flush()
    return collected


def run_reset_command(reset_cmd, description):
    print(description)
    result = subprocess.run(reset_cmd, shell=True)
    if result.returncode != 0:
        print(f"ERROR: reset command failed with exit code {result.returncode}")
        return False
    return True


def enter_cli_mode(ser, char_delay, line_delay, timeout, retry_interval, shadow_ser=None, shadow_name="shadow", initial_output=""):
    print("Entering CLI mode...")
    shadow_collected = ""
    shadow_bootloader_reported = False

    start = time.monotonic()
    collected = initial_output or ""

    if any(marker in collected for marker in CLI_READY_MARKERS):
        print("CLI prompt already detected")
        return True
    if any(marker in collected for marker in BOOTLOADER_MARKERS):
        print("ERROR: boot_loader responded on the log UART; phase8b app CLI is not active")
        return False

    next_retry = start
    attempt = 0
    while time.monotonic() - start < timeout:
        now = time.monotonic()
        if now >= next_retry:
            attempt += 1
            if attempt > 1:
                print(f"  Retrying CLI wake-up ({attempt})...")
            send_chars(ser, "CLI", char_delay)
            ser.write(b"\r\n")
            time.sleep(line_delay)
            next_retry = now + retry_interval
        if ser.in_waiting:
            data = ser.read(ser.in_waiting).decode("ascii", errors="replace")
            collected += data
            sys.stdout.write(mask_sensitive_output(data))
            sys.stdout.flush()
            if any(marker in collected for marker in CLI_READY_MARKERS):
                print("\nCLI mode entered successfully")
                return True
            if any(marker in collected for marker in BOOTLOADER_MARKERS):
                print("\nERROR: boot_loader responded on the log UART; phase8b app CLI is not active")
                return False
        shadow_collected = read_shadow_data(shadow_ser, shadow_name, shadow_collected)
        if shadow_collected:
            if any(marker in shadow_collected for marker in CLI_READY_MARKERS):
                print(f"\nERROR: CLI markers were observed on {shadow_name} instead of the log UART")
                return False
            if (not shadow_bootloader_reported) and any(marker in shadow_collected for marker in BOOTLOADER_MARKERS):
                print(f"\nWARNING: boot_loader banner was observed on {shadow_name}")
                shadow_bootloader_reported = True
        time.sleep(0.1)

    print("\nERROR: CLI prompt not detected")
    if BOOTLOADER_JUMP_MARKER in collected and not any(marker in collected for marker in APP_START_MARKERS):
        print(
            "DIAG: bootloader jumped to the user program, but no application "
            "startup marker was captured before the CLI wake-up timeout."
        )
    return False


def resolve_device_args(args, parser):
    if args.device_id:
        device = load_device_config(args.device_id)
        print(f"Loaded config for device: {args.device_id}")

        if args.port == DEFAULT_PORT:
            args.port = device.get("log_port") or os.environ.get("UART_PORT") or DEFAULT_PORT
        if args.baud == DEFAULT_BAUD:
            args.baud = int(device.get("log_baud") or os.environ.get("UART_BAUD_RATE") or DEFAULT_BAUD)
        if not args.endpoint:
            args.endpoint = device["aws_endpoint"]
        if not args.thing_name:
            args.thing_name = device["thing_name"]
        if not args.cert:
            cert_var = get_cert_env_var_name(args.device_id)
            args.cert = os.environ.get(cert_var)
            if not args.cert:
                parser.error(f"Environment variable {cert_var} not set")
            print(f"Certificate path from ${cert_var}")
        if (not args.skip_private_key) and (not args.key):
            key_var = get_key_env_var_name(args.device_id)
            args.key = os.environ.get(key_var)
            if not args.key:
                parser.error(f"Environment variable {key_var} not set")
            print(f"Private key path from ${key_var}")
        if not args.codesigner_cert and device.get("codesigner_cert"):
            repo_root = os.path.dirname(os.path.dirname(__file__))
            candidate = os.path.join(repo_root, device["codesigner_cert"])
            if os.path.isfile(candidate):
                args.codesigner_cert = candidate
                print(f"Code signer cert from device_config: {candidate}")
        if not args.codesigner_public_key and device.get("codesigner_public_key"):
            repo_root = os.path.dirname(os.path.dirname(__file__))
            candidate = os.path.join(repo_root, device["codesigner_public_key"])
            if os.path.isfile(candidate):
                args.codesigner_public_key = candidate
                print(f"Code signer public key from device_config: {candidate}")

    if not args.endpoint:
        parser.error("--endpoint is required (or use --device-id)")

    if args.fleet_provisioning:
        if not args.template_name:
            parser.error("--template-name is required with --fleet-provisioning")
        if not args.claim_cert:
            parser.error("--claim-cert is required with --fleet-provisioning")
        if not args.claim_key:
            parser.error("--claim-key is required with --fleet-provisioning")

        for path, desc in ((args.claim_cert, "Claim certificate"), (args.claim_key, "Claim private key")):
            if not os.path.isfile(path):
                parser.error(f"{desc} file not found: {path}")
    else:
        if not args.thing_name:
            parser.error("--thing-name is required (or use --device-id)")
        if not args.cert:
            parser.error("--cert is required (or use --device-id)")
        if (not args.skip_private_key) and (not args.key):
            parser.error("--key is required (or use --device-id)")

        paths = [(args.cert, "Certificate")]
        if not args.skip_private_key:
            paths.append((args.key, "Private key"))
        for path, desc in paths:
            if not os.path.isfile(path):
                parser.error(f"{desc} file not found: {path}")
    if args.codesigner_cert and not os.path.isfile(args.codesigner_cert):
        parser.error(f"Code signer certificate file not found: {args.codesigner_cert}")
    if args.codesigner_public_key and not os.path.isfile(args.codesigner_public_key):
        parser.error(f"Code signer public key file not found: {args.codesigner_public_key}")


def provision(args):
    state = {"formatted": False}
    result = _provision(args, state)
    if result != 0 and state["formatted"]:
        print("ERROR: data flash was formatted, so retrying cannot succeed; "
              "the firmware must be written again before provisioning.")
        return RC_FAILED_AFTER_FORMAT
    return result


def _provision(args, state):
    print("=" * 60)
    print("phase8b Device Provisioning")
    print("=" * 60)
    print(f"Port:       {args.port}")
    print(f"Baud:       {args.baud}")
    if args.fleet_provisioning:
        print("Mode:       fleet provisioning")
        print(f"Template:   {args.template_name}")
        print(f"Claim Cert: {args.claim_cert}")
        print(f"Claim Key:  {args.claim_key}")
    else:
        print(f"Thing Name: {args.thing_name}")
        print(f"Cert:       {args.cert}")
        print(f"Key:        {'<skipped for TSIP>' if args.skip_private_key else args.key}")
    print(f"Endpoint:   {args.endpoint}")
    if args.shadow_port:
        print(f"Shadow Port:{args.shadow_port} @ {args.shadow_baud}")
    if args.codesigner_cert:
        print(f"Code Sign:  {args.codesigner_cert}")
    if args.codesigner_public_key:
        print(f"Code PubKey:{args.codesigner_public_key}")
    if args.reset_cmd:
        print(f"Reset cmd:  {args.reset_cmd}")
    if args.reset_after_open:
        print("Reset mode: after opening serial")
    print("=" * 60)

    if args.reset_cmd and not args.reset_after_open:
        if not run_reset_command(args.reset_cmd, "Running external reset command before opening serial..."):
            return 1

    try:
        ser = serial.Serial(
            port=args.port,
            baudrate=args.baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=1.0,
        )
    except serial.SerialException as e:
        print(f"ERROR: Cannot open {args.port}: {e}")
        return 1

    print(f"Serial port {args.port} opened")
    shadow_ser = None
    if args.shadow_port:
        try:
            shadow_ser = serial.Serial(
                port=args.shadow_port,
                baudrate=args.shadow_baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1.0,
            )
        except serial.SerialException as e:
            ser.close()
            print(f"ERROR: Cannot open shadow port {args.shadow_port}: {e}")
            return 1
        print(f"Shadow serial port {args.shadow_port} opened")

    try:
        if args.reset_cmd and args.reset_after_open:
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            if shadow_ser:
                shadow_ser.reset_input_buffer()
                shadow_ser.reset_output_buffer()
            if not run_reset_command(args.reset_cmd, "Running external reset command after opening serial..."):
                return 1

        boot_output = ""
        if not args.skip_boot_wait:
            boot_output, _ = wait_for_boot(
                ser,
                args.boot_wait,
                shadow_ser=shadow_ser,
                shadow_name=args.shadow_name,
                stop_tokens=CLI_INVITE_MARKERS + CLI_READY_MARKERS,
            )

        if not enter_cli_mode(
            ser,
            args.char_delay,
            args.line_delay,
            args.cli_timeout,
            args.cli_retry_interval,
            shadow_ser=shadow_ser,
            shadow_name=args.shadow_name,
            initial_output=boot_output,
        ):
            print("ERROR: Failed to enter CLI mode")
            return 1

        if args.format:
            print("\n--- Format data flash ---")
            resp = send_command(ser, "format", args.char_delay, args.line_delay * 2,
                                required_tokens=("OK",),
                                response_timeout=args.response_timeout)
            if resp and "OK" in str(resp):
                print("  Format OK")
                state["formatted"] = True
            else:
                print(f"  Format response: {mask_sensitive_output(str(resp).strip()) if resp else 'No response'}")

        print(f"\n--- Set endpoint: {args.endpoint} ---")
        if send_command(ser, f"conf set endpoint {args.endpoint}",
                        args.char_delay, args.line_delay, required_tokens=("OK",),
                        response_timeout=args.response_timeout) is None:
            return 1

        if args.fleet_provisioning:
            print(f"\n--- Set provisioning template: {args.template_name} ---")
            if send_command(ser, f"conf set template {args.template_name}",
                            args.char_delay, args.line_delay, required_tokens=("OK",),
                        response_timeout=args.response_timeout) is None:
                return 1

            print("\n--- Set claim certificate ---")
            if not send_pem_command(ser, "claimcert", args.claim_cert, args.char_delay, args.line_delay, args.response_timeout, args.pem_retries):
                return 1

            print("\n--- Set claim private key ---")
            if not send_pem_command(ser, "claimkey", args.claim_key, args.char_delay, args.line_delay, args.response_timeout, args.pem_retries):
                return 1
        else:
            print(f"\n--- Set thing name: {args.thing_name} ---")
            if send_command(ser, f"conf set thingname {args.thing_name}",
                            args.char_delay, args.line_delay, required_tokens=("OK",),
                        response_timeout=args.response_timeout) is None:
                return 1

            print("\n--- Set device certificate ---")
            if not send_pem_command(ser, "cert", args.cert, args.char_delay, args.line_delay, args.response_timeout, args.pem_retries):
                return 1

            if args.skip_private_key:
                print("\n--- Skip private key PEM (TSIP runtime key provisioning is expected) ---")
            else:
                print("\n--- Set private key ---")
                if not send_pem_command(ser, "key", args.key, args.char_delay, args.line_delay, args.response_timeout, args.pem_retries):
                    return 1

            if args.codesigner_cert:
                print("\n--- Set code signing certificate ---")
                if not send_pem_command(ser, "codesigncert", args.codesigner_cert, args.char_delay, args.line_delay, args.response_timeout, args.pem_retries):
                    return 1
            else:
                print("\n--- Code signing trust unchanged; it must already be provisioned ---")

        if args.codesigner_public_key:
            print("\n--- Set bootloader code signing public key ---")
            with open(args.codesigner_public_key, "r", encoding="utf-8") as f:
                public_key_pem = f.read()
            if not send_pem_content_command(
                ser,
                "codesignpubkey",
                public_key_pem,
                args.codesigner_public_key,
                args.char_delay,
                args.line_delay,
                args.response_timeout,
                args.pem_retries,
            ):
                return 1
        elif args.codesigner_cert:
            print("\n--- Set bootloader code signing public key (derived from certificate) ---")
            public_key_pem = derive_public_key_from_certificate(args.codesigner_cert)
            if public_key_pem:
                if not send_pem_content_command(
                    ser,
                    "codesignpubkey",
                    public_key_pem,
                    f"{args.codesigner_cert}:public-key",
                    args.char_delay,
                    args.line_delay,
                    args.response_timeout,
                    args.pem_retries,
                ):
                    return 1
            else:
                print("  WARNING: bootloader public key was not provisioned")

        print("\n--- Commit to data flash ---")
        ser.reset_input_buffer()
        send_chars(ser, "conf commit", args.char_delay)
        ser.write(b"\r\n")
        time.sleep(args.line_delay)
        started = time.monotonic()
        resp = wait_for_response_tokens(
            ser,
            args.commit_timeout,
            success_tokens=("Configuration save", "\r\n>", "\n>"),
        )
        if resp is None:
            if time.monotonic() - started >= args.commit_timeout:  # None at once: the board answered with an error.
                report_after_another_line_end(ser)
            return 1
        print(f"  {mask_sensitive_output(resp.strip()) if resp else 'No response'}")

        if not args.no_reset:
            print("\n--- Reset device ---")
            send_command(ser, "reset", args.char_delay, args.line_delay, expect_ok=False)
            print("  Reset command sent")
            if not args.quiet:
                print("\n--- Device boot output ---")
                wait_for_boot(ser, 5.0, shadow_ser=shadow_ser, shadow_name=args.shadow_name)
    finally:
        if shadow_ser:
            shadow_ser.close()
            print(f"Shadow serial port {args.shadow_port} closed")
        ser.close()
        print(f"\nSerial port {args.port} closed")

    print(f"PEM summary: commands={RUN_STATS['pem_commands']} retries={RUN_STATS['pem_retries']} "
          f"echo_mismatches={RUN_STATS['pem_echo_mismatches']}")
    print("\n" + "=" * 60)
    print("PROVISIONING COMPLETE")
    print("=" * 60)
    return 0


def main():
    reset_run_stats()
    try:
        return _main()
    finally:
        write_summary(_SUMMARY_PATH[0])


_SUMMARY_PATH = [None]


def _main():
    parser = argparse.ArgumentParser(
        description="Provision AWS IoT credentials to phase8b RX72N via UART CLI"
    )
    parser.add_argument("--device-id", help="Device ID (loads config from device_config.json)")
    parser.add_argument("--port", default=DEFAULT_PORT, help=f"Serial port (default: {DEFAULT_PORT})")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD, help=f"Baud rate (default: {DEFAULT_BAUD})")
    parser.add_argument("--thing-name", help="AWS IoT Thing name")
    parser.add_argument("--endpoint", help="AWS IoT MQTT endpoint URL")
    parser.add_argument("--cert", help="Path to device certificate PEM file")
    parser.add_argument("--key", help="Path to device private key PEM file")
    parser.add_argument("--skip-private-key", "--skip-key", action="store_true", dest="skip_private_key",
                        help="Do not provision a plaintext client private key PEM")
    parser.add_argument("--fleet-provisioning", action="store_true",
                        help="Provision claim credentials and template name instead of device credentials")
    parser.add_argument("--template-name", help="AWS IoT Fleet Provisioning template name")
    parser.add_argument("--claim-cert", help="Path to fleet provisioning claim certificate PEM file")
    parser.add_argument("--claim-key", help="Path to fleet provisioning claim private key PEM file")
    parser.add_argument("--codesigner-cert", help="Path to OTA code signing certificate PEM file")
    parser.add_argument("--codesigner-public-key", help="Path to OTA code signing public key PEM file for bootloader verification")
    parser.add_argument("--char-delay", type=float, default=DEFAULT_CHAR_DELAY,
                        help=f"Delay between characters in seconds (default: {DEFAULT_CHAR_DELAY})")
    parser.add_argument("--line-delay", type=float, default=DEFAULT_LINE_DELAY,
                        help=f"Delay after each command in seconds (default: {DEFAULT_LINE_DELAY})")
    parser.add_argument("--response-timeout", type=float, default=DEFAULT_RESPONSE_TIMEOUT,
                        help=f"Upper bound in seconds to wait for OK/Error after each command (default: {DEFAULT_RESPONSE_TIMEOUT})")
    parser.add_argument("--pem-retries", type=int, default=DEFAULT_PEM_RETRIES,
                        help=f"Times to abort the input line and send a PEM again when the board answers neither "
                             f"OK nor Error (default: {DEFAULT_PEM_RETRIES})")
    parser.add_argument("--summary-json", help="Write counts of PEM sends, retries and echo mismatches here")
    parser.add_argument("--boot-wait", type=float, default=DEFAULT_BOOT_WAIT,
                        help=f"Seconds to wait for boot messages (default: {DEFAULT_BOOT_WAIT})")
    parser.add_argument("--cli-timeout", type=float, default=DEFAULT_CLI_TIMEOUT,
                        help=f"Seconds to wait for CLI prompt (default: {DEFAULT_CLI_TIMEOUT})")
    parser.add_argument("--cli-retry-interval", type=float, default=DEFAULT_CLI_RETRY_INTERVAL,
                        help=f"Seconds between repeated CLI wake-up sends (default: {DEFAULT_CLI_RETRY_INTERVAL})")
    parser.add_argument("--commit-timeout", type=float, default=DEFAULT_COMMIT_TIMEOUT,
                        help=f"Seconds to wait for conf commit completion (default: {DEFAULT_COMMIT_TIMEOUT})")
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS,
                        help=f"Provisioning attempts before failing (default: {DEFAULT_ATTEMPTS})")
    parser.add_argument("--reset-cmd", help="External reset/run command executed before or after opening UART")
    parser.add_argument("--reset-after-open", action="store_true",
                        help="Open UART first, then execute --reset-cmd to capture the short CLI window")
    parser.add_argument("--shadow-port", help="Optional secondary UART to monitor during boot/CLI capture")
    parser.add_argument("--shadow-baud", type=int, default=DEFAULT_SHADOW_BAUD,
                        help=f"Secondary UART baud rate (default: {DEFAULT_SHADOW_BAUD})")
    parser.add_argument("--shadow-name", default="shadow",
                        help="Label used when printing secondary UART output")
    parser.add_argument("--format", action="store_true", help="Format data flash before provisioning")
    parser.add_argument("--no-reset", action="store_true", help="Do not reset device after provisioning")
    parser.add_argument("--skip-boot-wait", action="store_true",
                        help="Skip waiting for boot messages (device already in CLI mode)")
    parser.add_argument("--quiet", action="store_true", help="Suppress boot output after reset")
    args = parser.parse_args()

    if args.attempts < 1:
        parser.error("--attempts must be at least 1")
    if args.pem_retries < 0:
        parser.error("--pem-retries must not be negative")

    _SUMMARY_PATH[0] = args.summary_json
    resolve_device_args(args, parser)
    for attempt in range(1, args.attempts + 1):
        if args.attempts > 1:
            print(f"\n=== Provisioning attempt {attempt}/{args.attempts} ===")
        result = provision(args)
        if result == 0:
            return 0
        if result == RC_FAILED_AFTER_FORMAT:
            return 1
        if attempt < args.attempts:
            print(f"Provisioning attempt {attempt} failed; retrying after reset window settle...")
            time.sleep(2.0)
    return result


if __name__ == "__main__":
    sys.exit(main())
