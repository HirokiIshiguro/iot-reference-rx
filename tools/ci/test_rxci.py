"""Tests for the planning logic of tools/ci/rxci.py."""
import os
import json
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxci  # noqa: E402

if sys.platform == "linux":
    import fcntl

    import rxci_aws
    import rxci_board


def registry(ready=()):
    data = rxci.load_registry()
    for test in data["tests"]:
        test["ready"] = test["name"] in ready
    return data


class RegistryTests(unittest.TestCase):
    def test_release_set_is_three_boards_times_twelve(self):
        tests = rxci.load_registry()["tests"]
        self.assertEqual(len(tests), 36)
        self.assertEqual(len({test["name"] for test in tests}), 36)
        self.assertEqual(len({test["id"] for test in tests}), 36)
        for board in ("rx72n", "rx65n", "rx671"):
            self.assertEqual(sum(test["board"] == board for test in tests), 12)

    def test_test_numbers_are_fixed_in_tests_json(self):
        """Test numbers are IREF-<key>-<3 digits>, one per test, and never derived from the axes."""
        data = rxci.load_registry()
        names = {test["name"] for test in data["tests"]}
        self.assertEqual(set(data["ids"]), names)
        for test in data["tests"]:
            key = {"mqtt": "MQTT", "ota": "OTA", "fleet": "FLEET"}[test["feature"]]
            self.assertRegex(test["id"], rf"^IREF-{key}-\d{{3}}$")
        for feature in ("mqtt", "ota", "fleet"):
            numbers = sorted(int(test["id"][-3:]) for test in data["tests"] if test["feature"] == feature)
            self.assertEqual(numbers, list(range(1, 13)))
        fixed = {test["name"]: test["id"] for test in data["tests"]}
        self.assertEqual(fixed["rx72n:sw:tls12:mqtt"], "IREF-MQTT-001")
        self.assertEqual(fixed["rx65n:sw:tls12:ota"], "IREF-OTA-005")
        self.assertEqual(fixed["rx671:tsip:tls13:fleet"], "IREF-FLEET-012")

    def test_a_test_without_a_number_stops_the_plan(self):
        path = Path(rxci.HERE / "tests.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["ids"]["rx72n:sw:tls12:mqtt"]
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "tests.json"
            copy.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(SystemExit):
                rxci.load_registry(copy)

    def test_software_build_is_shared_between_tls_versions(self):
        data = rxci.load_registry()
        tests = {test["name"]: test for test in data["tests"]}
        self.assertEqual(rxci.build_variant(tests["rx72n:sw:tls12:mqtt"], data),
                         rxci.build_variant(tests["rx72n:sw:tls13:mqtt"], data))
        self.assertNotEqual(rxci.build_variant(tests["rx72n:tsip:tls12:mqtt"], data),
                            rxci.build_variant(tests["rx72n:tsip:tls13:mqtt"], data))

    def test_rx671_software_build_depends_on_the_tls_version(self):
        data = rxci.load_registry()
        tests = {test["name"]: test for test in data["tests"]}
        self.assertEqual(rxci.build_variant(tests["rx671:sw:tls12:mqtt"], data), "rx671/software-tls12/app")
        self.assertEqual(rxci.build_variant(tests["rx671:sw:tls13:mqtt"], data), "rx671/software-tls13/app")


class PlanTests(unittest.TestCase):

    def test_a_test_job_may_wait_for_its_board_without_losing_test_time(self):
        name = "rx65n:tsip:tls13:ota"
        jobs, _ = rxci.child_pipeline(registry([name]), "check", "^rx65n:tsip:tls13:ota$", 1)
        minutes = int(jobs[name]["timeout"].split()[0])
        self.assertEqual(jobs[name]["timeout"], f"{minutes} minutes")
        self.assertEqual(minutes * 60, rxci.LOCK_WAIT_SECONDS + rxci.TEST_SECONDS)
        self.assertGreaterEqual(rxci.TEST_SECONDS, 2400)

    def test_a_build_job_may_wait_for_memory_without_losing_build_time(self):
        ready = registry(["rx72n:sw:tls13:mqtt", "rx671:sw:tls13:ota", "rx671:tsip:tls13:ota", "rx671:sw:tls13:mqtt"])
        jobs, _ = rxci.child_pipeline(ready, "build", "", 1)
        limits = {name.removeprefix("build "): job["timeout"] for name, job in jobs.items() if name.startswith("build ")}
        self.assertEqual(limits["rx72n/software/app"], "80 minutes")
        self.assertEqual(limits["rx671/common"], "110 minutes")
        ota = {limit for variant, limit in limits.items() if variant.startswith("rx671/") and variant.endswith("/ota")}
        self.assertEqual(ota, {"170 minutes"})

    def test_rx671_build_steps_allow_the_wait_of_every_e2studio_start(self):
        import rxci_build

        wait = rxci.START_WAIT_SECONDS
        # Limits of the steps without the waits: provisioner and boot loader; boot loader and the three OTA images.
        for variant, own in (("rx671/common", 1800 + 900), ("rx671/software-tls13/ota", 900 + 3000)):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(rxci_build, "workspace", return_value=Path(folder) / "work"), \
                    mock.patch.object(rxci_build, "ROOT", Path(folder)), \
                    mock.patch.object(rxci_build, "publish"), mock.patch.object(rxci_build, "cleanup"), \
                    mock.patch.object(rxci_build, "run") as run:
                rxci_build.build_from_source(registry(), variant, Path(folder) / "out")
                limit = sum(call.kwargs["timeout"] for call in run.call_args_list)
                self.assertEqual(limit, own + rxci.e2studio_starts(variant) * wait)

    def test_check_profile_has_no_build_and_no_test(self):
        jobs, summary = rxci.child_pipeline(registry(), "check", "", 1)
        self.assertEqual(summary["builds"], [])
        self.assertEqual(summary["tests"], [])
        self.assertIn("check", jobs)

    def test_one_test_pulls_only_its_build(self):
        name = "rx671:sw:tls12:mqtt"
        jobs, summary = rxci.child_pipeline(registry([name, "rx72n:sw:tls12:mqtt"]), "check", "^rx671:sw:tls12:mqtt$", 1)
        self.assertEqual(summary["tests"], [name])
        self.assertEqual(summary["builds"], ["rx671/common", "rx671/software-tls12/app"])
        self.assertEqual(jobs[name]["needs"], [{"job": "build rx671/common", "artifacts": True},
                                               {"job": "build rx671/software-tls12/app", "artifacts": True}])

    def test_repeat_makes_one_job_per_run_and_one_build(self):
        name = "rx72n:sw:tls12:mqtt"
        jobs, summary = rxci.child_pipeline(registry([name]), "check", "^rx72n:sw:tls12:mqtt$", 3)
        runs = [job for job in jobs if job.startswith(name)]
        self.assertEqual(runs, [f"{name} #1", f"{name} #2", f"{name} #3"])
        self.assertEqual(summary["builds"], ["rx72n/common", "rx72n/software/app"])

    def test_two_tls_versions_of_software_share_every_build(self):
        ready = ["rx72n:sw:tls12:mqtt", "rx72n:sw:tls13:mqtt"]
        _, summary = rxci.child_pipeline(registry(ready), "full", "", 1)
        self.assertEqual(summary["builds"], ["rx72n/common", "rx72n/software/app"])

    def test_tests_of_one_board_share_one_resource_group(self):
        ready = ["rx72n:sw:tls12:mqtt", "rx72n:sw:tls13:mqtt", "rx671:sw:tls12:mqtt"]
        jobs, _ = rxci.child_pipeline(registry(ready), "full", "", 1)
        self.assertEqual(jobs[ready[0]]["resource_group"], jobs[ready[1]]["resource_group"])
        self.assertNotEqual(jobs[ready[0]]["resource_group"], jobs[ready[2]]["resource_group"])

    def test_full_runs_ready_tests_and_reports_the_rest(self):
        ready = ["rx72n:sw:tls12:mqtt"]
        _, summary = rxci.child_pipeline(registry(ready), "full", "", 1)
        self.assertEqual(summary["tests"], ready)
        self.assertEqual(len(summary["not_implemented"]), 35)

    def test_selecting_only_unimplemented_tests_is_an_error(self):
        with self.assertRaises(SystemExit):
            rxci.child_pipeline(registry(), "check", "^rx65n:tsip:tls13:fleet$", 1)

    def test_doctor_profile_visits_every_runner_with_an_id_token(self):
        jobs, summary = rxci.child_pipeline(registry(), "doctor", "", 1)
        doctors = {name: job for name, job in jobs.items() if name.startswith("doctor: ")}
        self.assertEqual(len(doctors), 5)
        self.assertEqual(summary["tests"], [])
        for job in doctors.values():
            self.assertIn("GITLAB_OIDC_TOKEN", job["id_tokens"])
            self.assertNotIn("resource_group", job)

    def test_pipeline_with_tests_ends_with_a_sweep_that_always_runs(self):
        jobs, _ = rxci.child_pipeline(registry(["rx65n:sw:tls12:mqtt"]), "check", "^rx65n:sw:tls12:mqtt$", 1)
        self.assertEqual(jobs["sweep"]["rules"], [{"when": "always"}])
        self.assertEqual(jobs["sweep"]["stage"], jobs["stages"][-1])
        self.assertIn("GITLAB_OIDC_TOKEN", jobs["sweep"]["id_tokens"])
        self.assertFalse(jobs["sweep"]["interruptible"])
        self.assertEqual([], jobs["sweep"]["dependencies"])
        without_tests, _ = rxci.child_pipeline(registry(), "check", "", 1)
        self.assertNotIn("sweep", without_tests)

    def test_rx671_mqtt_pipelines_do_not_require_the_aws_control_plane(self):
        names = ["rx671:sw:tls12:mqtt", "rx671:tsip:tls12:mqtt"]
        jobs, _ = rxci.child_pipeline(registry(names), "full", "^rx671:(sw|tsip):tls12:mqtt$", 1)
        self.assertNotIn("sweep", jobs)
        for name in names:
            self.assertNotIn("id_tokens", jobs[name])
            self.assertFalse(jobs[name]["interruptible"])

    def test_every_job_has_rules_so_a_merge_request_pipeline_gets_jobs(self):
        names = ["rx72n:sw:tls12:mqtt", "rx65n:sw:tls12:mqtt"]
        for profile, pattern in (("build", ""), ("full", ""), ("doctor", ""), ("check", "^rx72n:sw:tls12:mqtt$")):
            jobs, _ = rxci.child_pipeline(registry(names), profile, pattern, 2)
            for name, job in jobs.items():
                if name in ("stages", "workflow", "default"):
                    continue
                self.assertNotIn("when", job, name)
                self.assertEqual(len(job["rules"]), 1, name)
                expected = "always" if name == "sweep" else "on_success"
                self.assertEqual(job["rules"][0], {"when": expected}, name)

    def test_hand_started_pipeline_is_not_cancelled_by_newer_commits(self):
        name = "rx72n:sw:tls12:mqtt"
        kept, _ = rxci.child_pipeline(registry([name]), "check", "^rx72n:sw:tls12:mqtt$", 1, keep=True)
        self.assertEqual(kept["workflow"]["auto_cancel"]["on_new_commit"], "none")
        self.assertFalse(kept["default"]["interruptible"])
        normal, _ = rxci.child_pipeline(registry([name]), "build", "", 1)
        self.assertEqual(normal["workflow"]["auto_cancel"]["on_new_commit"], "interruptible")
        self.assertTrue(normal["default"]["interruptible"])
        self.assertNotIn("interruptible", normal["build rx72n/software/app"])
        full, _ = rxci.child_pipeline(registry([name]), "full", "", 1)
        self.assertFalse(full[name]["interruptible"])
        self.assertNotIn("sweep", full)
        self.assertNotIn("id_tokens", full[name])

    def test_ota_needs_the_normal_application_and_the_candidate(self):
        name = "rx72n:sw:tls12:ota"
        jobs, summary = rxci.child_pipeline(registry([name]), "check", "^rx72n:sw:tls12:ota$", 1)
        self.assertEqual(summary["builds"], ["rx72n/common", "rx72n/software/app", "rx72n/software/ota"])
        self.assertEqual([need["job"] for need in jobs[name]["needs"]],
                         ["build rx72n/common", "build rx72n/software/app", "build rx72n/software/ota"])

    def test_rx671_ota_needs_only_its_bundle(self):
        name = "rx671:sw:tls13:ota"
        jobs, summary = rxci.child_pipeline(registry([name]), "check", "^rx671:sw:tls13:ota$", 1)
        self.assertEqual(summary["builds"], ["rx671/software-tls13/ota"])
        self.assertEqual([need["job"] for need in jobs[name]["needs"]], ["build rx671/software-tls13/ota"])

    def test_tsip_builds_are_per_tls_version(self):
        names = ["rx72n:tsip:tls12:ota", "rx72n:tsip:tls13:ota"]
        jobs, summary = rxci.child_pipeline(registry(names), "check", "^rx72n:tsip:", 1)
        self.assertEqual(summary["builds"], ["rx72n/common", "rx72n/tsip-tls12/app", "rx72n/tsip-tls12/ota",
                                             "rx72n/tsip-tls13/app", "rx72n/tsip-tls13/ota"])
        self.assertEqual([need["job"] for need in jobs[names[1]]["needs"]],
                         ["build rx72n/common", "build rx72n/tsip-tls13/app", "build rx72n/tsip-tls13/ota"])

    def test_build_job_leaves_dependencies_to_the_build_and_passes_rebuild(self):
        name = "rx72n:sw:tls12:mqtt"
        jobs, _ = rxci.child_pipeline(registry([name]), "check", "^rx72n:sw:tls12:mqtt$", 1)
        variables = jobs["build rx72n/software/app"]["variables"]
        self.assertEqual(variables["GIT_SUBMODULE_STRATEGY"], "none")
        self.assertEqual(variables["RXCI_REBUILD"], "0")
        jobs, _ = rxci.child_pipeline(registry([name]), "check", "^rx72n:sw:tls12:mqtt$", 1, rebuild=True)
        self.assertEqual(jobs["build rx72n/software/app"]["variables"]["RXCI_REBUILD"], "1")

    def test_build_inputs_ignore_pipeline_files_and_keep_no_credentials(self):
        import rxci_build

        full = rxci.load_registry()
        key = rxci_build.cache_key(full, "rx72n/software/app")
        self.assertEqual(len(key), 40)
        self.assertNotEqual(key, rxci_build.cache_key(full, "rx72n/software/ota"))
        self.assertEqual(rxci_build.cache_key(full, "rx671/software-tls12/app"), "")
        self.assertEqual(rxci_build.cache_key(full, "rx671/software-tls12/fleet"), "")
        self.assertNotEqual(rxci_build.cache_key(full, "rx671/software-tls12/ota"), "")

    def test_builds_are_spread_over_the_lanes(self):
        names = ["rx72n:sw:tls12:mqtt", "rx72n:sw:tls12:fleet", "rx72n:sw:tls12:ota"]
        jobs, summary = rxci.child_pipeline({**registry(names), "build_lanes": 3}, "check", "^rx72n:sw:tls12:", 1)
        groups = [jobs[f"build {variant}"]["resource_group"] for variant in summary["builds"]]
        self.assertEqual(len(groups), 4)
        self.assertEqual(sorted(set(groups)), ["windows-ccrx-build-1", "windows-ccrx-build-2", "windows-ccrx-build-3"])

    def test_rx72n_compatibility_build_is_in_mr_and_hardware_is_opt_in(self):
        data = rxci.load_registry()
        name = "rx72n:compat:tls12:mqtt"
        build = "build rx72n/compat-tls12/app"
        jobs, _ = rxci.child_pipeline(data, "build", "", 1)
        self.assertIn(build, jobs)
        self.assertNotIn(name, jobs)
        for profile in ("smoke", "full"):
            jobs, _ = rxci.child_pipeline(data, profile, "", 1)
            self.assertNotIn(name, jobs)
            self.assertNotIn(build, jobs)
        jobs, summary = rxci.child_pipeline(data, "build", f"^{name}$", 1)
        self.assertIn(build, jobs)
        self.assertNotIn(name, jobs)
        self.assertEqual(summary["tests"], [])
        jobs, summary = rxci.child_pipeline(data, "full", f"^{name}$", 1)
        self.assertEqual(summary["tests"], [name])
        self.assertIn(build, [need["job"] for need in jobs[name]["needs"]])
        self.assertFalse(jobs[name]["interruptible"])

    def test_unknown_pattern_is_an_error(self):
        with self.assertRaises(SystemExit):
            rxci.child_pipeline(registry(), "check", "^no-such-test$", 1)


class BoardInstallRangesTests(unittest.TestCase):
    def test_board_erase_ranges_preserve_each_bootloader(self):
        import importlib
        import types
        from unittest.mock import patch

        with patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl")}):
            board_module = importlib.import_module("rxci_board")
            data = rxci.load_registry()
            for name, expected in {
                "rx671": ((0xFFE00000, 0xFFEEFFFF), (0xFFF00000, 0xFFFEFFFF)),
                "rx65n": ((0xFFE00000, 0xFFEEFFFF), (0xFFF00000, 0xFFFEFFFF)),
                "rx72n": ((0xFFC00000, 0xFFDEFFFF), (0xFFE00000, 0xFFFEFFFF)),
            }.items():
                with self.subTest(board=name):
                    board = board_module.Board(data, name)
                    self.assertEqual(expected, board.rfp.install_ranges)
                    command = board.rfp.erase_ota_install_areas_command()
                    for start, end in expected:
                        self.assertIn(f"{start:08X},{end:08X}", command)


@unittest.skipUnless(sys.platform == "linux", "Requires Linux flock and /proc/self/fdinfo")
class BoardLeaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.registry = rxci.load_registry()
        self.test_case = next(t for t in self.registry["tests"] if t["name"] == "rx72n:sw:tls12:mqtt")

    def board(self):
        board = rxci_board.Board(self.registry, "rx72n")
        board.target = {
            **board.target,
            "hostname": socket.gethostname(),
            "bench_lock": str(self.root / "board.lock"),
            "rfp_lock": str(self.root / "rfp.lock"),
            "owner_file": str(self.root / "owner.json"),
        }
        self.addCleanup(lambda: board._lock.close() if board._lock else None)
        return board

    def test_competing_lock_prevents_cleanup_from_touching_the_board(self):
        board = self.board()
        logs = self.root / "logs"
        with open(board.target["bench_lock"], "a") as benchmark_lock:
            fcntl.flock(benchmark_lock, fcntl.LOCK_EX)
            with mock.patch.object(rxci_board, "Board", return_value=board), \
                 mock.patch.object(board, "park") as park, \
                 mock.patch.object(rxci_aws, "sweep", return_value=[]) as sweep:
                rxci_board.finish_test(self.registry, self.test_case, logs, mock.Mock())
            park.assert_not_called()
            sweep.assert_not_called()
        board._lock.close()
        self.assertTrue(board.try_lock())
        board.check_rx72n_lease()

    def test_recipe_starts_only_after_competing_lock_is_released(self):
        board = self.board()
        logs = self.root / "logs"
        recipe = mock.Mock()
        with open(board.target["bench_lock"], "a") as benchmark_lock:
            fcntl.flock(benchmark_lock, fcntl.LOCK_EX)

            def release_benchmark_lock(_seconds):
                recipe.assert_not_called()
                fcntl.flock(benchmark_lock, fcntl.LOCK_UN)

            with mock.patch.object(rxci_board, "Board", return_value=board), \
                 mock.patch.dict(rxci_board.RECIPES, {("rx72n", "mqtt"): recipe}), \
                 mock.patch.object(rxci_board.signal, "signal"), \
                 mock.patch.object(rxci_board.time, "sleep", side_effect=release_benchmark_lock) as wait:
                self.assertEqual(rxci_board.run_test(self.registry, self.test_case, [], logs), 0)
        wait.assert_called_once()
        recipe.assert_called_once()
        self.assertTrue((logs / "finished").is_file())

    def test_retained_hardware_state_blocks_test_and_after_script(self):
        for filename, message in (("owner.json", "hardware owner"), ("rfp.lock.unsafe.json", "unsafe sentinel")):
            with self.subTest(filename=filename):
                board = self.board()
                record = self.root / filename
                record.write_text(json.dumps({"test": "retained"}), encoding="utf-8")
                try:
                    logs = self.root / filename.replace(".json", "-logs")
                    with mock.patch.object(rxci_board, "Board", return_value=board), \
                         mock.patch.dict(rxci_board.RECIPES, {("rx72n", "mqtt"): mock.Mock()}) as recipes, \
                         mock.patch.object(board, "rest") as rest, \
                         mock.patch.object(board, "park") as park, \
                         mock.patch.object(rxci_board.signal, "signal"), \
                         mock.patch.object(rxci_aws, "sweep", return_value=[]) as sweep:
                        self.assertEqual(rxci_board.run_test(self.registry, self.test_case, [], logs), 1)
                        self.assertIn(message, (logs / "junit.xml").read_text(encoding="utf-8"))
                        self.assertFalse((logs / "finished").exists())
                        recipes[("rx72n", "mqtt")].assert_not_called()
                        rest.assert_not_called()
                        board._lock.close()
                        rxci_board.finish_test(self.registry, self.test_case, logs, mock.Mock())
                    park.assert_not_called()
                    sweep.assert_not_called()
                    self.assertTrue(record.is_file())
                finally:
                    if board._lock:
                        board._lock.close()
                    record.unlink()


class BoardRfpLimitTests(unittest.TestCase):
    """An rfp-cli call on a Raspberry Pi first waits for the host-wide lock, then runs the command itself."""

    def board_module(self):
        import importlib
        import types
        from unittest.mock import patch

        with patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl")}):
            return importlib.import_module("rxci_board")

    def test_one_rfp_call_allows_the_lock_wait_and_the_command(self):
        module = self.board_module()
        self.assertEqual(600, rxci.RFP_HOST_LOCK_WAIT_SECONDS)
        self.assertEqual(300, module.RFP_COMMAND_SECONDS)
        self.assertEqual(900, module.RFP_SECONDS)
        self.assertEqual(module.RFP_SECONDS, module.Board.run.__kwdefaults__["timeout"])

    def test_park_and_install_pass_the_whole_rfp_limit(self):
        from unittest.mock import patch

        module = self.board_module()
        board = module.Board(rxci.load_registry(), "rx671")
        with patch.object(module.subprocess, "run") as run, \
                patch("builtins.print"):
            run.return_value.stdout = ""
            board.park()
        self.assertEqual(module.RFP_SECONDS, run.call_args.kwargs["timeout"])
        with tempfile.TemporaryDirectory() as folder, patch.object(board, "run") as step, \
                patch("builtins.print"):
            board.download(Path(folder) / "app.rsu", Path(folder))
        download, park = step.call_args_list
        self.assertEqual(700 + rxci.RFP_HOST_LOCK_WAIT_SECONDS, download.kwargs["timeout"])
        # The park after the download is a step of its own, with the default limit of one rfp-cli call.
        self.assertEqual("park", park.kwargs["label"])
        self.assertNotIn("timeout", park.kwargs)

    def test_plain_download_parks_the_board_and_the_fleet_observer_does_not(self):
        """The application started by the download must not run into the next step.

        Each later step releases the board with its own reset, which can be late (the host-wide
        rfp-cli lock). The Fleet observer watches the application started by the download itself.
        """
        from unittest.mock import patch

        module = self.board_module()
        board = module.Board(rxci.load_registry(), "rx671")
        order = []
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(board, "run", side_effect=lambda command, **kw: order.append(kw["label"])), \
                patch.object(board, "park", side_effect=lambda: order.append("park")), \
                patch("builtins.print"):
            board.download(Path(folder) / "app.rsu", Path(folder))
            self.assertEqual(["send the signed application over UART", "park"], order)
            order.clear()
            board.download(Path(folder) / "app.rsu", Path(folder), fleet_observer=["observer"])
            self.assertEqual(["install and observe Fleet Provisioning on the UART"], order)

    def test_a_failed_download_does_not_park(self):
        """A failed step stops the test; the board is parked by the end of the test as before."""
        from unittest.mock import patch

        module = self.board_module()
        board = module.Board(rxci.load_registry(), "rx72n")
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(board, "run", side_effect=subprocess.CalledProcessError(1, "download")), \
                patch.object(board, "park") as park, patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                board.download(Path(folder) / "app.rsu", Path(folder))
        park.assert_not_called()

    def test_rx671_wifi_observer_allows_every_reset_attempt(self):
        from unittest.mock import patch

        module = self.board_module()
        registry = rxci.load_registry()
        board = module.Board(registry, "rx671")
        test = {"backend": "sw", "tls": "tls13"}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(module, "install_rx671"), patch.object(module, "erase_application"), \
                patch.object(module.Board, "run") as step:
            module.mqtt_rx671(registry, board, test, [Path(folder), Path(folder)], Path(folder))
        command = [str(part) for part in step.call_args.args[0]]
        reset = float(command[command.index("--reset-timeout") + 1])
        observe = float(command[command.index("--timeout") + 1])
        attempts = int(command[command.index("--startup-retries") + 1]) + 1
        self.assertEqual(rxci.RFP_HOST_LOCK_WAIT_SECONDS + 90, reset)
        self.assertEqual(2, attempts)
        self.assertGreaterEqual(step.call_args.kwargs["timeout"], attempts * (reset + observe))

    def test_rx671_provisioner_allows_the_lock_wait_for_its_four_rfp_calls(self):
        from unittest.mock import patch

        module = self.board_module()
        registry = rxci.load_registry()
        board = module.Board(registry, "rx671")
        variable = board.config["tsip_thing_variable"]
        certificate = board.config["tsip_certificate_variable"]
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {variable: "fixture-thing", certificate: __file__}), \
                patch.object(module, "endpoint", return_value="fixture.invalid"), \
                patch.object(module.Board, "run") as step:
            module.provision_rx671_tsip(registry, board, {"tls": "tls13"}, Path(folder), Path(folder))
        command = [str(part) for part in step.call_args.args[0]]
        rfp = float(command[command.index("--rfp-timeout") + 1])
        self.assertEqual(rxci.RFP_HOST_LOCK_WAIT_SECONDS + 120, rfp)
        self.assertEqual(900 + 4 * rxci.RFP_HOST_LOCK_WAIT_SECONDS, step.call_args.kwargs["timeout"])
        self.assertGreater(step.call_args.kwargs["timeout"], 4 * rfp)


