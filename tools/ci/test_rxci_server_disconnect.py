"""The judgement of tools/test_server_disconnect.py, and the certificate that it makes inactive."""
import io
import os
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rxci  # noqa: E402
import rxci_aws  # noqa: E402
if sys.platform == "linux":
    import rxci_board  # noqa: E402

if "serial" not in sys.modules:
    SERIAL = {name: types.ModuleType(name) for name in ("serial", "serial.tools", "serial.tools.list_ports")}
    SERIAL["serial"].Serial = object
    SERIAL["serial.tools"].list_ports = SERIAL["serial.tools.list_ports"]
else:
    SERIAL = {}
with mock.patch.dict(sys.modules, SERIAL):
    import bg96_bootloader_integration  # noqa: E402,F401
    import test_server_disconnect as tool  # noqa: E402

CERTIFICATE = "ab" * 32


def retry(milliseconds):
    return f"[WARN] Connection to the broker failed. Retrying connection in {milliseconds} ms."


class Uart:
    """Gives the lines of the board; a line may be a function that is called when it is read."""

    def __init__(self, *lines):
        self.lines = list(lines)
        self.in_waiting = 0

    def read(self, _):
        if not self.lines:
            return b""
        line = self.lines.pop(0)
        return (line() if callable(line) else line).encode() + b"\r\n"


class RetryTraceTests(unittest.TestCase):
    def test_the_limit_doubles_to_the_longest_wait(self):
        self.assertEqual([tool.longest_wait(number) for number in range(1, 7)], [500, 1000, 2000, 4000, 5000, 5000])

    def test_the_limits_are_those_of_the_firmware(self):
        source = (Path(__file__).resolve().parents[2] / "Demos/mqtt_agent/mqtt_agent_task.c").read_text(encoding="utf-8")
        self.assertIn(f"#define RETRY_BACKOFF_BASE_MS ({tool.BASE_MS}U)", source)
        self.assertIn(f"#define RETRY_MAX_BACKOFF_DELAY_MS ({tool.LONGEST_MS}U)", source)
        self.assertIn('Retrying connection in %hu ms."', source)
        self.assertIn(f'"{tool.CONNECTED}."', source)

    def test_a_wait_longer_than_its_limit_fails(self):
        trace = tool.RetryTrace()
        trace.feed(retry(501))
        self.assertIn("longer than 500 ms", trace.error)

    def test_a_connection_before_the_end_starts_the_count_again(self):
        trace = tool.RetryTrace()
        for line in (retry(500), retry(900), tool.CONNECTED + ".", retry(499)):
            trace.feed(line)
        self.assertEqual(([499], None, False), (trace.waits, trace.error, trace.passed))

    def test_a_reset_fails(self):
        trace = tool.RetryTrace()
        trace.feed("jump to user program")
        self.assertIn("started again", trace.error)


