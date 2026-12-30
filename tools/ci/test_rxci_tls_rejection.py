"""Replay the TLS rejection check with a fake board (no UART, no MCU, no network)."""
import contextlib
import importlib.util
import io
from pathlib import Path
import socket
import sys
import types
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]


def load(name, stubs):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


serial_stub = types.ModuleType("serial")
serial_stub.SerialException = OSError
# tools/provisioning is a submodule that CI does not always check out; stub the masker.
provisioning_stub = types.ModuleType("provisioning")
provisioning_stub.__path__ = []
security_stub = types.ModuleType("provisioning.security")
security_stub.mask_sensitive_output = lambda text: text
provisioning_stub.security = security_stub
cli = load("provision_rx72n", {"serial": serial_stub, "provisioning": provisioning_stub,
                               "provisioning.security": security_stub})
subject = load("test_tls_rejection", {"provision_rx72n": cli})

HOST = b"ERROR: Server certificate verify flags=0x00000004:The certificate Common Name (CN) does not match\r\n"
CHAIN = b"ERROR: Server certificate verify flags=0x00000008:The certificate is not correctly signed\r\n"
TSIP_ROOT = b"ERROR: Failed to RootCA certificate verification (tsip=1)\r\n"
CA = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
CONNECTED = b"INFO: (Network connection 0x1) TLS handshake successful.\r\n"


class FakeBoard:
    """Echoes the CLI, keeps the commands, and prints `log` once the settings are saved."""

    def __init__(self, log=b""):
        self.log, self.pending, self.line, self.commands = log, b"", b"", []

    def reset_input_buffer(self):
        self.pending = b""

    def write(self, data):
        self.line += data
        self.pending += data
        if data == b"\r\n":
            command, self.line = self.line.decode("ascii").strip(), b""
            self.commands.append(command)
            self.pending += b"Configuration save 1 bytes\r\n>" if command == "conf commit" else b"OK\r\n>"
        return len(data)

    def flush(self):
        pass

    @property
    def in_waiting(self):
        return len(self.pending)

    def read(self, size=1):
        data, self.pending = self.pending[:size], self.pending[size:]
        return data

    def reset(self, _command, _description):
        saved = "conf commit" in self.commands
        self.pending = self.log if saved else b"Press CLI and enter to switch to CLI mode\r\n>"
        return True