class ObserverResetLimitTests(unittest.TestCase):
    """Each reset or rfp-cli call of an observer allows the host-wide lock wait, and so does its step."""

    def run_recipe(self, name, recipe, test, builds=2):
        import importlib
        import types
        from contextlib import ExitStack
        from unittest.mock import MagicMock, patch

        with patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl")}):
            module = importlib.import_module("rxci_board")
        registry = rxci.load_registry()
        board = module.Board(registry, name)
        environment = {variable: "fixture" for variable in (
            "AWS_IOT_FLEET_PROVISIONING_TEMPLATE_OSS", "AWS_OTA_SERVICE_ROLE_ARN_OSS", "AWS_OTA_S3_BUCKET_OSS",
            "AWS_OTA_SIGNING_PROFILE_RX72N_02")}
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            stack.enter_context(patch.object(module.Board, "install"))
            step = stack.enter_context(patch.object(module.Board, "run"))
            for target in ("install_rx671", "erase_application", "cleanup_ota", "provision_rx671_tsip"):
                stack.enter_context(patch.object(module, target))
            stack.enter_context(patch.object(module, "required_file", return_value=__file__))
            stack.enter_context(patch.object(module, "endpoint", return_value="fixture.invalid"))
            stack.enter_context(patch.object(module, "tsip_thing", return_value=("FIXTURE", "fixture-thing")))
            stack.enter_context(patch.object(rxci, "aws_session", return_value=MagicMock()))
            aws = MagicMock()
            aws.create_thing.return_value = {"certificate": "fixture", "private_key": "fixture"}
            stack.enter_context(patch.dict(sys.modules, {"rxci_aws": aws}))
            stack.enter_context(patch.dict(os.environ, environment))
            getattr(module, recipe)(registry, board, test, [Path(folder)] * builds, Path(folder))
            return module, step.call_args_list, module.install_rx671

    @staticmethod
    def find(calls, label):
        call, = [call for call in calls if call.kwargs.get("label", "").startswith(label)]
        return [str(part) for part in call.args[0]], call.kwargs["timeout"]

    def value(self, command, option):
        return float(command[command.index(option) + 1])

    def test_rx72n_mqtt_fleet_and_ota_observers_reset_once(self):
        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        test = {"backend": "sw", "tls": "tls13"}
        for recipe, builds, label, limit, before in (
                ("mqtt_rx72n", 2, "observe MQTT", 180, 700),
                ("fleet_rx72n", 2, "observe Fleet", 180, 700),
                ("ota_rx72n", 3, "observe the OTA", 300, 1100)):
            with self.subTest(recipe=recipe):
                _, calls, _ = self.run_recipe("rx72n", recipe, test, builds)
                command, timeout = self.find(calls, label)
                self.assertEqual(lock + limit, self.value(command, "--reset-timeout"))
                self.assertNotIn("--app-reset-retries", command)
                self.assertEqual(before + lock, timeout)

    def test_rx65n_fleet_observer_allows_one_reset_per_attempt(self):
        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        _, calls, _ = self.run_recipe("rx65n", "fleet_rx65n", {"backend": "sw", "tls": "tls13"})
        command, timeout = self.find(calls, "observe Fleet")
        attempts = 1 + int(self.value(command, "--app-reset-retries"))
        self.assertEqual(lock + 180, self.value(command, "--reset-timeout"))
        self.assertEqual(1500 + attempts * lock, timeout)

    def test_rx671_fleet_observer_counts_the_download_reset_and_each_retry(self):
        from unittest.mock import patch

        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        module, _, install_rx671 = self.run_recipe("rx671", "fleet_rx671", {"backend": "sw", "tls": "tls13"})
        observer = [str(part) for part in install_rx671.call_args.kwargs["fleet_observer"]]
        retries = int(self.value(observer, "--app-reset-retries"))
        self.assertEqual(module.RX671_FLEET_APP_RESET_RETRIES, retries)
        self.assertEqual(lock + 180, self.value(observer, "--reset-timeout"))
        board = module.Board(rxci.load_registry(), "rx671")
        with tempfile.TemporaryDirectory() as folder, patch.object(board, "run") as step, patch("builtins.print"):
            board.download(Path(folder) / "app.rsu", Path(folder), fleet_observer=observer)
        command = [str(part) for part in step.call_args.args[0]]
        # The reset limit goes to the observer, not to the downloader after "--".
        self.assertLess(command.index("--reset-timeout"), command.index("--"))
        self.assertEqual(2200 + (1 + retries) * lock, step.call_args.kwargs["timeout"])

    def test_rx72n_provisioner_allows_the_lock_wait_for_each_attempt(self):
        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        for recipe, builds, label in (
                ("mqtt_rx72n", 2, "provision the device credentials"),
                ("fleet_rx72n", 2, "provision the claim credentials"),
                ("ota_rx72n", 3, "provision the device credentials")):
            with self.subTest(recipe=recipe):
                _, calls, _ = self.run_recipe("rx72n", recipe, {"backend": "sw", "tls": "tls13"}, builds)
                command, timeout = self.find(calls, label)
                # Each attempt runs the reset command (rfp-cli) once.
                attempts = int(self.value(command, "--attempts"))
                self.assertEqual(3, attempts)
                self.assertEqual(400 + attempts * lock, timeout)

    def test_rx72n_tsip_tls12_mqtt_ends_with_the_refusal_of_an_unverified_server(self):
        label = "refuse a server"
        _, calls, _ = self.run_recipe("rx72n", "mqtt_rx72n", {"backend": "tsip", "tls": "tls12"})
        command, timeout = self.find(calls, label)
        self.assertTrue(calls[-1].kwargs["label"].startswith(label))    # Last: it changes the settings of the board.
        self.assertIn("test_tls_rejection_rx72n.py", command[1])
        # Two cases and the restore, each with two resets (rfp-cli).
        self.assertEqual(3 * (120 + 180 + 2 * rxci.RFP_HOST_LOCK_WAIT_SECONDS), timeout)
        for test in ({"backend": "sw", "tls": "tls12"}, {"backend": "tsip", "tls": "tls13"}):
            _, calls, _ = self.run_recipe("rx72n", "mqtt_rx72n", test)
            self.assertFalse([call for call in calls if call.kwargs.get("label", "").startswith(label)])

    def test_rx65n_bg96_steps_allow_the_lock_wait_for_each_rfp_call(self):
        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        test = {"backend": "sw", "tls": "tls13"}
        _, calls, _ = self.run_recipe("rx65n", "mqtt_rx65n", test)
        command, timeout = self.find(calls, "provision the device credentials")
        self.assertIn("--no-reset-after-provision", command)
        self.assertEqual(400 + lock, timeout)
        _, timeout = self.find(calls, "start the application")
        self.assertEqual(120 + lock, timeout)
        command, timeout = self.find(calls, "observe cellular attach")
        # verify-mqtt starts the application once, then once more per retry.
        self.assertEqual(1500 + (1 + int(self.value(command, "--app-reset-retries"))) * lock, timeout)

        _, calls, _ = self.run_recipe("rx65n", "fleet_rx65n", test)
        _, timeout = self.find(calls, "provision the claim credentials")
        self.assertEqual(400 + lock, timeout)

        _, calls, _ = self.run_recipe("rx65n", "ota_rx65n", test, builds=3)
        command, timeout = self.find(calls, "provision the device credentials")
        self.assertIn("--no-reset-after-provision", command)
        self.assertEqual(400 + lock, timeout)
        _, timeout = self.find(calls, "provision the code signing certificate")
        self.assertEqual(300 + lock, timeout)
        command, timeout = self.find(calls, "observe the OTA")
        # Each attempt resets at its start and once more after the activation.
        self.assertEqual(1100 + 2 * (1 + int(self.value(command, "--app-reset-retries"))) * lock, timeout)

    def test_rx671_ota_observer_allows_the_release_and_each_startup_reset(self):
        lock = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        _, calls, _ = self.run_recipe("rx671", "ota_rx671", {"backend": "tsip", "tls": "tls13"}, builds=1)
        command, timeout = self.find(calls, "observe the OTA")
        resets = int(self.value(command, "--startup-reset-retries"))
        self.assertEqual(lock + 120, self.value(command, "--rfp-timeout"))
        self.assertEqual(1500 + (1 + resets) * lock, timeout)