class CheckTests(unittest.TestCase):
    def check(self, *lines, seconds=0.2, iot=None):
        iot = iot or mock.Mock()
        self.close = mock.Mock()
        trace = tool.RetryTrace()
        with tempfile.TemporaryDirectory() as folder, mock.patch("sys.stdout", new_callable=io.StringIO):
            record = Path(folder) / "record"
            failure = tool.check(Uart(*lines), trace, iot, self.close, CERTIFICATE, record, seconds)
            self.assertFalse(record.exists())
        self.assertEqual([call.kwargs["newStatus"] for call in iot.update_certificate.call_args_list], ["INACTIVE", "ACTIVE"])
        return failure

    def test_growing_waits_and_a_new_connection_pass(self):
        self.assertEqual("", self.check(retry(10), retry(800), retry(1500), retry(2100), tool.CONNECTED + "."))
        self.close.assert_called_once_with()

    def test_a_connection_that_was_still_accepted_is_closed_again(self):
        self.assertEqual("", self.check(tool.CONNECTED + ".", retry(10), retry(800), retry(1500), retry(2100), tool.CONNECTED + "."))
        self.assertEqual(2, self.close.call_count)

    def test_waits_that_do_not_grow_fail(self):
        self.assertIn("No wait longer", self.check(retry(10), retry(300), retry(200)))

    def test_no_connection_afterwards_fails(self):
        self.assertIn("No MQTT connection", self.check(retry(10), retry(800), retry(1500), retry(2100), retry(100)))

    def test_the_connect_packet_of_mqtt_3_1_1(self):
        self.assertEqual(b"\x10\x11\x00\x04MQTT\x04\x02\x00\x1e\x00\x05thing", tool.connect_packet("thing"))
        self.assertEqual(b"\x10\x8c\x01", tool.connect_packet("x" * 128)[:3])

    def test_the_record_stays_when_the_certificate_could_not_be_activated(self):
        iot = mock.Mock()
        iot.update_certificate.side_effect = [None, OSError("no network")]
        with tempfile.TemporaryDirectory() as folder, mock.patch("sys.stdout", new_callable=io.StringIO):
            record = Path(folder) / "record"
            with self.assertRaises(OSError):
                tool.check(Uart(), tool.RetryTrace(), iot, mock.Mock(), CERTIFICATE, record, 0)
            self.assertEqual(CERTIFICATE, record.read_text(encoding="ascii"))
            session = mock.Mock()
            rxci_aws.activate_certificate(session, record)
            rxci_aws.activate_certificate(session, record)
            session.client.return_value.update_certificate.assert_called_once_with(
                certificateId=CERTIFICATE, newStatus="ACTIVE")
            self.assertFalse(record.exists())

    def test_the_id_is_the_fingerprint_of_the_certificate(self):
        import hashlib
        import ssl

        source = (Path(__file__).resolve().parents[2] / "Demos/include/iot_default_root_certificates.h").read_text(encoding="utf-8")
        literal = source.split("tlsATS1_ROOT_CERTIFICATE_PEM[] =", 1)[1].split(";", 1)[0]
        pem = "".join(re.findall(r'"([^"]*)"', literal)).replace("\\n", "\n")
        self.assertEqual(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest(), rxci_aws.certificate_id(pem))


@unittest.skipUnless(sys.platform == "linux", "rxci_board requires Linux flock")
class Rx65nDeviceTests(unittest.TestCase):
    """The step gets the thing and the certificate that the provisioning wrote to the board."""

    def step(self, backend, variables):
        registry = rxci.load_registry()
        board = mock.MagicMock(config=registry["boards"]["rx65n"])
        test = {"backend": backend, "tls": "tls13", "feature": "mqtt"}
        made = {"certificate": "made certificate", "private_key": "made key"}
        with mock.patch.dict(os.environ, variables, clear=True), mock.patch.object(rxci, "aws_session"), \
                mock.patch.object(rxci_aws, "create_thing", return_value=made), mock.patch.object(rxci_aws, "sweep"), \
                mock.patch.object(rxci_aws, "owner", return_value="owner"), mock.patch.object(rxci_board, "endpoint"), \
                mock.patch.object(rxci_board, "provision_tsip_keys"), \
                mock.patch.object(rxci_board, "refuse_unverified_server"), \
                mock.patch.object(rxci_board, "reconnect_after_server_disconnect") as step, \
                tempfile.TemporaryDirectory() as folder:
            rxci_board.mqtt_rx65n(registry, board, test, [Path("common"), Path("app")], Path(folder))
        return step.call_args.args[3:5]

    def test_tsip_uses_the_fixed_device_of_the_board(self):
        variables = {"AWS_IOT_THING_NAME_CK_RX65N_01": "fixed thing",
                     "AWS_IOT_DEVICE_CERT_PEM_FILE_CK_RX65N_01": "fixed certificate"}
        self.assertEqual(("fixed thing", "fixed certificate"), self.step("tsip", variables))

    def test_software_uses_the_device_made_for_the_run(self):
        self.assertEqual(("owner-rx65n", "made certificate"), self.step("sw", {}))


if __name__ == "__main__":
    unittest.main()
