"""The two updates of the rollback test (rxci_board.rollback_images)."""
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ci"))
if sys.platform == "win32":
    sys.modules.setdefault("fcntl", mock.MagicMock())
import rxci_board  # noqa: E402

START, SIZE = 0xFFF00300, 0x2000
CERTIFICATE = rxci_board.ROOT_CA + b"M" * 800 + b"\n-----END CERTIFICATE-----\n"


def payload(entry=START + 0x40, certificates=2):
    code = bytearray(b"\xff" * SIZE)
    code[0x40:0x44] = b"\xfd\x73\x02\x04"
    code[0x200:0x200 + len(CERTIFICATE) * certificates] = CERTIFICATE * certificates
    code[-4:] = struct.pack("<I", entry)
    return struct.pack("<4I", 0x00090003, START, START + SIZE - 1, START + SIZE - 4).ljust(0x100, b"\xff") + bytes(code)


class RollbackImageTests(unittest.TestCase):
    def images(self, image):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "payload.bin"
            source.write_bytes(image)
            return [path.read_bytes() for path in rxci_board.rollback_images(Path(folder) / "logs", source)]

    def test_only_the_first_instruction_or_the_key_of_the_root_ca_changes(self):
        image = payload()
        stops, offline = self.images(image)
        self.assertEqual([0x140, 0x141], [index for index in range(len(image)) if stops[index] != image[index]])
        self.assertEqual(rxci_board.STOP_HERE, stops[0x140:0x142])
        places = [0x300 + rxci_board.ROOT_CA_KEY, 0x300 + len(CERTIFICATE) + rxci_board.ROOT_CA_KEY]
        self.assertEqual(places, [index for index in range(len(image)) if offline[index] != image[index]])

    def test_an_image_without_these_places_is_refused(self):
        for image, reason in ((payload(entry=0xFFFFFFFF), "reset vector"), (payload(certificates=0), "root CA")):
            with self.assertRaisesRegex(RuntimeError, reason):
                self.images(image)

    def test_the_changed_character_is_in_the_public_key(self):
        """The certificate must stay readable, so that the server is refused and not the certificate."""
        text = (ROOT / "Demos/include/iot_default_root_certificates.h").read_text(encoding="utf-8")
        text = text[text.rindex("-----BEGIN", 0, text.index("MIIDQTCCAimgAwIBAgITBmyfz5m")):]
        pem = "".join(line + "\n" for line in re.findall(r'"([^"]*)\\n"', '"' + text[:text.index("-----END")]))
        pem += "-----END CERTIFICATE-----\n"
        self.assertTrue(pem.encode().startswith(rxci_board.ROOT_CA))
        from cryptography import x509

        key = x509.load_pem_x509_certificate(pem.encode()).public_key().public_numbers()
        changed = bytearray(pem.encode())
        self.assertNotEqual(ord("\n"), changed[rxci_board.ROOT_CA_KEY])
        changed[rxci_board.ROOT_CA_KEY] = ord("A") if changed[rxci_board.ROOT_CA_KEY] != ord("A") else ord("B")
        other = x509.load_pem_x509_certificate(bytes(changed)).public_key().public_numbers()
        self.assertNotEqual(key.n, other.n)
        self.assertEqual(key.e, other.e)


if __name__ == "__main__":
    unittest.main()