class BoardRestTests(unittest.TestCase):
    def test_only_the_board_with_a_display_keeps_running_after_a_test(self):
        import importlib
        import types
        from unittest.mock import patch

        with patch.dict(sys.modules, {"fcntl": types.ModuleType("fcntl")}):
            board_module = importlib.import_module("rxci_board")
            data = rxci.load_registry()
            for name, parked in {"rx72n": False, "rx65n": True, "rx671": True}.items():
                with self.subTest(board=name):
                    board = board_module.Board(data, name)
                    calls = []
                    board.park = lambda: calls.append("park")
                    board.rest()
                    self.assertEqual(["park"] if parked else [], calls)


class RetiredVariableTests(unittest.TestCase):
    """A run variable of the old CI stops the plan instead of being ignored."""

    def test_old_run_variables_are_recognised(self):
        environment = {"RX72N_TEST_SCOPE": "mqtt", "PIPELINE_PROFILE": "nightly_matrix", "RUN_RX_IDT": "true",
                       "IDT_SCOPE": "plan", "RX671_WIFI_REQUIRE_TLS_VERSION": "TLSv1.3", "RX72N_TLS_BACKEND": "tsip",
                       "NIGHTLY_RX72N_MULTI_TLS_TEST": "true", "RX65N_BG96_SKIP_HW_TESTS": "true"}
        self.assertEqual(rxci.retired_variables(environment), sorted(environment))

    def test_variables_of_this_ci_and_of_the_runner_are_not_retired(self):
        environment = {"PROFILE": "full", "BOARD": "rx671", "BACKEND": "sw", "TLS": "tls12", "FEATURE": "ota",
                       "REPEAT": "2", "REBUILD": "true", "TEST": "^rx72n:", "KEEP": "true", "CI_PIPELINE_SOURCE": "web",
                       "AWS_ROLE_ARN": "x", "AWS_IOT_ENDPOINT": "x", "RUNNER_TEMP": "x", "E2STUDIO_CLI": "x",
                       "SAFFTI_001_WIFI_SSID": "x", "RX671_TSIP_AWS_IOT_THING_NAME": "x", "GIT_SUBMODULE_STRATEGY": "none"}
        self.assertEqual(rxci.retired_variables(environment), [])

    def test_an_empty_old_variable_does_not_stop_the_plan(self):
        self.assertEqual(rxci.retired_variables({"RX72N_TEST_SCOPE": ""}), [])

    def test_the_plan_stops_and_names_the_variable(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"RX72N_TEST_SCOPE": "mqtt"}):
            with self.assertRaises(SystemExit) as stopped:
                rxci.main(["plan", "--profile", "check"])
        self.assertIn("RX72N_TEST_SCOPE", str(stopped.exception))
        self.assertIn("PROFILE", str(stopped.exception))


