#!/usr/bin/env python3
"""Provision EK-RX671 OTA credentials and install only the boot-loader MOT.

The provisioner image is programmed without chip erase, its short-lived CLI is
used to format and populate LittleFS, the two OTA install areas are erased with
address-range operations that preserve Data Flash and both boot-loader regions,
and the boot-loader MOT is then programmed.  The boot loader is deliberately
left in reset; ``test_rx671_ota.py`` opens SCI6 before releasing it so no
one-shot marker is lost and keeps that same UART open through the transaction.

With ``--tsip`` the image is the TSIP provisioner: no plaintext device private key is
entered. Right after the format the wrapped TLS keys are sent with ``tsipprov`` (the
four slots of ``provision_tsip_over_uart.py``) and the board prepares them.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from rx671_ota_host import (
    DEFAULT_BAUD,
    DEFAULT_PORT,
    DEFAULT_RFP_TIMEOUT,
    CLI_PROMPT_TOKENS,
    RfpConfig,
    TimestampLog,
    cleanup_plaintext,
    open_serial,
    read_until,
    run_checked,
    send_ascii_command,
    send_ascii_bytes_command,
    write_json,
    write_junit,
)


CLI_INVITES = (
    b"Press CLI and enter",
    b"FreeRTOS command server.",
    b"Going to FreeRTOS-CLI",
    *CLI_PROMPT_TOKENS,
)

WIFI_SSID_MAX_BYTES = 32
WIFI_PASSPHRASE_MIN_BYTES = 8
WIFI_PASSPHRASE_MAX_BYTES = 63


def _required_file(value: str) -> Path:
    path = Path(value).resolve()
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"file does not exist: {value}")
    return path


def enter_cli(serial_port, *, timeout: float, char_delay: float, boot_capture: bytearray | None = None) -> None:
    try:
        read_until(serial_port, success_tokens=CLI_INVITES, timeout=timeout,
                   on_data=None if boot_capture is None else boot_capture.extend)
    except TimeoutError:
        # A quiet provisioner may already be in its command loop.
        pass
    for _ in range(3):
        for character in "CLI":
            serial_port.write(character.encode("ascii"))
            if char_delay:
                time.sleep(char_delay)
        serial_port.write(b"\r\n")
        serial_port.flush()
        try:
            read_until(
                serial_port,
                success_tokens=(b"Going to FreeRTOS-CLI", *CLI_PROMPT_TOKENS),
                error_tokens=(b"fatal error",),
                timeout=5.0,
            )
            return
        except TimeoutError:
            time.sleep(0.25)
    raise TimeoutError("RX671 provisioner CLI did not become ready")


def _set_pem(serial_port, name: str, path: Path, *, char_delay: float, timeout: float) -> None:
    pem = path.read_text(encoding="ascii").replace("\r\n", "\n").replace("\r", "\n").strip()
    if "-----BEGIN " not in pem or "-----END " not in pem:
        raise ValueError(f"{name} is not a PEM file")
    send_ascii_command(
        serial_port,
        f"conf set {name} {pem}",
        timeout=timeout,
        char_delay=char_delay,
    )


def _wifi_credentials_from_environment(
    ssid_variable: str,
    passphrase_variable: str,
    environ: dict[str, str] | None = None,
) -> tuple[bytearray, bytearray]:
    source = os.environ if environ is None else environ
    ssid_text = source.get(ssid_variable, "")
    passphrase_text = source.get(passphrase_variable, "")
    if not ssid_text:
        raise ValueError(f"Wi-Fi SSID environment variable is empty: {ssid_variable}")
    if not passphrase_text:
        raise ValueError(
            "Wi-Fi passphrase environment variable is empty: "
            f"{passphrase_variable}"
        )
    ssid = bytearray(ssid_text, "utf-8")
    passphrase = bytearray(passphrase_text, "utf-8")
    try:
        if not 1 <= len(ssid) <= WIFI_SSID_MAX_BYTES:
            raise ValueError(
                f"Wi-Fi SSID must be 1..{WIFI_SSID_MAX_BYTES} UTF-8 octets"
            )
        if not WIFI_PASSPHRASE_MIN_BYTES <= len(passphrase) <= WIFI_PASSPHRASE_MAX_BYTES:
            raise ValueError(
                "Wi-Fi passphrase must be "
                f"{WIFI_PASSPHRASE_MIN_BYTES}..{WIFI_PASSPHRASE_MAX_BYTES} UTF-8 octets"
            )
    except Exception:
        _zeroize(ssid)
        _zeroize(passphrase)
        raise
    return ssid, passphrase


def _zeroize(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0


def _hex_command(prefix: bytes, value: bytearray) -> bytearray:
    alphabet = b"0123456789abcdef"
    command = bytearray(prefix)
    for byte in value:
        command.append(alphabet[byte >> 4])
        command.append(alphabet[byte & 0x0F])
    return command


def _set_wifi_credentials(
    serial_port,
    *,
    ssid_variable: str,
    passphrase_variable: str,
    char_delay: float,
    timeout: float,
) -> None:
    ssid, passphrase = _wifi_credentials_from_environment(
        ssid_variable,
        passphrase_variable,
    )
    ssid_command = bytearray()
    passphrase_command = bytearray()
    try:
        ssid_command = _hex_command(b"conf sethex wifissid ", ssid)
        passphrase_command = _hex_command(b"conf sethex wifipass ", passphrase)
        send_ascii_bytes_command(
            serial_port,
            ssid_command,
            timeout=timeout,
            char_delay=char_delay,
        )
        send_ascii_bytes_command(
            serial_port,
            passphrase_command,
            timeout=timeout,
            char_delay=char_delay,
        )
    finally:
        _zeroize(ssid_command)
        _zeroize(passphrase_command)
        _zeroize(ssid)
        _zeroize(passphrase)


def _verify_value(
    serial_port,
    name: str,
    expected: str,
    *,
    char_delay: float,
    timeout: float,
) -> None:
    """Verify a non-secret CLI value without printing its command response."""
    try:
        expected_bytes = expected.encode("ascii")
    except UnicodeEncodeError:
        raise ValueError("CLI readback value must contain ASCII only") from None
    send_ascii_command(
        serial_port,
        f"conf get {name}",
        timeout=timeout,
        char_delay=char_delay,
        success_tokens=(
            b"\r\n" + expected_bytes + b"\r\n\r\n>",
            b"\n" + expected_bytes + b"\r\n\r\n>",
        ),
    )


def _thing_name(args: argparse.Namespace) -> str:
    """The Thing name: given directly, or read from an environment variable so that it stays off the command line."""
    if getattr(args, "thing_name_env", None):
        value = os.environ.get(args.thing_name_env, "")
        if not value:
            raise ValueError(f"Thing name environment variable is empty: {args.thing_name_env}")
        return value
    return args.thing_name


def _printable(data: bytes, limit: int = 2000) -> str:
    """Printable ASCII of a UART capture, bounded. Only used for the commit, whose command carries no secret."""
    text = "".join(chr(b) if 32 <= b < 127 or b in (10, 13) else "." for b in data)
    return text[-limit:]


def _commit(serial_port, args: argparse.Namespace, event_log) -> None:
    """Send ``conf commit`` and wait for its success line; keep what the board answered if it does not come.

    The command has no value in it, so the board's answer can be written to the event log without
    exposing anything that was stored before.
    """
    captured = bytearray()
    serial_port.reset_input_buffer()
    for byte in b"conf commit":
        serial_port.write(bytes((byte,)))
        if args.char_delay:
            time.sleep(args.char_delay)
    serial_port.write(b"\r\n")
    serial_port.flush()
    try:
        read_until(
            serial_port,
            success_tokens=(b"Configuration save",),
            error_tokens=(b"\r\nError", b"\nError", b"Error.", b"Format NG"),
            timeout=args.commit_timeout,
            on_data=captured.extend,
        )
    except (TimeoutError, RuntimeError):
        event_log.write(f"conf commit answer ({len(captured)} bytes): {_printable(bytes(captured))!r}\n")
        raise


def _provision_tsip_keys(serial_port, args: argparse.Namespace, event_log, completed: list[str]) -> str | None:
    """Send the wrapped TLS keys through the TSIP CLI of the provisioner. Nothing secret is logged."""
    import provision_tsip_over_uart as tsip

    payloads = tsip.load_payloads(argparse.Namespace(
        only=None, target="rx671", rootca_sig_hex_env=None, rootca_der_hex_env=None,
        root_signer_hex_env=None, client_pub_hex_env=None, client_pri_hex_env=None))
    tsip.send_payloads(serial_port, payloads, args.tsip_chunk_size, args.command_timeout, args.char_delay,
                       prepare=False)
    completed.append("tsip_keys")
    event_log.write("wrapped TLS keys stored by the board (payloads redacted)\n")
    # The answer of prepare names no key material. A failure is kept and raised after conf commit,
    # so that one run shows both the prepare answer and whether conf commit answers.
    try:
        answer = tsip.send_command(serial_port, "tsipprov prepare", args.command_timeout, args.char_delay)
    except RuntimeError as exc:
        event_log.write(f"tsipprov prepare failed: {_printable(str(exc).encode('ascii', 'replace'), 400)!r}\n")
        return str(exc)
    event_log.write(f"tsipprov prepare answer: {_printable(answer.encode('ascii', 'replace'), 400)!r}\n")
    return None


def provision(args: argparse.Namespace, *, signer_only: bool = False, runner=None, serial_opener=None,
              rfp_config=None, ready_source_sha: str | None = None) -> dict:
    """Run the standalone dual-bank provisioner, optionally storing only public signer trust.

    IDT must establish boot trust before its first dual-bank application boot.
    That caller supplies a guarded runner while already owning UART and the
    global RFP lock. The default CLI path retains full credential provisioning.
    ``signer_only`` never reads Wi-Fi credentials or a device private key.
    """
    started = time.monotonic()
    execute = run_checked if runner is None else runner
    if not signer_only:
        wifi_ssid, wifi_passphrase = _wifi_credentials_from_environment(
            args.wifi_ssid_env,
            args.wifi_passphrase_env,
        )
        _zeroize(wifi_ssid)
        _zeroize(wifi_passphrase)
    artifact_dir = args.artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)
    event_log = TimestampLog(artifact_dir / "provision-events.log")
    if ready_source_sha is not None:
        import re
        if not signer_only or not re.fullmatch(r"[a-f0-9]{40}", ready_source_sha):
            raise ValueError("Public maintenance source witness requires an exact source SHA")
    rfp = rfp_config or RfpConfig(
        executable=args.rfp_cli,
        device=args.rfp_device,
        tool=args.rfp_tool,
        interface=args.rfp_interface,
        speed=args.rfp_speed,
        auth_id=args.rfp_auth_id,
    )
    completed: list[str] = []
    prepare_error: str | None = None
    event_log.write("program provisioner MOT without chip erase; leave target reset\n")
    execute(
        rfp.program_command(args.provisioner_mot, leave_reset=True),
        label="provisioner programming",
        timeout=args.rfp_timeout,
    )
    completed.append("provisioner_programmed")

    serial_port = (open_serial if serial_opener is None else serial_opener)(args.port, args.baud)
    try:
        serial_port.reset_input_buffer()
        serial_port.reset_output_buffer()
        event_log.write("release provisioner after the selected UART is open\n")
        execute(
            rfp.run_command(),
            label="provisioner run",
            timeout=args.rfp_timeout,
        )
        if ready_source_sha is not None:
            read_until(serial_port,
                       success_tokens=(b"PUBLIC_SIGNER_PROVISIONER source_sha=" +
                                       ready_source_sha.encode("ascii") + b"\r\n",),
                       error_tokens=(b"PUBLIC_SIGNER_PROVISIONER ERROR", b"fatal error"),
                       timeout=args.boot_timeout)
            completed.append("maintenance_source_witness")
        boot_capture = bytearray()
        enter_cli(serial_port, timeout=args.boot_timeout, char_delay=args.char_delay, boot_capture=boot_capture)
        # Boot text of the provisioner: no secret is in it (no command has been sent yet).
        event_log.write(f"provisioner boot text: {_printable(bytes(boot_capture), 600)!r}\n")
        completed.append("cli_ready")

        # Never log command strings or UART responses: a CLI echo can contain PEM.
        send_ascii_command(
            serial_port,
            "format",
            timeout=args.command_timeout,
            char_delay=args.char_delay,
            success_tokens=(b"Format OK !",),
        )
        completed.append("format")
        event_log.write("LittleFS format OK\n")

        if getattr(args, "tsip", False) and not signer_only:
            # The wrapped keys go first. tsipprov prepare opens the TSIP driver; conf commit then starts
            # PKCS #11, whose entropy source needs that driver to be open (first run: no answer to conf commit).
            prepare_error = _provision_tsip_keys(serial_port, args, event_log, completed)

        verification_values = {}
        pem_values = []
        if not signer_only:
            _set_wifi_credentials(
                serial_port,
                ssid_variable=args.wifi_ssid_env,
                passphrase_variable=args.wifi_passphrase_env,
                char_delay=args.char_delay,
                timeout=args.command_timeout,
            )
            completed.append("wifi_credentials")
            event_log.write("Wi-Fi SSID/passphrase stored (values redacted)\n")
            for name, value in (("endpoint", args.endpoint), ("thingname", _thing_name(args))):
                send_ascii_command(
                    serial_port, f"conf set {name} {value}",
                    timeout=args.command_timeout, char_delay=args.char_delay,
                )
                verification_values[name] = value
            completed.extend(("endpoint", "thing"))
            event_log.write("endpoint and Thing name stored (values redacted)\n")
            pem_values.append(("cert", args.certificate))
            if not getattr(args, "tsip", False):
                pem_values.append(("key", args.private_key))
            if getattr(args, "root_ca", None):
                pem_values.append(("rootca", args.root_ca))
        if args.codesigner_certificate:
            pem_values.append(("codesigncert", args.codesigner_certificate))
        pem_values.append(("codesignpubkey", args.codesigner_public_key))
        for name, path in pem_values:
            _set_pem(
                serial_port,
                name,
                path,
                char_delay=args.char_delay,
                timeout=args.command_timeout,
            )
            completed.append(name)
            event_log.write(f"{name} stored (payload redacted)\n")

        event_log.write("commit LittleFS/KVS changes\n")
        _commit(serial_port, args, event_log)
        completed.append("commit")
        event_log.write("LittleFS commit OK\n")
        for name, expected in verification_values.items():
            _verify_value(
                serial_port,
                name,
                expected,
                char_delay=args.char_delay,
                timeout=args.command_timeout,
            )
        if verification_values:
            completed.append("public_config_readback_verified")
        if prepare_error:
            raise RuntimeError(prepare_error)
        event_log.write("PEM persistence requires bootloader key loading and signature proof\n")
    finally:
        serial_port.close()

    event_log.write(
        "erase selected OTA install ranges; preserve Data Flash, flash options, "
        "and both boot-loader regions\n"
    )
    execute(
        rfp.erase_ota_install_areas_command(),
        label="post-provisioning OTA install-area erase",
        timeout=args.rfp_timeout,
    )
    completed.append("ota_install_areas_erased_after_provisioning")
    event_log.write(
        "OTA install-area erase OK; Data Flash and boot-loader regions preserved\n"
    )

    event_log.write("program boot-loader MOT without chip erase; preserve Data Flash and leave reset\n")
    execute(
        rfp.program_command(args.bootloader_mot, leave_reset=True),
        label="boot-loader programming",
        timeout=args.rfp_timeout,
    )
    completed.append("bootloader_programmed")
    event_log.write("boot-loader programming OK; target remains reset\n")
    return {
        "success": True,
        "signer_only": signer_only,
        "tsip": bool(getattr(args, "tsip", False)),
        "classification": "provisioned_and_bootloader_left_reset",
        "completed_steps": completed,
        "data_flash_preserved_during_rfp_programming": True,
        "data_flash_preserved_during_rfp_operations": True,
        "ota_install_areas_erased_after_provisioning": True,
        "ota_install_area_erase_ranges": [
            f"0x{start:08X}-0x{end:08X}" for start, end in rfp.install_ranges
        ],
        "pem_readback_performed": False,
        "wifi_passphrase_readback_performed": False,
        "wifi_credentials_source": "not_used" if signer_only else "environment_to_sci6_to_littlefs",
        "pem_verification": "delegated_to_bootloader_tls_and_ota_signature",
        "port": args.port,
        "baud": args.baud,
        "duration_seconds": round(time.monotonic() - started, 3),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provisioner-mot", type=_required_file, required=True)
    parser.add_argument("--bootloader-mot", type=_required_file, required=True)
    parser.add_argument("--endpoint", required=True)
    thing = parser.add_mutually_exclusive_group(required=True)
    thing.add_argument("--thing-name")
    thing.add_argument("--thing-name-env", help="environment variable that holds the Thing name")
    parser.add_argument("--certificate", type=_required_file, required=True)
    parser.add_argument("--private-key", type=_required_file)
    parser.add_argument("--root-ca", type=_required_file, help="default: the root CA in the firmware (Amazon Root CA 1)")
    parser.add_argument("--tsip", action="store_true",
                        help="TSIP provisioner: no plaintext private key; send the wrapped TLS keys with tsipprov")
    parser.add_argument("--tsip-chunk-size", type=int, default=128)
    parser.add_argument("--codesigner-certificate", type=_required_file,
                        help="needed for an OTA update; the boot loader uses the public key only")
    parser.add_argument("--codesigner-public-key", type=_required_file, required=True)
    parser.add_argument("--wifi-ssid-env", default="SAFFTI_001_WIFI_SSID")
    parser.add_argument(
        "--wifi-passphrase-env",
        default="SAFFTI_001_WIFI_PASSPHRASE",
    )
    parser.add_argument("--port", default=DEFAULT_PORT)
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    parser.add_argument("--rfp-cli", default="./tools/rfp_cli_locked.sh")
    parser.add_argument("--rfp-device", default="RX671")
    parser.add_argument("--rfp-tool", default="e2l:OBE110024")
    parser.add_argument("--rfp-interface", default="fine")
    parser.add_argument("--rfp-speed", default="500K")
    parser.add_argument("--rfp-auth-id", default="FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF")
    parser.add_argument("--rfp-timeout", type=float, default=DEFAULT_RFP_TIMEOUT)
    parser.add_argument("--boot-timeout", type=float, default=45.0)
    parser.add_argument("--command-timeout", type=float, default=15.0)
    parser.add_argument("--commit-timeout", type=float, default=30.0)
    parser.add_argument("--char-delay", type=float, default=0.002)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--cleanup-root", type=Path)
    parser.add_argument("--cleanup-plaintext", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    if args.rfp_timeout <= 0:
        parser.error("--rfp-timeout must be positive")
    if args.tsip and args.private_key is not None:
        parser.error("--private-key must not be given with --tsip")
    if not args.tsip and args.private_key is None:
        parser.error("--private-key is required without --tsip")
    if args.tsip_chunk_size <= 0:
        parser.error("--tsip-chunk-size must be positive")
    if args.cleanup_plaintext and args.cleanup_root is None:
        parser.error("--cleanup-root is required with --cleanup-plaintext")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started = time.monotonic()
    summary_path = args.artifact_dir / "provision-summary.json"
    junit_path = args.artifact_dir / "junit.xml"
    try:
        summary = provision(args)
        status = 0
    except Exception as exc:
        summary = {
            "success": False,
            "classification": type(exc).__name__,
            "message": str(exc),
            "duration_seconds": round(time.monotonic() - started, 3),
        }
        print(f"RX671 OTA provisioning failed: {exc}", file=sys.stderr)
        status = 1
    finally:
        if args.cleanup_plaintext:
            try:
                removed = cleanup_plaintext(args.cleanup_plaintext, args.cleanup_root)
                summary["plaintext_cleanup"] = {"success": True, "removed": removed}
            except Exception as exc:
                summary["success"] = False
                summary["plaintext_cleanup"] = {"success": False, "message": str(exc)}
                status = 1
    write_json(summary_path, summary)
    write_junit(
        junit_path,
        name="provision_rx671_ota",
        success=bool(summary["success"]),
        message=summary.get("message", summary["classification"]),
        seconds=float(summary["duration_seconds"]),
    )
    return status


if __name__ == "__main__":
    sys.exit(main())
