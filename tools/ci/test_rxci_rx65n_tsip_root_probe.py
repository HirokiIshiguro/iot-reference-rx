from unittest import TestCase, mock

import rx65n_tsip_root_probe as subject


class RootProbeTests(TestCase):
    def test_builds_baseline_without_a_der_variable(self):
        wrapped = [("rootca-sig", b"sig", "fixture"), ("root-signer", b"wrapped", "fixture")]
        with mock.patch.object(subject, "load_payloads", return_value=wrapped) as load:
            baseline = subject.baseline_payloads()
        self.assertEqual(["rootca-sig", "root-signer"], load.call_args.args[0].only)
        self.assertEqual("rootca-der", baseline[0][0])
        self.assertEqual(b"\x30\x82", baseline[0][1][:2])
        self.assertEqual(wrapped, baseline[1:])

    def test_checks_positive_negative_and_candidate_then_restores(self):
        baseline = [("rootca-sig", b"sig", "fixture"),
                    ("rootca-der", b"der", "fixture"),
                    ("root-signer", b"wrapped", "fixture")]
        for candidate in (0, 4):
            with self.subTest(candidate=candidate), \
                 mock.patch.object(subject, "provision_slot") as upload, \
                 mock.patch.object(subject, "send_command",
                                   side_effect=[f"TSIP ROOT VERIFY: {code}\r\n" for code in (0, 4, candidate)]):
                got = subject.probe(object(), baseline, b"lan-ca", b"lan-sig")
                self.assertEqual(candidate == 0, got["lanbench_signature_valid"])
                self.assertEqual(
                    [("rootca-sig", b"sig"), ("rootca-der", b"der"), ("root-signer", b"wrapped"),
                     ("rootca-sig", b"rig"), ("rootca-der", b"lan-ca"), ("rootca-sig", b"lan-sig"),
                     ("rootca-der", b"der"), ("rootca-sig", b"sig")],
                    [call.args[1:3] for call in upload.call_args_list])

    def test_report_is_not_a_rejection_when_driver_was_never_called(self):
        with self.assertRaisesRegex(RuntimeError, "did not reach the driver"):
            subject.verdict("TSIP ROOT VERIFY: setup failed\r\n")
