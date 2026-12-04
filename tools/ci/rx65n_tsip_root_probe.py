"""Exercise the RX65N TSIP verifier on a baseline and the public LANBENCH pair."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import ssl
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from provision_tsip_over_uart import load_payloads, provision_slot, send_command

FIXTURES = Path(__file__).with_name("fixtures") / "rx65n_tsip_root_probe"
BASELINE_CA_HEADER = (TOOLS.parent / "Projects/aws_bg96_ck_rx65n_tsip/e2studio_ccrx"
                      / "src/frtos_config/iot_default_root_certificates.h")
TIMEOUT = 30
DELAY = 0.002


def baseline_payloads():
    # The normal RX65N TSIP project's democonfigROOT_CA_PEM selects this certificate.
    header = BASELINE_CA_HEADER.read_text(encoding="utf-8")
    match = re.search(r"tlsATS1_ROOT_CERTIFICATE_PEM\[\]\s*=\s*(.*?);", header, re.S)
    if match is None:
        raise RuntimeError("RX65N TSIP Amazon Root CA 1 is missing from its default certificate header")
    pem = "".join(re.findall(r'"([^"]*)"', match.group(1))).replace(r"\n", "\n")
    der = ssl.PEM_cert_to_DER_cert(pem)
    wrapped_inputs = load_payloads(argparse.Namespace(
        only=["rootca-sig", "root-signer"], target="rx65n",
        rootca_sig_hex_env=None, rootca_der_hex_env=None, root_signer_hex_env=None,
        client_pub_hex_env=None, client_pri_hex_env=None))
    return [("rootca-der", der, "public RX65N Amazon Root CA 1"), *wrapped_inputs]


def verdict(response):
    match = re.search(r"(?m)^\s*TSIP ROOT VERIFY: (-?\d+)\r?$", response)
    if match is None:
        raise RuntimeError("RX65N TSIP root verification did not reach the driver")
    return int(match.group(1))


def probe(ser, baseline, candidate_der, candidate_signature):
    by_slot = {slot: payload for slot, payload, _ in baseline}

    def write(slot, data, source):
        provision_slot(ser, slot, data, 128, TIMEOUT, DELAY, source)

    def verify():
        return verdict(send_command(ser, "tsipprov verify-root", TIMEOUT, DELAY))

    for slot, data, source in baseline:
        write(slot, data, source)
    if (baseline_status := verify()) != 0:
        raise RuntimeError(f"RX65N TSIP baseline verification failed (code={baseline_status})")

    try:
        signature = by_slot["rootca-sig"]
        corrupt = bytes([signature[0] ^ 1]) + signature[1:]
        write("rootca-sig", corrupt, "negative control")
        negative_status = verify()
        if negative_status == 0:
            raise RuntimeError("RX65N TSIP accepted the corrupted baseline signature")

        write("rootca-der", candidate_der, "public LANBENCH CA")
        write("rootca-sig", candidate_signature, "public RX72N LANBENCH signature")
        candidate_status = verify()
        if candidate_status not in (0, negative_status):
            raise RuntimeError(f"RX65N TSIP candidate returned a different failure (code={candidate_status})")
    finally:
        write("rootca-der", by_slot["rootca-der"], "RX65N baseline restore")
        write("rootca-sig", by_slot["rootca-sig"], "RX65N baseline restore")
    return {
        "baseline_status": baseline_status, "negative_status": negative_status,
        "candidate_status": candidate_status, "lanbench_signature_valid": candidate_status == 0,
    }


def main():
    import serial
    from bg96_bootloader_integration import enter_cli_mode
    from provision_tsip_over_uart import read_file_bytes

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, required=True)
    parser.add_argument("--reset-command", required=True)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    baseline = baseline_payloads()
    with serial.Serial(args.port, args.baud, timeout=0.1, write_timeout=5.0) as ser:
        ser.reset_input_buffer()
        subprocess.run(shlex.split(args.reset_command), check=True, timeout=90)
        enter_cli_mode(ser, timeout=35, char_delay=DELAY, line_delay=0.5)
        result = probe(ser, baseline, read_file_bytes(FIXTURES / "lanbench-ca.txt"),
                       read_file_bytes(FIXTURES / "lanbench-signature.txt"))
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("RX65N TSIP LANBENCH signature: " + ("PASS" if result["lanbench_signature_valid"] else "REJECT"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