class RunVariableTests(unittest.TestCase):
    """The variables of the "New pipeline" page: lists that select tests, and combinations that must stop."""

    def plan(self, *arguments):
        import contextlib
        import io
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                rxci.main(["plan", *arguments, "--output", str(Path(folder) / "child.yml"),
                           "--summary", str(Path(folder) / "plan.json")])
            return json.loads((Path(folder) / "plan.json").read_text(encoding="utf-8"))

    def test_lists_select_the_tests_of_one_board(self):
        summary = self.plan("--profile", "full", "--board", "rx72n")
        self.assertTrue(summary["tests"])
        self.assertTrue(all(name.startswith("rx72n:") for name in summary["tests"]))
        self.assertTrue(all(variant.startswith("rx72n/") for variant in summary["builds"]))

    def test_four_lists_select_exactly_one_test(self):
        summary = self.plan("--profile", "full", "--board", "rx72n", "--backend", "sw", "--tls", "tls12",
                            "--feature", "mqtt", "--repeat", "3")
        self.assertEqual(["rx72n:sw:tls12:mqtt"], summary["tests"])
        self.assertEqual(3, summary["repeat"])

    def test_lists_at_all_leave_the_free_text_selection_alone(self):
        summary = self.plan("--profile", "full", "--test", "^rx65n:sw:tls12:mqtt$")
        self.assertEqual(["rx65n:sw:tls12:mqtt"], summary["tests"])

    def test_a_selection_without_profile_full_stops_with_the_reason(self):
        for profile in ("check", "build", "smoke", "doctor"):
            for selection in (["--board", "rx671"], ["--test", "^rx671:"]):
                with self.subTest(profile=profile, selection=selection):
                    with self.assertRaisesRegex(SystemExit, "only PROFILE=full runs a selection"):
                        self.plan("--profile", profile, *selection)

    def test_lists_and_free_text_together_stop(self):
        with self.assertRaisesRegex(SystemExit, "both select tests"):
            self.plan("--profile", "full", "--board", "rx671", "--test", "^rx72n:")

    def test_a_value_outside_a_list_stops(self):
        for name, value in (("--board", "rx99"), ("--backend", "software"), ("--tls", "tls14"), ("--feature", ""),
                            ("--board", "")):
            with self.subTest(name=name, value=value):
                with self.assertRaisesRegex(SystemExit, "must be one of all"):
                    self.plan("--profile", "full", name, value)

    def test_repeat_without_tests_stops(self):
        with self.assertRaisesRegex(SystemExit, "REPEAT repeats tests"):
            self.plan("--profile", "build", "--repeat", "3")

    def test_another_commit_than_the_requested_one_stops(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"CI_COMMIT_SHA": "a" * 40}):
            with self.assertRaisesRegex(SystemExit, "TEST_COMMIT is b{40}, but this pipeline has a{40}"):
                self.plan("--profile", "check", "--commit", "b" * 40)
            self.plan("--profile", "check", "--commit", "a" * 40)
            self.plan("--profile", "check", "--commit", "")

    def test_the_form_offers_exactly_the_values_the_tool_accepts(self):
        text = (Path(__file__).resolve().parents[2] / ".gitlab-ci.yml").read_text(encoding="utf-8")
        registry = rxci.load_registry()

        def options(name):
            block = text.split(f"\n  {name}:\n", 1)[1].split("\n    description:", 1)[0]
            return re.findall(r'^      - "([^"]*)"$', block, re.M)

        self.assertEqual(list(rxci.PROFILES), options("PROFILE"))
        for name, axis in (("BOARD", "board"), ("BACKEND", "backend"), ("TLS", "tls"), ("FEATURE", "feature")):
            self.assertEqual(["all", *registry["axes"][axis]], options(name))
        self.assertEqual(["true", "false"], options("BENCHMARK"))