class TlsRejectionTest(unittest.TestCase):
    def run_case(self, case, log, relay=False):
        board = FakeBoard(log)
        args = types.SimpleNamespace(reset_cmd="reset", endpoint="broker.example.com", timeout=0.3, relay=relay, provisioned=False)
        address = [(None, None, None, "", ("192.0.2.1", 8883))]
        with contextlib.redirect_stdout(io.StringIO()), \
                patch.object(cli, "run_reset_command", board.reset), \
                patch.object(cli, "enter_cli_mode", return_value=True), \
                patch.object(cli, "DEFAULT_CHAR_DELAY", 0), \
                patch.object(cli, "DEFAULT_BOOT_WAIT", 0.1), \
                patch.object(subject, "other_root_ca", return_value=CA), \
                patch.object(subject, "own_address", return_value="192.0.2.99"), \
                patch.object(subject.socket, "getaddrinfo", return_value=address):
            return subject.run_case(board, args, case), board.commands

    def test_hostname_case_sets_the_address_and_expects_the_name_mismatch(self):
        passed, commands = self.run_case("hostname", HOST)
        self.assertTrue(passed)
        self.assertEqual(commands, ["conf set endpoint 192.0.2.1", "conf commit"])

    def test_hostname_case_of_tls13_connects_to_this_host(self):
        passed, commands = self.run_case("hostname", HOST, relay=True)
        self.assertTrue(passed)
        self.assertEqual(commands[0], "conf set endpoint 192.0.2.99")

    def test_relay_passes_both_directions_on(self):
        with socket.create_server(("127.0.0.1", 0)) as server, contextlib.redirect_stdout(io.StringIO()), \
                subject.Relay(port=0, target=server.getsockname()) as relay, \
                socket.create_connection(("127.0.0.1", relay.port), timeout=5) as board:
            board.sendall(b"client hello")
            peer, _ = server.accept()
            with peer:
                peer.settimeout(5)
                self.assertEqual(b"client hello", peer.recv(64))
                peer.sendall(b"server hello")
                self.assertEqual(b"server hello", board.recv(64))
            self.assertEqual(b"", board.recv(64))       # the end of the connection is passed on as well

    def test_root_ca_case_restores_the_endpoint_and_sends_another_ca(self):
        for log in (CHAIN, TSIP_ROOT):
            with self.subTest(log=log):
                passed, commands = self.run_case("root-ca", log)
                self.assertTrue(passed)
                self.assertEqual(commands[0], "conf set endpoint broker.example.com")
                self.assertIn("conf set rootca -----BEGIN CERTIFICATE-----", "\n".join(commands))
                self.assertEqual(commands[-1], "conf commit")

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "Requires cryptography")
    def test_root_ca_is_a_self_signed_rsa_2048_certificate(self):
        from cryptography import x509

        certificate = x509.load_pem_x509_certificate(subject.other_root_ca().encode("ascii"))
        self.assertEqual(certificate.public_key().key_size, 2048)
        certificate.verify_directly_issued_by(certificate)

    def test_restore_writes_the_root_ca_of_the_firmware_and_expects_a_connection(self):
        passed, commands = self.run_case(subject.RESTORE, CHAIN + CONNECTED)
        self.assertTrue(passed)
        self.assertEqual(commands[0], "conf set endpoint broker.example.com")
        self.assertIn("conf set rootca -----BEGIN CERTIFICATE-----\nMIIDQTCCAimgAwIBAgITBmyfz5m", "\n".join(commands))
        self.assertEqual(commands[-1], "conf commit")
        self.assertFalse(self.run_case(subject.RESTORE, CHAIN)[0])

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "Requires cryptography")
    def test_the_root_ca_of_the_firmware_is_a_whole_certificate(self):
        from cryptography import x509

        certificate = x509.load_pem_x509_certificate(subject.firmware_root_ca().encode("ascii"))
        self.assertIn("CN=Amazon Root CA 1", certificate.subject.rfc4514_string())
        certificate.verify_directly_issued_by(certificate)

    def test_the_settings_are_restored_after_every_result(self):
        for outcome, expected in ({"hostname": True, "root-ca": True, "restore": True}, 0), \
                ({"hostname": False, "root-ca": True, "restore": True}, 1), \
                ({"hostname": True, "root-ca": True, "restore": False}, 1), \
                ({"hostname": OSError("UART"), "restore": True}, None):
            with self.subTest(outcome=outcome):
                ran = []

                def run_case(_ser, _args, case):
                    ran.append(case)
                    if isinstance(outcome[case], Exception):
                        raise outcome[case]
                    return outcome[case]

                arguments = ["test", "--port", "uart", "--endpoint", "broker.example.com", "--reset-cmd", "reset"]
                with contextlib.redirect_stdout(io.StringIO()), patch.object(sys, "argv", arguments), \
                        patch.object(cli.serial, "Serial", lambda *_, **__: contextlib.nullcontext(), create=True), \
                        patch.object(subject, "run_case", run_case):
                    if expected is None:
                        self.assertRaises(OSError, subject.main)
                    else:
                        self.assertEqual(expected, subject.main())
                self.assertEqual(list(outcome), ran)

    def test_connection_other_reason_and_silence_fail(self):
        for case in subject.CASES:
            other = CHAIN if case == "hostname" else HOST
            for log in (CONNECTED, CONNECTED + HOST + CHAIN, other, b""):
                with self.subTest(case=case, log=log):
                    self.assertFalse(self.run_case(case, log)[0])

    def test_messages_are_the_ones_of_the_firmware(self):
        transport = (TOOLS.parent / "Middleware/network_transport/using_mbedtls_pkcs11_with_tsip"
                     / "transport_mbedtls_pkcs11_with_tsip.c").read_text(encoding="utf-8", errors="replace")
        for text in ("Server certificate verify flags=0x%08lx:", "Failed to RootCA certificate verification",
                     subject.CONNECTED):
            self.assertIn(text, transport)


if __name__ == "__main__":
    unittest.main()
