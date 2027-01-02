from __future__ import annotations

import os
import unittest
import re
from pathlib import Path
from unittest import mock

from tools import bg96_bootloader_integration as bg96


ROOT = Path(__file__).resolve().parents[3]


def job_block(ci: str, name: str, next_name: str | None = None) -> str:
    match = re.search(r"(?m)^" + re.escape(name) + r":\n", ci)
    if match is None:
        raise AssertionError("Missing CI job: " + name)
    following = re.search(r"(?m)^[A-Za-z0-9_.-]+:[ \t]*\n", ci[match.end():])
    end = match.end() + following.start() if following else len(ci)
    return ci[match.start():end]


class Rx65nHardwareTransactionContractTests(unittest.TestCase):
    def test_tsip_ota_alias_overrides_static_thing_name(self) -> None:
        variables = {
            "AWS_IOT_THING_NAME_CK_RX65N_01": "fixed thing",
            "AWS_IOT_DEVICE_CERT_PEM_FILE_CK_RX65N_01": "fixed certificate",
            "AWS_IOT_CERT": "certificate of another device",
        }
        certificate = ("fixed certificate", "AWS_IOT_DEVICE_CERT_PEM_FILE_CK_RX65N_01")
        with mock.patch.dict(os.environ, variables, clear=True):
            self.assertEqual(
                (("fixed thing", "AWS_IOT_THING_NAME_CK_RX65N_01"), certificate), bg96.device_without_private_key())
            os.environ["RX65N_BG96_AWS_IOT_THING_NAME"] = "thing of this run"
            self.assertEqual(
                (("thing of this run", "RX65N_BG96_AWS_IOT_THING_NAME"), certificate), bg96.device_without_private_key())


if __name__ == "__main__":
    unittest.main()