class BenchmarkTests(unittest.TestCase):
    def test_prepare_uses_parent_dependency_scope_and_only_marks_success_ready(self):
        import os
        import tempfile
        from unittest.mock import patch

        import rxci_benchmark

        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace)
            commit = "a" * 40
            seed = root / "rxci-bench-src-42"
            ready = seed / ".git/rxci-benchmark-source.ready"

            def checkout(destination, *_args):
                (destination / ".git").mkdir(parents=True)

            with (patch.dict(os.environ, {"CI_PIPELINE_ID": "42", "CI_PROJECT_PATH": "test/project",
                                         "CI_SERVER_URL": "https://example.invalid"}),
                  patch.object(rxci_benchmark, "check_parent", return_value=commit),
                  patch.object(rxci_benchmark, "fetch_source", side_effect=checkout),
                  patch.object(rxci_benchmark, "git"),
                  patch.object(rxci_benchmark.rxci_build, "fetch_source_dependencies") as fetch,
                  patch.object(rxci_benchmark.rxci_build, "init_nested_dependencies") as nested):
                nested.side_effect = RuntimeError("submodule pins failed")
                with self.assertRaisesRegex(RuntimeError, "submodule pins failed"):
                    rxci_benchmark.prepare({"workspace_root": str(root)})
                self.assertFalse(ready.exists())
                nested.side_effect = None
                rxci_benchmark.prepare({"workspace_root": str(root)})
                fetch.assert_called_with(seed, depth=1)
                nested.assert_called_with(seed, verify=True)
                self.assertEqual(commit, ready.read_text(encoding="ascii"))

    def test_recursive_git_status_logs_missing_required_submodule(self):
        import os
        import shutil
        import subprocess
        import tempfile

        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell is required for the dependency helper")
        helper = Path(__file__).resolve().parents[2] / "tools/rx_e2studio_cli.ps1"
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                subprocess.run(["git", *args], cwd=directory, check=True, capture_output=True)

            git("init", "-q")
            (Path(directory) / ".gitmodules").write_text(
                '[submodule "checked"]\n path = expected\n url = https://example.invalid/expected\n',
                encoding="utf-8",
            )
            git("add", ".gitmodules")
            git("update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},expected")
            env = {**os.environ, "RXCI_TEST_REPO": directory, "RXCI_TEST_HELPER": str(helper)}
            command = [pwsh, "-NoProfile", "-Command",
                       ". $env:RXCI_TEST_HELPER; Assert-RxSubmodulePins "
                       "-Repository $env:RXCI_TEST_REPO -Recursive"]
            missing = subprocess.run(command, env=env, text=True, capture_output=True)
            self.assertNotEqual(0, missing.returncode)
            self.assertIn(f"-{'a' * 40} expected", missing.stderr)
            git("config", "submodule.checked.update", "none")
            allowed = subprocess.run(command, env=env, text=True, capture_output=True)
            self.assertEqual(0, allowed.returncode, allowed.stderr)

    def test_221_observer_uses_the_pinned_yaml_timeout(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        import rxci_benchmark_profiles

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            board = SimpleNamespace(uart="fixture", baud=115200, reset_command=lambda: "fixture reset")
            for seconds in (300, 360):
                with self.subTest(seconds=seconds):
                    (repo / ".gitlab-ci.yml").write_text(
                        f'variables:\n  RX671_BENCHMARK_TIMEOUT_SECONDS: "{seconds}"\n'
                        '  RX671_TSIP_PROVISION_TIMEOUT_SECONDS: "30"\n'
                        '  RX671_TSIP_PROVISION_CHUNK_SIZE: "128"\n', encoding="utf-8",
                    )
                    with patch.object(rxci_benchmark_profiles, "invoke") as invoke:
                        rxci_benchmark_profiles.measure_rx671(repo, repo, board, 221, "tcp", {}, 9)
                    observer = invoke.call_args.args[1]
                    self.assertEqual(str(seconds), observer[observer.index("--timeout") + 1])
                    self.assertEqual(seconds + 30, invoke.call_args.kwargs["timeout"])
                    provision = invoke.call_args_list[0].args[1]
                    self.assertEqual("30", provision[provision.index("--timeout") + 1])
                    self.assertEqual("128", provision[provision.index("--chunk-size") + 1])

    def test_178_named_timeout_keeps_the_upstream_monitor_grace(self):
        import tempfile

        from rxci_benchmark_profiles import set_rx72n_observation_timeout

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            path = repo / "tools/measure.py"
            path.parent.mkdir()
            path.write_text(
                'MEASUREMENT_TIMEOUT_SECONDS = 30 * 60\n'
                'args = ["--timeout", str(MEASUREMENT_TIMEOUT_SECONDS)]\n'
                'monitor.wait(timeout=MEASUREMENT_TIMEOUT_SECONDS + 10)\n',
                encoding="utf-8",
            )
            set_rx72n_observation_timeout(repo, 2500)
            contents = path.read_text(encoding="utf-8")
            self.assertIn("MEASUREMENT_TIMEOUT_SECONDS = 2500", contents)
            self.assertIn("monitor.wait(timeout=MEASUREMENT_TIMEOUT_SECONDS + 10)", contents)

    def test_178_budget_counts_all_phases_and_updates_both_observer_timeouts(self):
        import tempfile

        from rxci_benchmark_profiles import rx72n_observation_seconds, set_rx72n_observation_timeout

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            firmware = repo / ("Projects/aws_ether_rx72n_envision_kit/e2studio_ccrx/"
                               "src/application_code/network_benchmark.c")
            firmware.parent.mkdir(parents=True)
            firmware.write_text(
                "#define LANBENCH_START_DELAY_MS ( 5000U )\n"
                "#define LANBENCH_SOCKET_TIMEOUT_MS ( 30000U )\n"
                "#define LANBENCH_CPU_QUIET_WINDOW_MS ( 1000U )\n", encoding="utf-8")
            summary = repo / "tools/ci/summarize_lanbench.py"
            summary.parent.mkdir(parents=True)
            conditions = {str(n): str(n) for n in range(6)}
            summary.write_text(f"SINGLE_CONDITIONS = {conditions!r}\nDUAL_CONDITIONS = {conditions!r}\n",
                               encoding="utf-8")
            measure = repo / "tools/measure.py"
            measure.write_text(
                'arguments = ["--timeout", "1200", "--log", str(uart_log)]\n'
                'monitor.wait(timeout=1210)\n', encoding="utf-8")
            manifest = {"measurement_settings": {"NETWORK_BENCH_WARMUP_RUNS": 1,
                                                 "NETWORK_BENCH_MEASURED_RUNS": 5}}
            seconds = rx72n_observation_seconds(repo, manifest)
            self.assertEqual(3437, seconds)
            set_rx72n_observation_timeout(repo, seconds)
            script = measure.read_text(encoding="utf-8")
            self.assertIn('"--timeout", "3437"', script)
            self.assertIn("monitor.wait(timeout=3447)", script)
            manifest["measurement_settings"]["NETWORK_BENCH_MEASURED_RUNS"] = 6
            self.assertEqual(3989, rx72n_observation_seconds(repo, manifest))

    def test_headless_compile_outputs_the_wrapper_and_compiler_errors(self):
        from contextlib import redirect_stdout
        import io
        import tempfile
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            (repo / "compile.log").write_text("build adapter failed\n", encoding="utf-8")
            (repo / "rx671_wifi_e2studio_build.log").write_text(
                'source.c: CTEST compile error\nWHD passphrase: fixture-secret\n', encoding="utf-8",
            )
            with (patch.object(profiles, "invoke", side_effect=RuntimeError("compile failed (exit 1)")),
                  redirect_stdout(io.StringIO()) as console,
                  self.assertRaisesRegex(RuntimeError, "compile failed")):
                profiles.invoke_compile(repo, ["fixture"], env={"SAFFTI_001_WIFI_PASSPHRASE": "fixture-secret"})
            self.assertIn("build adapter failed", console.getvalue())
            self.assertIn("source.c: CTEST compile error", console.getvalue())
            self.assertNotIn("fixture-secret", console.getvalue())

    def test_rx671_tsip_preserves_measured_rates_at_the_parent_floor(self):
        from rxci_benchmark import measured_speeds

        registry = rxci.load_registry()
        for variant, transport, direction, rate in (
            ("tcp", "TCP", "SOURCE", 24112),
            ("tls-sink", "TLS", "SINK", 27333),
            ("tls-sink", "TLS", "SINK", 21000),
        ):
            with self.subTest(variant=variant, rate=rate):
                entry = {"project_id": 221, "variant": variant, "conditions":
                         ["BENCH-25", "BENCH-27"] if variant == "tcp" else ["BENCH-29"]}
                rows = [{"transport": transport, "direction": direction, "kbps": rate}]
                if variant == "tcp":
                    rows.insert(0, {"transport": "TCP", "direction": "SINK", "kbps": 32000})
                summary = {"firmware_pass_marker": True, "passed": False, "measurements": rows,
                           "errors": [f"{transport} {direction} kbps={rate} below floor=30000"]}
                speeds, errors = measured_speeds(registry, entry, summary)
                self.assertEqual(rate, speeds[-1]["value"])
                self.assertEqual(22000, speeds[-1]["minimum_kbps"])
                self.assertEqual(rate < 22000, bool(errors))
                summary["errors"].append("missing firmware PASS marker")
                with self.assertRaisesRegex(ValueError, "complete passing firmware run"):
                    measured_speeds(registry, entry, summary)

    def test_221_dual_aggregate_and_fairness_floors_are_preserved(self):
        from rxci_benchmark import measured_speeds

        registry = rxci.load_registry()
        entry = {"project_id": 221, "variant": "lanbench-tls12-dual", "conditions": ["BENCH-30", "BENCH-32"]}
        errors = ["dual aggregate_kbps=22500 below floor=23000", "dual fairness=850 below floor=900"]
        summary = {"firmware_pass_marker": True, "passed": False, "errors": errors,
                   "dual_phases": {
                       "TLS_SOURCE": {"condition": "BENCH-32", "aggregate_kbps": {"median": 22500},
                                      "fairness_x10000": {"median": 9935}},
                       "TLS_SINK": {"condition": "BENCH-30", "aggregate_kbps": {"median": 35000},
                                    "fairness_x10000": {"median": 9999}},
                   }}
        speeds, failures = measured_speeds(registry, entry, summary)
        self.assertEqual([35000, 22500], [row["value"] for row in speeds])
        self.assertEqual([0.9999, 0.9935], [row["fairness"] for row in speeds])
        self.assertEqual(errors, failures)

        summary["dual_phases"].pop("TLS_SOURCE")
        with self.assertRaisesRegex(ValueError, "does not match the BENCH conditions"):
            measured_speeds(registry, entry, summary)

    def test_record_exports_the_rate_before_reporting_a_floor_failure(self):
        import json
        import tempfile
        from unittest.mock import patch

        import rxci_benchmark

        registry = rxci.load_registry()
        entry = next(e for e in registry["benchmarks"] if e["project_id"] == 221)
        commit = "a" * 40
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            rxci_benchmark.write_json(output / "measurement/results.json", {
                "parent_sha": commit, "benchmark_sha": entry["commit"],
                "speeds": [
                    {"value": 21000 if condition == "BENCH-29" else 30000,
                     "unit": "kbps", "minimum_kbps": 22000}
                    for condition in entry["conditions"]
                ],
                "floor_failures": ["BENCH-29 kbps=21000 below floor=22000"],
            })
            with (patch.object(sys, "argv", ["rxci_benchmark.py", "record", entry["name"]]),
                  patch.dict("os.environ", {"CI_PIPELINE_ID": "12"}),
                  patch.object(rxci_benchmark, "paths", return_value=(output, output)),
                  patch.object(rxci_benchmark, "check_parent", return_value=commit),
                  self.assertRaisesRegex(SystemExit, "below floor=22000")):
                rxci_benchmark.main()
            rows = json.loads((output / "records.json").read_text(encoding="utf-8"))
            self.assertEqual(entry["conditions"], [row["condition"] for row in rows])
            self.assertEqual(21000, next(row["value"] for row in rows if row["condition"] == "BENCH-29"))
            jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx671"])
            self.assertEqual("always", jobs[f"record benchmark {entry['name']}"]["artifacts"]["when"])

    def test_221_lan_build_omits_only_the_child_mqtt_configuration_selectors(self):
        import os
        import tempfile
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / ".gitlab-ci.yml").write_text(
                'variables:\n'
                '  PROJECT_REL_PATH: "application"\n'
                '  PROJECT_NAME: "fixture"\n'
                '  RX671_BENCHMARK_HOST: "fixture.invalid"\n'
                '  RX671_BENCHMARK_BYTES: "4096"\n'
                '  RX671_BENCHMARK_START_DELAY_MS: "1000"\n', encoding="utf-8",
            )
            parent = repo / "parent"
            compiler = parent / "tools/build_headless_rx671_wifi.ps1"
            compiler.parent.mkdir(parents=True)
            compiler.write_text('param(\n    [int]$E2StudioTimeoutSeconds = 900,\n    [int]$Other = 2\n)\n',
                                encoding="utf-8")
            selectors = {name: "fixture" for name in (
                "RX671_EK_AWS_IOT_CERT_PEM", "RX671_EK_AWS_IOT_CERT_PEM_FILE",
                "AWS_IOT_CERT_PEM", "AWS_IOT_CERT_FILE",
            )}
            settings = {**selectors, **dict.fromkeys(profiles.WIFI, "fixture"),
                        "RX671_EK_AWS_IOT_PRIVATE_KEY_PEM": "fixture-key-file"}
            with (patch.dict(os.environ, settings),
                  patch.object(profiles, "invoke") as invoke,
                  patch.object(profiles, "sign") as sign):
                profiles.build_firmware(repo, repo / "parent", repo / "firmware",
                                        {"project_id": 221, "variant": "tcp", "board": "rx671"},
                                        {"workspace_root": temporary, "e2studio_cli": "fixture"})
                env = invoke.call_args.kwargs["env"]
                self.assertTrue(selectors.keys().isdisjoint(env))
                self.assertTrue(selectors.keys() <= os.environ.keys())
                self.assertEqual("fixture-key-file", os.environ["RX671_EK_AWS_IOT_PRIVATE_KEY_PEM"])
                self.assertEqual("fixture", env["RX671_EK_WIFI_SSID"])
                command = invoke.call_args.args[1]
                self.assertEqual("tcp", command[command.index("-Profile") + 1])
                self.assertEqual("900", command[command.index("-E2StudioTimeoutSeconds") + 1])
                self.assertEqual(repo / "application/HardwareDebug/fixture.mot", sign.call_args.args[1])

    def test_212_build_uses_the_parent_compiler_timeout_and_no_aws_certificate(self):
        import os
        import tempfile
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            values = {"PROJECT_REL_PATH": "application", "PROJECT_NAME": "fixture",
                      "RX671_SOFTWARE_BENCHMARK_HOST": "fixture.invalid",
                      "RX671_SOFTWARE_BENCHMARK_BYTES": "4096",
                      "RX671_SOFTWARE_BENCHMARK_START_DELAY_MS": "1000"}
            settings = dict.fromkeys((*profiles.WIFI, *profiles.RX671_MQTT_BUILD_SELECTORS), "fixture")
            with (patch.dict(os.environ, settings),
                  patch.object(profiles, "yaml_string", side_effect=lambda _repo, name: values[name]),
                  patch.object(profiles, "rx671_compiler_timeout", return_value="900"),
                  patch.object(profiles, "invoke") as invoke,
                  patch.object(profiles, "sign")):
                profiles.build_firmware(repo, repo / "parent", repo / "firmware",
                                        {"project_id": 212, "variant": "software-all", "board": "rx671"},
                                        {"workspace_root": temporary, "e2studio_cli": "fixture"})
            command = invoke.call_args.args[1]
            self.assertIn("tools/build_rx671_software_benchmark.ps1", command)
            self.assertEqual("900", command[command.index("-E2StudioTimeoutSeconds") + 1])
            self.assertIn("-UseExistingParent", command)
            self.assertTrue(set(profiles.RX671_MQTT_BUILD_SELECTORS).isdisjoint(invoke.call_args.kwargs["env"]))

    def test_221_certificate_provisioning_monitors_uart_during_reset(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        board = SimpleNamespace(uart="fixture", baud=115200, reset_command=lambda: "fixture reset")
        values = {"RX671_BENCHMARK_TIMEOUT_SECONDS": "300",
                  "RX671_TSIP_PROVISION_TIMEOUT_SECONDS": "30",
                  "RX671_TSIP_PROVISION_CHUNK_SIZE": "128"}
        with (patch.dict(os.environ, {profiles.CERTIFICATE: "fixture-cert"}),
              patch.object(profiles, "yaml_string", side_effect=lambda _repo, name: values[name]),
              patch.object(profiles, "invoke") as invoke):
            profiles.measure_rx671(Path("."), Path("."), board, 221, "tls-sink", {}, 9)

        certificate, keys, _observer = [call.args[1] for call in invoke.call_args_list]
        self.assertIn("--reset-after-open", certificate)
        self.assertIn("--no-reset", certificate)
        self.assertNotIn("--reset-cmd", keys)
        self.assertIn("--reset-after", keys)

    def test_221_resets_allow_the_host_rfp_lock_wait(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        board = SimpleNamespace(uart="fixture", baud=115200, reset_command=lambda: "fixture reset")
        values = {"RX671_BENCHMARK_TIMEOUT_SECONDS": "300",
                  "RX671_TSIP_PROVISION_TIMEOUT_SECONDS": "30",
                  "RX671_TSIP_PROVISION_CHUNK_SIZE": "128"}
        lock_wait = rxci.RFP_HOST_LOCK_WAIT_SECONDS
        self.assertEqual(600, lock_wait)
        with (patch.dict(os.environ, {profiles.CERTIFICATE: "fixture-cert"}),
              patch.object(profiles, "yaml_string", side_effect=lambda _repo, name: values[name]),
              patch.object(profiles, "invoke") as invoke):
            profiles.measure_rx671(Path("."), Path("."), board, 221, "tls-sink", {}, 9)
        certificate, keys, _observer = invoke.call_args_list
        command = certificate.args[1]
        self.assertEqual(str(lock_wait + 60), command[command.index("--reset-timeout") + 1])
        # tools/provision.py resets at most twice.
        self.assertEqual(300 + 2 * lock_wait, certificate.kwargs["timeout"])
        # Without a reset command the key provisioning keeps its limit.
        self.assertNotIn("--reset-timeout", keys.args[1])
        self.assertEqual(400, keys.kwargs["timeout"])

        with (patch.object(profiles, "yaml_string", side_effect=lambda _repo, name: values[name]),
              patch.object(profiles, "invoke") as invoke):
            profiles.measure_rx671(Path("."), Path("."), board, 221, "tcp", {}, 9)
        keys, _observer = invoke.call_args_list
        command = keys.args[1]
        self.assertEqual("fixture reset", command[command.index("--reset-cmd") + 1])
        self.assertEqual(str(lock_wait + 60), command[command.index("--reset-timeout") + 1])
        self.assertEqual(400 + lock_wait, keys.kwargs["timeout"])

    def test_212_uart_observer_opens_before_reset_as_in_standalone_ci(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        import rxci_benchmark_profiles as profiles

        board = SimpleNamespace(uart="fixture", baud=115200, reset_command=lambda: "fixture reset")
        values = {"RX671_SOFTWARE_BENCHMARK_THROUGHPUT_TIMEOUT_SECONDS": "1800",
                  "RX671_SOFTWARE_BENCHMARK_BYTES": "10485760"}
        for variant in ("software-all", "software-tls13"):
            with (
                self.subTest(variant=variant),
                patch.object(profiles, "yaml_string", side_effect=lambda _repo, name: values[name]),
                patch.object(profiles, "invoke") as invoke,
            ):
                profiles.measure_rx671(Path("."), Path("."), board, 212, variant, {}, 9)
            command = invoke.call_args.args[1]
            self.assertIn("tools/ci/rx671_software_lanbench_uart.py", command)
            self.assertEqual("fixture reset", command[command.index("--reset-command") + 1])
            self.assertEqual(variant, command[command.index("--profile") + 1])
            self.assertEqual("10485760", command[command.index("--expected-bytes") + 1])
            self.assertEqual("1800", command[command.index("--timeout") + 1])
            # The reset waits for the host-wide rfp-cli lock (600 s), then allows the command 30 s.
            self.assertEqual("630", command[command.index("--reset-timeout") + 1])
            self.assertEqual(2 * (1800 + 630) + 30, invoke.call_args.kwargs["timeout"])

    def test_selection_keeps_build_and_mr_without_measurements(self):
        registry = rxci.load_registry()
        self.assertEqual(["rx72n", "rx65n", "rx671"], rxci.benchmark_boards(registry, "full", "all", True, True))
        self.assertEqual([], rxci.benchmark_boards(registry, "full", "all", False, True))
        self.assertEqual([], rxci.benchmark_boards(registry, "full", "all", True, False))
        for profile in ("check", "build", "smoke", "doctor"):
            self.assertEqual([], rxci.benchmark_boards(registry, profile, "all", True, True))

    def test_full_adds_build_measure_and_record_in_the_parent_pipeline(self):
        registry = rxci.load_registry()
        jobs, summary = rxci.child_pipeline(registry, "full", "", 1, benchmarks=["rx72n", "rx65n", "rx671"])
        self.assertEqual(sum(not entry.get("comparison_only") for entry in registry["benchmarks"]),
                         len(summary["benchmarks"]))
        self.assertEqual([], summary["benchmarks_pending"])
        self.assertFalse(any("trigger" in job for job in jobs.values() if isinstance(job, dict)))
        for name in summary["benchmarks"]:
            suffix = name.removeprefix("measure ")
            board = suffix.removeprefix("benchmark ").split(":")[0]
            build = jobs[f"build {suffix}"]
            measure = jobs[name]
            record = jobs[f"record {suffix}"]
            self.assertIn(build["resource_group"], [f"windows-ccrx-build-{n}" for n in range(1, 6)])
            self.assertEqual("prepare benchmark sources", build["needs"][0]["job"])
            self.assertIn({"job": f"build {board}/common", "artifacts": True}, build["needs"])
            self.assertEqual("1", jobs[f"build {board}/common"]["variables"]["RXCI_REBUILD"])
            self.assertEqual(f"board-{board}", measure["resource_group"])
            self.assertFalse(measure["interruptible"])
            self.assertEqual({"job": f"build {suffix}", "artifacts": True}, measure["needs"][0])
            self.assertEqual([{"job": name, "artifacts": True}], record["needs"])
            self.assertNotIn("resource_group", record)

    def test_benchmark_only_uses_parent_common_and_boot_without_parent_tests(self):
        jobs, summary = rxci.child_pipeline(rxci.load_registry(), "benchmark", "", 1, benchmarks=["rx72n"])
        self.assertEqual(["rx72n/common", "rx72n/software/app"], summary["builds"])
        self.assertEqual([], summary["tests"])
        self.assertNotIn("sweep", jobs)
        self.assertEqual(
            sum(entry["board"] == "rx72n" for entry in rxci.load_registry()["benchmarks"]),
            len(summary["benchmarks"]),
        )

    def test_full_excludes_comparisons_and_benchmark_keeps_them(self):
        registry = rxci.load_registry()
        comparison = "rx72n:sw:tls13:software-throughput"
        primary = "rx72n:tsip:tls13:tsip"
        full, _ = rxci.child_pipeline(registry, "full", "", 1, benchmarks=["rx72n"])
        benchmark, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx72n"])
        for action in ("build", "measure", "record"):
            self.assertNotIn(f"{action} benchmark {comparison}", full)
            self.assertIn(f"{action} benchmark {comparison}", benchmark)
            self.assertIn(f"{action} benchmark {primary}", full)
            self.assertIn(f"{action} benchmark {primary}", benchmark)

    def test_tsip_profiles_leave_three_lanes_and_peer_reuses_parent_oidc(self):
        jobs, summary = rxci.child_pipeline(rxci.load_registry(), "full", "", 1,
                                            benchmarks=["rx72n", "rx65n", "rx671"])
        profiles = [job for name, job in jobs.items() if name.startswith("build benchmark rx671:tsip")]
        self.assertEqual(2, len(profiles))
        self.assertEqual({"windows-ccrx-build-4", "windows-ccrx-build-5"},
                         {job["resource_group"] for job in profiles})
        for job in profiles:
            same_lane = {name for name, other in jobs.items() if name.startswith("build rx")
                         and other["resource_group"] == job["resource_group"]}
            self.assertLessEqual(same_lane, {need["job"] for need in job["needs"]})
        for name in ("start benchmark peer", "stop benchmark peer"):
            self.assertEqual(rxci.OIDC, jobs[name]["id_tokens"])
        # A job without needs downloads the artifacts of every earlier stage, and fails when one has expired.
        without_needs = {name for name, job in jobs.items()
                         if isinstance(job, dict) and "script" in job and "needs" not in job and job["stage"] == "cleanup"}
        self.assertIn("sweep", without_needs)
        for name in without_needs:
            self.assertEqual([], jobs[name]["dependencies"], name)
        self.assertNotIn("access", jobs["start benchmark peer"]["artifacts"])

    def test_cellular_software_registers_all_conditions_and_passes_the_build_credentials(self):
        from rxci_benchmark import normalized_speeds

        registry = rxci.load_registry()
        entry = next(item for item in registry["benchmarks"] if item["project_id"] == 146)
        jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx65n"])
        build = f"build benchmark {entry['name']}"
        measure = f"measure benchmark {entry['name']}"
        self.assertEqual([{"job": build, "artifacts": True}], jobs["start benchmark peer"]["needs"])
        self.assertNotIn("start benchmark peer", {need["job"] for need in jobs[build]["needs"]})
        self.assertEqual("14 hours", jobs[build]["artifacts"]["expire_in"])
        self.assertEqual("14 hours", jobs["start TSIP benchmark peer"]["artifacts"]["expire_in"])
        # The measurements share one board. The peer also has to last through the builds (about 40 minutes)
        # and the other tests of the board (about 70 minutes in the full pipelines of December 2026).
        cellular = [job for name, job in jobs.items() if name.startswith("measure benchmark rx65n:")]
        self.assertEqual(3, len(cellular))
        minutes = sum(int(job["variables"][key].removesuffix("m")) for job in cellular
                      for key in ("RUNNER_SCRIPT_TIMEOUT", "RUNNER_AFTER_SCRIPT_TIMEOUT"))
        self.assertGreaterEqual(rxci.CELLULAR_PEER_HOURS * 60, minutes + 40 + 70)
        self.assertEqual(jobs["start benchmark peer"]["artifacts"]["expire_in"], jobs[build]["artifacts"]["expire_in"])
        self.assertTrue(any(path.endswith("/tls/") for path in jobs[build]["artifacts"]["paths"]))
        self.assertIn({"job": "start benchmark peer", "artifacts": True}, jobs[measure]["needs"])
        self.assertEqual("210 minutes", jobs[measure]["timeout"])
        # Writing the firmware and parking the board took about three minutes in the jobs of December 2026.
        from rxci_benchmark_profiles import BG96_OBSERVE_SECONDS
        script_seconds = 60 * int(jobs[measure]["variables"]["RUNNER_SCRIPT_TIMEOUT"].removesuffix("m"))
        self.assertGreaterEqual(script_seconds, BG96_OBSERVE_SECONDS + 60 + 5 * 60)
        self.assertEqual([f"BENCH-{n}" for n in range(13, 25)], entry["conditions"])

        data = {"passed": True, "measurements": [
            {"direction": "SOURCE", "device_payload_bps": 15500}, {"direction": "SINK", "device_payload_bps": 13999}
        ], "tls_throughput": {str(n): {"condition": f"BENCH-{n}", "kbps": n} for n in (23, 21, 19, 17)},
            "dual_directions": {str(n): {"condition": f"BENCH-{n}", "aggregate_kbps": {"median": n},
                                         "fairness_x10000": {"median": 9876}} for n in (24, 22, 20, 18, 16, 14)}}
        rows = normalized_speeds(entry, data)
        self.assertEqual(list(range(13, 25)), [row["value"] for row in rows])
        self.assertEqual("kbps", rows[0]["unit"])
        self.assertEqual(0.9876, rows[1]["fairness"])
        data["dual_directions"].pop("22")
        with self.assertRaisesRegex(ValueError, "does not match"):
            normalized_speeds(entry, data)

    def test_cellular_tsip_profiles_share_a_separate_peer(self):
        registry = rxci.load_registry()
        jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx65n"])
        variants = [e for e in registry["benchmarks"] if e["board"] == "rx65n" and e["backend"] == "tsip"]
        self.assertEqual([f"BENCH-{n}" for n in range(13, 25)],
                         [condition for entry in variants for condition in entry["conditions"]])
        start = "start TSIP benchmark peer"
        self.assertIn("ef-saffti-001-rpi-linux-004", jobs[start]["tags"])
        self.assertIn("out/benchmarks/peer-tsip.json", jobs[start]["artifacts"]["paths"])
        # Without an entry in the form of the pipeline.
        self.assertEqual("/etc/lanbench-ca", jobs[start]["variables"]["LANBENCH_CA_DIR"])
        for entry in variants:
            name = entry["name"]
            self.assertIn({"job": start, "artifacts": True}, jobs[f"measure benchmark {name}"]["needs"])
            self.assertNotIn(start, {need["job"] for need in jobs[f"build benchmark {name}"]["needs"]})

    def test_cellular_peers_use_stage_order_even_if_a_measurement_is_skipped(self):
        registry = rxci.load_registry()
        jobs, _ = rxci.child_pipeline(registry, "full", "", 1, benchmarks=["rx65n"])
        for name in ("stop benchmark peer", "stop TSIP benchmark peer"):
            with self.subTest(job=name):
                stop = jobs[name]
                self.assertEqual("cleanup", stop["stage"])
                self.assertEqual([{"when": "always"}], stop["rules"])
                self.assertNotIn("needs", stop)
                self.assertEqual([], stop["dependencies"])
                self.assertLess(jobs["stages"].index("test"), jobs["stages"].index(stop["stage"]))

    def test_benchmark_sources_are_retired_after_every_build_even_if_one_is_skipped(self):
        registry = rxci.load_registry()
        boards = sorted({entry["board"] for entry in registry["benchmarks"]})
        jobs, _ = rxci.child_pipeline(registry, "full", "", 1, benchmarks=boards)
        retire = jobs["retire benchmark sources"]
        self.assertEqual("cleanup", retire["stage"])
        self.assertEqual([{"when": "always"}], retire["rules"])
        self.assertNotIn("needs", retire)
        self.assertEqual([], retire["dependencies"])
        builds = [job for name, job in jobs.items() if name.startswith("build benchmark ")]
        self.assertTrue(builds)
        for build in builds:
            self.assertLess(jobs["stages"].index(build["stage"]), jobs["stages"].index(retire["stage"]))

    def test_when_always_jobs_do_not_use_needs(self):
        # GitLab #496174: a skipped need releases a when:always DAG job before its other needs end.
        registry = rxci.load_registry()
        boards = sorted({entry["board"] for entry in registry["benchmarks"]})
        jobs, _ = rxci.child_pipeline(registry, "full", "", 1, benchmarks=boards)
        for name, job in jobs.items():
            if isinstance(job, dict) and job.get("rules") == [{"when": "always"}]:
                with self.subTest(job=name):
                    self.assertNotIn("needs", job)

    def test_cellular_measure_and_record_keep_units_fairness_and_profile_order(self):
        from rxci_benchmark import measured_speeds, records

        registry = rxci.load_registry()
        for entry in (item for item in registry["benchmarks"] if item["project_id"] == 146):
            with self.subTest(profile=entry["name"]):
                conditions = entry["conditions"]
                numbers = [int(condition.split("-")[1]) for condition in reversed(conditions)]
                summary = {
                    "passed": True,
                    "measurements": [{"direction": {13: "SINK", 15: "SOURCE"}[n],
                                      "device_payload_bps": n * 1000 + 999}
                                     for n in numbers if n in (13, 15)],
                    "tls_throughput": {str(n): {"condition": f"BENCH-{n}", "kbps": n}
                                       for n in numbers if n >= 17 and n % 2},
                    "dual_directions": {str(n): {"condition": f"BENCH-{n}", "aggregate_kbps": {"median": n},
                                                 "fairness_x10000": {"median": 9876}}
                                        for n in numbers if n % 2 == 0},
                }
                speeds, failures = measured_speeds(registry, entry, summary)
                self.assertEqual([], failures)
                parent = "a" * 40
                data = {"parent_sha": parent, "benchmark_sha": entry["commit"], "speeds": speeds}
                rows = records(entry, data, parent, "123")
                self.assertEqual(conditions, [row["condition"] for row in rows])
                self.assertEqual(list(reversed(numbers)), [row["value"] for row in rows])
                for row in rows:
                    n = row["value"]
                    self.assertEqual("kbps", row["unit"])
                    self.assertEqual(None if n % 2 else 0.9876, row.get("fairness"))
                    self.assertNotIn("minimum_kbps", row)
                summary["passed"] = False
                with self.assertRaisesRegex(ValueError, "Benchmark did not pass"):
                    measured_speeds(registry, entry, summary)

    def test_tsip_ca_files_require_a_directory_and_both_readable_files(self):
        from rxci_benchmark_profiles import lanbench_ca_files

        with mock.patch.dict(os.environ, {"LANBENCH_CA_DIR": ""}):
            with self.assertRaisesRegex(RuntimeError, "LANBENCH_CA_DIR is required"):
                lanbench_ca_files()
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, {"LANBENCH_CA_DIR": temporary}):
            folder = Path(temporary)
            ca, key = folder / "rootca.crt", folder / "rootca.key"
            ca.touch()
            with self.assertRaisesRegex(RuntimeError, "missing or not readable: .*rootca.key"):
                lanbench_ca_files()
            key.touch()
            self.assertEqual((ca, key), lanbench_ca_files())

    def test_peer_error_shows_only_aws_operation_and_error_code(self):
        from rxci_benchmark_profiles import peer_error_detail

        error = RuntimeError("secret error body")
        error.operation_name = "RunInstances"
        error.response = {"Error": {"Code": "InstanceLimitExceeded", "Message": "secret request data"}}
        self.assertEqual("AWS operation RunInstances, error InstanceLimitExceeded", peer_error_detail(error))
        error.response["Error"]["Code"] = "secret invalid code"
        self.assertEqual("RuntimeError", peer_error_detail(error))

    def test_221_combined_profile_records_eight_conditions_with_distinct_floors(self):
        from rxci_benchmark import measured_speeds, records

        registry = rxci.load_registry()
        [entry] = [e for e in registry["benchmarks"] if e["project_id"] == 221 and e["tls"] == "tls12"]
        expected = [f"BENCH-{i:02d}" for i in range(25, 33)]
        self.assertEqual(expected, entry["conditions"])
        errors = ["TCP SINK kbps=25000 below floor=30000", "dual aggregate_kbps=22500 below floor=23000"]
        summary = {"firmware_pass_marker": True, "passed": False, "errors": errors,
                   "phases": {}, "dual_phases": {}}
        for i in reversed(range(25, 33)):
            condition = f"BENCH-{i:02d}"
            if i % 2:
                summary["phases"][condition] = {
                    "condition": condition, "metrics": {"mcu_kbps": {"median": 25000 if i == 25 else 30000}},
                }
            else:
                summary["dual_phases"][condition] = {
                    "condition": condition, "aggregate_kbps": {"median": 22500 if i == 32 else 35000},
                    "fairness_x10000": {"median": 9999},
                }
        speeds, failures = measured_speeds(registry, entry, summary)
        parent = "a" * 40
        rows = records(entry, {"parent_sha": parent, "benchmark_sha": entry["commit"], "speeds": speeds},
                       parent, "123")
        self.assertEqual(expected, [row["condition"] for row in rows])
        self.assertEqual([22000, None] * 4, [row.get("minimum_kbps") for row in rows])
        self.assertEqual([None, 0.9999] * 4, [row.get("fairness") for row in rows])
        self.assertEqual(errors[1:], failures)
        summary["dual_phases"].pop("BENCH-28")
        with self.assertRaisesRegex(ValueError, "does not match the BENCH conditions"):
            measured_speeds(registry, entry, summary)

    def test_tls13_peer_port_reaches_only_its_build_and_measure_jobs(self):
        from unittest.mock import patch

        key = "RX671_TSIP_LANBENCH_TLS13_PORT"
        registry = rxci.load_registry()
        with patch.dict("os.environ", {key: "15443"}):
            jobs, _ = rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx671"])
        targets = {name: job["variables"][key] for name, job in jobs.items()
                   if isinstance(job, dict) and key in job.get("variables", {})}
        self.assertEqual({
            "build benchmark rx671:tsip:tls13:lanbench-tls13": "15443",
            "measure benchmark rx671:tsip:tls13:lanbench-tls13": "15443",
        }, targets)
        with patch.dict("os.environ", {key: "65536"}), self.assertRaisesRegex(ValueError, key):
            rxci.child_pipeline(registry, "benchmark", "", 1, benchmarks=["rx671"])

    def test_221_tls13_records_four_authenticated_conditions(self):
        from rxci_benchmark import measured_speeds

        registry = rxci.load_registry()
        [entry] = [e for e in registry["benchmarks"] if e["project_id"] == 221 and e["tls"] == "tls13"]
        self.assertEqual(["BENCH-33", "BENCH-34", "BENCH-35", "BENCH-36"], entry["conditions"])
        summary = {"passed": True, "phases": {}, "dual_phases": {}}
        for i in reversed(range(33, 37)):
            condition = f"BENCH-{i}"
            if i % 2:
                summary["phases"][condition] = {"condition": condition, "metrics": {"mcu_kbps": {"median": i}}}
            else:
                summary["dual_phases"][condition] = {
                    "condition": condition, "aggregate_kbps": {"median": i}, "fairness_x10000": {"median": 9800},
                }
        speeds, failures = measured_speeds(registry, entry, summary)
        self.assertEqual([33, 34, 35, 36], [row["value"] for row in speeds])
        self.assertEqual([None, 0.98, None, 0.98], [row.get("fairness") for row in speeds])
        self.assertEqual([], failures)
        summary["passed"] = False
        with self.assertRaisesRegex(ValueError, "Benchmark did not pass"):
            measured_speeds(registry, entry, summary)

    def test_profile_benchmark_disallows_partial_board(self):
        for selection in (["--backend", "sw"], ["--feature", "ota"], ["--test", "^rx72n:"]):
            with self.subTest(selection=selection):
                with self.assertRaisesRegex(SystemExit, "PROFILE=benchmark runs the benchmarks of whole boards"):
                    RunVariableTests.plan(self, "--profile", "benchmark", *selection)

    def test_speed_conditions_are_unique_apart_from_the_190_comparison(self):
        from rxci_benchmark import records

        registry = rxci.load_registry()
        primary, comparisons = [], []
        for entry in registry["benchmarks"]:
            self.assertIn(entry["board"], registry["axes"]["board"])
            self.assertRegex(entry["commit"], r"^[0-9a-f]{40}$")
            if entry.get("comparison_only"):
                self.assertEqual((190, "software-throughput"), (entry["project_id"], entry["variant"]))
                self.assertEqual([f"BENCH-{i:02d}" for i in range(9, 13)], entry["conditions"])
                summary = {"parent_sha": "a" * 40, "benchmark_sha": entry["commit"],
                           "speeds": [{"value": 10, "unit": "kbps"}] * len(entry["conditions"])}
                for row in records(entry, summary, "a" * 40, "12"):
                    self.assertTrue(row["comparison_only"])
                    comparisons.append((row["condition"], row["backend"], row["benchmark_project_id"]))
            else:
                primary.extend((number, entry["backend"], entry["project_id"]) for number in entry["conditions"])
        self.assertEqual(72, len(primary))
        self.assertEqual(len(primary), len({row[:2] for row in primary}))
        self.assertEqual({(f"BENCH-{number:02d}", backend)
                          for number in range(1, 37) for backend in ("sw", "tsip")},
                         {row[:2] for row in primary})
        for first, last, backend, project in ((13, 24, "sw", 146), (13, 24, "tsip", 146),
                                               (25, 36, "sw", 212), (25, 36, "tsip", 221)):
            self.assertEqual({f"BENCH-{number}" for number in range(first, last + 1)},
                             {condition for condition, mode, source in primary
                              if (mode, source) == (backend, project)})
        self.assertEqual(len(primary) + len(comparisons), len(set(primary + comparisons)))
        self.assertTrue({row[:2] for row in comparisons} <= {row[:2] for row in primary})
        self.assertEqual({}, registry["benchmark_unavailable"])

    def test_178_records_all_twelve_conditions_in_bench_order(self):
        from rxci_benchmark import normalized_speeds, records

        entry = next(e for e in rxci.load_registry()["benchmarks"] if e["project_id"] == 178)
        expected = [f"BENCH-{i:02d}" for i in range(1, 13)]
        self.assertEqual(expected, entry["conditions"])
        measured = {"pass": True, "phases": {}, "dual_phases": {}}
        for i, condition in reversed(list(enumerate(expected, 1))):
            if i % 2:
                measured["phases"][f"single-{i}"] = {"condition": condition, "metrics": {"mcu_kbps": {"median": i}}}
            else:
                measured["dual_phases"][f"dual-{i}"] = {
                    "condition": condition, "aggregate_kbps": {"median": i}, "fairness_x10000": {"median": 9750},
                }
        parent = "a" * 40
        result = records(entry, {"parent_sha": parent, "benchmark_sha": entry["commit"],
                                 "speeds": normalized_speeds(entry, measured)}, parent, "12")
        self.assertEqual(expected, [row["condition"] for row in result])
        self.assertEqual(list(range(1, 13)), [row["value"] for row in result])
        self.assertTrue(all(row["benchmark_project_id"] == 178 and not row["comparison_only"] for row in result))
        self.assertEqual([None, 0.975] * 6, [row.get("fairness") for row in result])
        measured["dual_phases"]["dual-12"]["condition"] = "BENCH-11"
        with self.assertRaisesRegex(ValueError, "does not match the BENCH conditions"):
            normalized_speeds(entry, measured)

    def test_rx671_software_records_single_and_dual_for_each_tls_profile(self):
        from rxci_benchmark import normalized_speeds, records

        for start, stop, variant in ((25, 33, "software-all"), (33, 37, "software-tls13")):
            with self.subTest(variant=variant):
                entry = next(e for e in rxci.load_registry()["benchmarks"]
                             if e["project_id"] == 212 and e["variant"] == variant)
                self.assertEqual([f"BENCH-{n}" for n in range(start, stop)], entry["conditions"])
                measured = {
                    "passed": True,
                    "measurements": [{"condition": f"BENCH-{n}", "kbps": n * 100}
                                     for n in reversed(range(start, stop, 2))],
                    "dual_phases": {str(n): {"condition": f"BENCH-{n}",
                                             "aggregate_kbps": {"median": n * 100},
                                             "fairness_x10000": {"median": 9700}}
                                    for n in range(start + 1, stop, 2)},
                }
                parent = "a" * 40
                speeds = normalized_speeds(entry, measured)
                output = records(entry, {"parent_sha": parent, "benchmark_sha": entry["commit"],
                                         "speeds": speeds}, parent, "12")
                self.assertEqual(list(range(start * 100, stop * 100, 100)), [row["value"] for row in output])
                self.assertEqual([None, 0.97] * ((stop - start) // 2), [row.get("fairness") for row in output])
                measured["dual_phases"].pop(str(start + 1))
                with self.assertRaisesRegex(ValueError, "does not match the BENCH conditions"):
                    normalized_speeds(entry, measured)

    def test_record_rejects_wrong_source_and_publishes_one_entry_per_condition(self):
        from rxci_benchmark import SINGLE_STREAM_PHASES, normalized_speeds, records

        entry = next(e for e in rxci.load_registry()["benchmarks"] if e["project_id"] == 142)
        parent = "a" * 40

        measured = {"pass": True,
                    "phases": {phase: {"condition": f"BENCH-{index:02}",
                                       "metrics": {"mcu_kbps": {"median": 10}}}
                               for index, phase in zip(range(1, 8, 2), SINGLE_STREAM_PHASES, strict=True)},
                    "dual_phases": {f"phase-{index}": {"condition": f"BENCH-{index:02}",
                                                       "aggregate_kbps": {"median": 20},
                                                       "fairness_x10000": {"median": 9800}}
                                    for index in (8, 4, 6, 2)}}
        summary = {"parent_sha": parent, "benchmark_sha": entry["commit"],
                   "speeds": normalized_speeds(entry, measured)}
        result = records(entry, summary, parent, "12")
        self.assertEqual(entry["conditions"], [row["condition"] for row in result])
        self.assertEqual([10, 20] * 4, [row["value"] for row in result])
        self.assertEqual([None, 0.98] * 4, [row.get("fairness") for row in result])
        self.assertTrue(all(row["parent_commit"] == parent and row["pipeline"] == "12" for row in result))
        with self.assertRaisesRegex(ValueError, "does not match"):
            records(entry, summary, "b" * 40, "12")


class BuildCacheConcurrencyTests(unittest.TestCase):
    """Five build jobs share the cache folder; one of them once died on another job's temporary folder."""

    def store_while_another_job_is_busy(self, vanishing: str):
        import os
        import tempfile
        from unittest.mock import patch

        import rxci_build

        with tempfile.TemporaryDirectory() as folder:
            cache, out = Path(folder) / "cache", Path(folder) / "out"
            out.mkdir()
            (out / "app.mot").write_text("S0", encoding="utf-8")
            (cache / vanishing).mkdir(parents=True)     # listed, then gone before anyone looks at it
            (cache / "older").mkdir()
            real_stat = Path.stat

            def stat(path, *args, **kwargs):
                if path.name == vanishing:
                    raise FileNotFoundError(str(path))
                return real_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", stat), patch.dict(os.environ, {"CI_JOB_ID": "1"}):
                rxci_build.store(cache / "mine", out)
            self.assertTrue((cache / "mine" / "app.mot").is_file())
            self.assertTrue((cache / "older").is_dir())

    def test_store_ignores_the_temporary_folder_of_another_job(self):
        self.store_while_another_job_is_busy("0123456789abcdef.90699.tmp")

    def test_store_survives_an_entry_that_another_job_removed(self):
        self.store_while_another_job_is_busy("fedcba9876543210")


class StsError(Exception):
    """Same shape as botocore's ClientError, which the check job cannot import."""

    def __init__(self, code, message):
        super().__init__(f"An error occurred ({code}): {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class FakeSts:

    def __init__(self, *failures):
        self.failures = list(failures)
        self.calls = 0

    def assume_role_with_web_identity(self, **request):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return {"Credentials": {"AccessKeyId": "id"}}


class AssumeRoleTests(unittest.TestCase):

    KEYS = "Couldn't retrieve verification key from your identity provider"

    def test_asks_again_while_sts_cannot_get_the_keys_from_gitlab(self):
        sts = FakeSts(StsError("InvalidIdentityToken", self.KEYS), StsError("IDPCommunicationError", "late"))
        waits = []
        self.assertEqual(rxci.assume_role(sts, sleep=waits.append), {"AccessKeyId": "id"})
        self.assertEqual(sts.calls, 3)
        self.assertEqual(waits, [rxci.STS_WAIT_SECONDS] * 2)

    def test_gives_up_after_the_last_attempt(self):
        sts = FakeSts(*[StsError("InvalidIdentityToken", self.KEYS)] * rxci.STS_ATTEMPTS)
        with self.assertRaises(StsError):
            rxci.assume_role(sts, sleep=lambda seconds: None)
        self.assertEqual(sts.calls, rxci.STS_ATTEMPTS)
        self.assertLessEqual((rxci.STS_ATTEMPTS - 1) * rxci.STS_WAIT_SECONDS, 150)

    def test_does_not_ask_again_when_the_token_or_the_role_is_wrong(self):
        for failure in (StsError("InvalidIdentityToken", "Incorrect token audience"),
                        StsError("AccessDenied", "Not authorized to perform sts:AssumeRoleWithWebIdentity"),
                        StsError("ExpiredTokenException", "Token is expired")):
            sts = FakeSts(failure)
            with self.assertRaises(StsError):
                rxci.assume_role(sts, sleep=lambda seconds: self.fail("must not wait"))
            self.assertEqual(sts.calls, 1)


if __name__ == "__main__":
    unittest.main()
