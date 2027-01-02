"""Board side of tools/ci/rxci.py (Raspberry Pi runner next to the board).

One test = one process: take the board lock, install the firmware, provision,
observe, and always park the board at the end. The lock is released when the
process exits. There is no other lock, no sudo and no persistent state.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape, quoteattr

import rxci
import rxci_ota_memory
import rxci_ota_times
from rxci_benchmark_diagnostics import redact_text
from rxci_process import logs_in_ram
from rxci_secrets import check_logs, job_secrets

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
TEST_SIGNING_KEY = ROOT / "sample_keys" / "secp256r1.privatekey"      # rxci_build.py signs the images with it
RFP_COMMAND_SECONDS = 300  # one rfp-cli command itself; the slowest measured one takes 54 s
# One rfp-cli call: the wait for the host-wide rfp-cli lock, then the command itself.
RFP_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + RFP_COMMAND_SECONDS
# One reset of tools/ci/test_rx671_wifi_uart.py: the lock wait, then its own reset limit (--reset-timeout default 90 s).
WIFI_UART_RESET_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 90
WIFI_UART_SECONDS = 300    # its --timeout, the UART observation after each reset
WIFI_UART_ATTEMPTS = 2     # --startup-retries 1 allows a second reset
# The step allows every attempt, plus the 110 s the step had beyond one attempt (500 - 90 - 300).
WIFI_UART_STEP_SECONDS = WIFI_UART_ATTEMPTS * (WIFI_UART_RESET_SECONDS + WIFI_UART_SECONDS) + 110
# One rfp-cli call of tools/provision_rx671_ota.py: the lock wait, then its own limit
# (--rfp-timeout default, tools/rx671_ota_host.py DEFAULT_RFP_TIMEOUT = 120 s). It calls rfp-cli four times.
PROVISIONER_RFP_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 120
PROVISIONER_STEP_SECONDS = 900 + 4 * rxci.RFP_HOST_LOCK_WAIT_SECONDS
# tools/test_uart_download_rx72n.py runs the reset command once, without a limit of its own.
DOWNLOAD_STEP_SECONDS = 700 + rxci.RFP_HOST_LOCK_WAIT_SECONDS
# One reset of the UART observers: the lock wait, then the observer's own limit (its --reset-timeout default).
MQTT_RESET_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 180    # tools/test_mqtt_rx72n.py
# The last message of the reconnect test comes after 325 s on RX72N. RX671 joins the access point each time, and waits 70 s longer once.
# RX65N finds each loss by its keep-alive, and connects to the cellular network again.
RECONNECT_SECONDS = 1500
FLEET_RESET_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 180   # tools/test_fleet_rx72n.py, once per attempt
OTA_RESET_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 300     # tools/test_ota.py
# tools/test_ota_rejection.py: one reset at the start, and one more each time the communication module does not start.
OTA_REJECTION_SECONDS = 1500
OTA_REJECTION_RESETS = 2
OTA_ROLLBACK_SECONDS = 2100         # one of the updates gives itself up after 600 s (OTA_TRIAL_SECONDS)
REJECTED_FOLDERS = ("ota-unsigned", "ota-unknown", "ota-same", "ota-older")     # records of the updates to reject
ROLLBACK_FOLDERS = ("ota-stops", "ota-offline")     # records of the updates that the device must leave again
OTA_FOLDERS = (*REJECTED_FOLDERS, *ROLLBACK_FOLDERS, "ota")     # a normal OTA test has only the last
RSU_HEADER, RSU_SIGNATURE = 0x200, slice(0x2C, 0x6C)       # a signed image: header with r and s, then the OTA payload
JOB_STATUS_ATTEMPTS, JOB_STATUS_WAIT_SECONDS = 10, 3
# One rfp-cli call of tools/test_rx671_ota.py: the lock wait, then its own limit (--rfp-timeout default,
# tools/rx671_ota_host.py DEFAULT_RFP_TIMEOUT = 120 s). It calls rfp-cli once, plus once per startup reset.
RX671_OTA_RFP_SECONDS = rxci.RFP_HOST_LOCK_WAIT_SECONDS + 120
RX671_OTA_STARTUP_RESETS = 2
# The RX671 Fleet observer takes over from the download, which resets once; each retry resets once more.
RX671_FLEET_APP_RESET_RETRIES = 2
# tools/provision_rx72n.py runs its --reset-cmd (rfp-cli) once per attempt, without a limit of its own.
RX72N_PROVISION_ATTEMPTS = 3
RX72N_PROVISION_STEP_SECONDS = 400 + RX72N_PROVISION_ATTEMPTS * rxci.RFP_HOST_LOCK_WAIT_SECONDS
# tools/test_tls_rejection.py: at most two cases and the restore, each with two resets (rfp-cli) and at most
# TLS_REJECTION_SECONDS of watching the UART. The cellular module of CK-RX65N takes longer to connect.
SERVER_DISCONNECT_SECONDS = 300     # tools/test_server_disconnect.py: once without the server, and once to connect again
INACTIVE_CERTIFICATE = "inactive_certificate.txt"
TLS_REJECTION_SECONDS = {"rx72n": 180, "rx65n": 420, "rx671": 180}
# The CK-RX65N BG96 tools (tools/bg96_*.py) call rfp-cli without a limit of their own; the step limits count the calls.
# provision-mqtt (with --no-reset-after-provision) and provision-fleet start the application once.
BG96_PROVISION_STEP_SECONDS = 400 + rxci.RFP_HOST_LOCK_WAIT_SECONDS
BG96_RESET_APP_STEP_SECONDS = 120 + rxci.RFP_HOST_LOCK_WAIT_SECONDS              # reset-app: one call
BG96_OTA_PREPARE_STEP_SECONDS = 300 + rxci.RFP_HOST_LOCK_WAIT_SECONDS            # tools/bg96_ota_prepare.py: one call
BG96_APP_RESET_RETRIES = 2
# verify-mqtt starts the application once, then once more per retry.
BG96_VERIFY_MQTT_STEP_SECONDS = 1500 + (1 + BG96_APP_RESET_RETRIES) * rxci.RFP_HOST_LOCK_WAIT_SECONDS
# tools/bg96_ota_monitor.py resets at the start of each attempt and once more after the activation.
BG96_OTA_MONITOR_STEP_SECONDS = 1100 + 2 * (1 + BG96_APP_RESET_RETRIES) * rxci.RFP_HOST_LOCK_WAIT_SECONDS
# Start and size of one bank of the dual-bank code flash (tools/idt/public_signer_provision.py LAYOUTS).
BANK = {"rx72n-ethernet": (0xFFE00000, 0x200000), "rx65n-bg96": (0xFFF00000, 0x100000),
        "rx671-wifi": (0xFFF00000, 0x100000)}
# Last address of the application area of the upper bank; the 64 KiB boot loader follows it on every board.
APPLICATION_END = 0xFFFEFFFF


class Board:
    def __init__(self, registry: dict, name: str):
        self.name = name
        self.config = registry["boards"][name]
        targets = json.loads((TOOLS / "idt" / "targets.json").read_text(encoding="utf-8"))["targets"]
        self.target = targets[self.config["target"]]
        self.uart = self.target["uart"]
        self.baud = self.target["baud"]
        self._lock = None
        self.secrets = job_secrets()     # The logs of the test must not hold these (check_logs).
        sys.path.insert(0, str(TOOLS))
        import rx671_ota_host as host  # shared RFP and UART helpers of this repository

        start, size = BANK[self.target["id"]]
        self.host = host
        self.rfp = host.RfpConfig(
            executable="rfp-cli", device=self.target["rfp_device"], tool="e2l:" + self.target["e2lite"],
            speed=self.target["rfp_speed"],
            install_ranges=((start - size, APPLICATION_END - size), (start, APPLICATION_END)))

    def watch(self, name: str, value: str) -> None:
        """A secret that the test made. The logs must not hold it."""
        self.secrets[name] = value

    # -- exclusive use ---------------------------------------------------
    def check_rx72n_lease(self) -> None:
        if self.name != "rx72n":
            return
        from install_normal_boot import check_bench_lease

        check_bench_lease(self.target, self._lock.fileno())

    def try_lock(self) -> bool:
        """Take the board lock only if nobody holds it."""
        path = Path(self.target["bench_lock"])
        if socket.gethostname() != self.target["hostname"] or not path.exists():
            return False
        self._lock = open(path, "a")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def lock(self) -> None:
        if socket.gethostname() != self.target["hostname"]:
            raise SystemExit(f"{self.name} is attached to {self.target['hostname']}, not to this host.")
        path = Path(self.target["bench_lock"])
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = open(path, "a")
        import rxci

        deadline = time.monotonic() + rxci.LOCK_WAIT_SECONDS
        waited = False
        while True:
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise SystemExit(f"{self.name} stayed in use for {rxci.LOCK_WAIT_SECONDS} s.") from None
                if not waited:
                    print(f"{self.name} is in use by another job; waiting.", flush=True)
                    waited = True
                time.sleep(5)
        print(f"{self.name}: board lock taken ({path})", flush=True)

    # -- programmer --------------------------------------------------------
    def run(self, command: list, *, timeout: int = RFP_SECONDS, label: str = "", env: dict | None = None,
            log: Path | None = None, hide: tuple = ()) -> None:
        """Run one step. With log, its output goes to that file and only the end is printed.

        Values in hide (a name that CI keeps in a variable) are not echoed into the job log.

        The UART observers read the port in the same loop that prints. If printing blocks on the
        job log, the port is not read and lines are lost, so their output never goes to the job log.
        """
        echo = " ".join(str(part) for part in command)
        for value in hide:
            echo = echo.replace(str(value), "<hidden>") if value else echo
        echo = redact_text(echo)
        print(f"+ {label or 'run'}: {echo}", flush=True)
        arguments = [str(part) for part in command]
        environment = {**os.environ, **env} if env else None
        try:
            if log is None:
                is_rfp = any(Path(part).name in ("rfp-cli", "rfp_cli_locked.sh") for part in arguments)
                if is_rfp:
                    result = subprocess.run(arguments, cwd=ROOT, timeout=timeout, env=environment,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            encoding="utf-8", errors="replace")
                    if result.stdout:
                        print(redact_text(result.stdout), end="", flush=True)
                    result.check_returncode()
                else:
                    subprocess.run(arguments, cwd=ROOT, check=True, timeout=timeout, env=environment)
                return
            log.parent.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            try:
                with logs_in_ram(arguments, log) as (command, output), open(output, "wb") as stream:
                    subprocess.run(command, cwd=ROOT, check=True, timeout=timeout, env=environment,
                                   stdout=stream, stderr=subprocess.STDOUT)
            finally:
                text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
                lines = redact_text(text).splitlines()
                print(f"  {time.monotonic() - started:.0f} s, {len(lines)} lines in {log.name}; the last lines:",
                      flush=True)
                for line in lines[-25:]:
                    print("  | " + line[:200], flush=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            error.cmd = echo  # The traceback must not print the original command line.
            error.step = label or Path(arguments[0]).name
            raise

    def reset_command(self) -> str:
        """Command line that releases the board from reset (used by the UART tools)."""
        return shlex.join(self.rfp.run_command())

    def park(self) -> None:
        """Hold the board in reset so that it stays quiet until the next test."""
        self.run([*self.rfp.common_command(), "-sig", "-reset", "-noquery"], label="park")

    def rest(self) -> None:
        """What happens to the board when a test is over.

        The rule is to tidy up after use: the board is parked. The one exception is a board with
        a display (keep_running_after_test in tests.json): it keeps running, so that a person can
        see on the display what the firmware does.
        """
        if self.config.get("keep_running_after_test"):
            print(f"{self.name}: left running after the test (keep_running_after_test)", flush=True)
        else:
            self.park()

    # -- firmware ------------------------------------------------------------
    def install(self, common: Path, app: Path, logs: Path, rsu: Path | None = None, *,
                fleet_observer: list | None = None) -> None:
        """Erase the chip and install public boot trust, the boot loader and the signed application."""
        import provision_rx671_ota as provisioner

        # The provisioner announces the commit it was built from. A reused build comes from an
        # earlier commit with the same build inputs, so the build says which one (build.json).
        made = common / "build.json"
        if made.is_file():
            sha = json.loads(made.read_text(encoding="utf-8"))["commit"]
        else:
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True,
                                 text=True).stdout.strip()
        # RX72N builds the boot loader together with the application; RX671 builds it once per commit.
        bootloader = next(folder / "bootloader.mot" for folder in (app, common)
                          if (folder / "bootloader.mot").is_file())
        bank1 = bootloader.with_name("bootloader_bank1.mot")
        self.run([*self.rfp.common_command(), "-erase-chip", "-reset", "-noquery"], label="erase chip")
        args = SimpleNamespace(
            artifact_dir=logs / "provisioner", rfp_cli=self.rfp.executable, rfp_device=self.rfp.device,
            rfp_tool=self.rfp.tool, rfp_interface=self.rfp.interface, rfp_speed=self.rfp.speed,
            rfp_auth_id=self.rfp.auth_id, rfp_timeout=RFP_SECONDS,
            provisioner_mot=common / "public_signer_provisioner.mot", bootloader_mot=bootloader,
            port=self.uart, baud=self.baud, boot_timeout=45, command_timeout=15, commit_timeout=30,
            char_delay=0.002, codesigner_certificate=common / "signer.crt.pem",
            codesigner_public_key=common / "signer.pub.pem")
        summary = provisioner.provision(
            args, signer_only=True, rfp_config=self.rfp, ready_source_sha=sha,
            runner=lambda command, *, label, timeout: self.run(command, timeout=timeout, label=label))
        if summary.get("success") is not True:
            raise RuntimeError("Storing the signer's public key did not complete.")
        if bank1.is_file():
            self.run(self.rfp.program_command(bank1, leave_reset=True), label="boot loader, bank 1")
        self.download(rsu or app / "app.rsu", logs, fleet_observer=fleet_observer)

    def download(self, rsu: Path, logs: Path, *, fleet_observer: list | None = None) -> None:
        """Send a signed application to the boot loader, which waits for it on the UART.

        The boot loader starts the application at the end of the download. On the plain path the
        board is then parked, so that every later step starts from a board held in reset: each of
        them releases the board with its own reset command, and that reset can be late, because
        rfp-cli first waits for the host-wide rfp-cli lock. If the application kept running, its
        output from before that reset would be read as if it came after it. With fleet_observer,
        the observer watches the application started by the download itself, so the board is left
        running.
        """
        command = [sys.executable, TOOLS / "test_uart_download_rx72n.py", "--rsu", rsu,
                   "--port", self.uart, "--baud", self.baud, "--timeout", 420, "--post-tx-wait", 120,
                   "--wait-for-ready", "--ready-timeout", 180 if self.name == "rx65n" else 90,
                   "--ready-message", 'send "userprog.rsu" via UART.', "--reset-cmd", self.reset_command(),
                   "--success-message", "jump to user program", "--success-timeout", 90, "--strict-success"]
        if self.name in ("rx65n", "rx671"):
            command += ["--ack-each-chunk", "--send-chunk-size", 32768, "--ack-prefix", "installing firmware..."]
        if fleet_observer is None:
            self.run(command, timeout=DOWNLOAD_STEP_SECONDS, label="send the signed application over UART", log=logs / "uart-download.log")
            # A step of its own, with the limit of one rfp-cli call (RFP_SECONDS includes the lock wait).
            self.park()
        else:
            resets = 1 + RX671_FLEET_APP_RESET_RETRIES  # the download's reset, then one per observer retry
            self.run([*fleet_observer, "--", *command[2:]], timeout=2200 + resets * rxci.RFP_HOST_LOCK_WAIT_SECONDS,
                     label="install and observe Fleet Provisioning on the UART", log=logs / "observe.log")


def endpoint(registry: dict, tls: str) -> str:
    import rxci

    return rxci.endpoint(registry, tls)


def require_tls(test: dict) -> list:
    """Make the observing tool fail unless every TLS handshake it sees used the version in the test name."""
    import rxci

    return ["--require-tls-version", rxci.tls_version(test["tls"])]


def required_file(variable: str) -> str:
    path = os.environ.get(variable, "")
    if not path or not Path(path).is_file():
        raise SystemExit(f"CI variable {variable} (type File) is not available to this job.")
    return path


def private_key_arguments(board: Board, test: dict) -> list:
    """A TSIP build never receives the private key in the clear; it gets the wrapped key afterwards."""
    if test["backend"] == "tsip":
        return ["--skip-private-key"]
    return ["--key", required_file(board.config["private_key_variable"])]


def provision_tsip_keys(board: Board, test: dict, *, reset_after: bool = False) -> None:
    """Send the wrapped TLS keys of a TSIP build. The application must be waiting in its CLI.

    The wrapped client key belongs to the fixed certificate of the board, so a TSIP test
    cannot use a certificate created for the run.
    """
    if test["backend"] != "tsip":
        return
    board.run([sys.executable, TOOLS / "provision_tsip_over_uart.py", "--target", board.name, "--port", board.uart,
               "--baud", board.baud, "--chunk-size", 128, "--timeout", 30, "--no-enter-cli",
               "--reset-after" if reset_after else "--no-reset-after"], timeout=600,
              label="provision the wrapped TLS keys (TSIP)")


def reconnect_after_server_disconnect(registry: dict, board: Board, test: dict, thing: str, certificate: str, logs: Path) -> None:
    """The board is connected with this thing and certificate (PEM). AWS IoT closes the connection and refuses new ones for a while.

    Another thing, made for this step, takes over the client ID of the board: that closes the connection.
    """
    import rxci_aws

    session = rxci.aws_session()
    record = logs / INACTIVE_CERTIFICATE
    other = f"{rxci_aws.owner()}-takeover"
    try:
        credentials = rxci_aws.create_thing(session, other, board.config["iot_policy"])
        board.watch("the private key made for this step", credentials["private_key"])
        with tempfile.TemporaryDirectory(prefix="rxci-") as folder:
            other_certificate, other_key = Path(folder) / "certificate.pem", Path(folder) / "private_key.pem"
            other_certificate.write_text(credentials["certificate"], encoding="utf-8")
            other_key.write_text(credentials["private_key"], encoding="utf-8")
            board.run([sys.executable, TOOLS / "test_server_disconnect.py", "--port", board.uart, "--baud", board.baud,
                       "--endpoint", endpoint(registry, test["tls"]), "--client-id-env", "RXCI_CLIENT_ID",
                       "--other-certificate", other_certificate, "--other-key", other_key,
                       "--certificate-id", rxci_aws.certificate_id(certificate), "--record", record,
                       "--timeout", SERVER_DISCONNECT_SECONDS, *require_tls(test)],
                      timeout=2 * SERVER_DISCONNECT_SECONDS + 120, label="connect again after the server closed the connection",
                      env={**rxci_aws.environment(session), "RXCI_CLIENT_ID": thing}, log=logs / "server_disconnect.log")
    finally:
        try:
            rxci_aws.activate_certificate(session, record)
        finally:
            rxci_aws.delete_thing(session.client("iot"), other)


def refuse_unverified_server(registry: dict, board: Board, test: dict, logs: Path, *, same_network: bool = True) -> None:
    """Last step of an MQTT test: it replaces the endpoint and the root CA of the board, and writes them back at the end.

    same_network: the board can reach this host. Without it the wrong host name cannot be tested with TLS 1.3.
    """
    command = [sys.executable, TOOLS / "test_tls_rejection.py", "--port", board.uart, "--baud", board.baud,
               "--endpoint", endpoint(registry, test["tls"]), "--reset-cmd", board.reset_command(),
               "--timeout", TLS_REJECTION_SECONDS[board.name]]
    if test["tls"] == "tls13":
        command += ["--relay"] if same_network else ["--case", "root-ca"]
    limit = 3 * (120 + TLS_REJECTION_SECONDS[board.name] + 2 * rxci.RFP_HOST_LOCK_WAIT_SECONDS)
    board.run(command, timeout=limit, label="refuse a server that cannot be verified",
              log=logs / "tls_rejection.log")


def observe_reconnect(board: Board, test: dict, logs: Path) -> None:
    """The application of the reconnect test runs by itself; its UART log is judged by rxci_reconnect.py."""
    board.run([sys.executable, TOOLS / "test_mqtt_rx72n.py", "--log-port", board.uart, "--log-baud", board.baud,
               "--timeout", RECONNECT_SECONDS, "--reset-cmd", board.reset_command(), "--reset-timeout", MQTT_RESET_SECONDS,
               *require_tls(test), "--reconnect", *(["--cellular"] if board.name == "rx65n" else [])], timeout=RECONNECT_SECONDS + 100 + rxci.RFP_HOST_LOCK_WAIT_SECONDS,
              label="observe the reconnections on the UART", log=logs / "observe.log")


def mqtt_rx72n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    common, app = builds
    board.install(common, app, logs)
    provision = [sys.executable, TOOLS / "provision_rx72n.py", "--port", board.uart, "--baud", board.baud,
                 "--thing-name", board.config["thing"], "--endpoint", endpoint(registry, test["tls"]),
                 "--cert", required_file(board.config["certificate_variable"]),
                 *private_key_arguments(board, test),
                 "--reset-cmd", board.reset_command(), "--reset-after-open", "--boot-wait", 12,
                 "--cli-timeout", 25, "--attempts", RX72N_PROVISION_ATTEMPTS, "--no-reset",
                 "--summary-json", logs / "provision_summary.json"]
    board.run(provision, timeout=RX72N_PROVISION_STEP_SECONDS, label="provision the device credentials")
    if test["backend"] == "compat":
        board.run([sys.executable, TOOLS / "provision_tsip_over_uart.py", "--target", board.name,
                   "--port", board.uart, "--baud", board.baud, "--no-enter-cli", "--skip-prepare",
                   "--only", "kuk", "--only", "kuk-cbc", "--only", "kuk-cbc-mac"],
                  timeout=600, label="provision the TSIP key update slots")
    else:
        provision_tsip_keys(board, test, reset_after=True)
    if test["feature"] == "reconnect":
        observe_reconnect(board, test, logs)
        return
    observe = [sys.executable, TOOLS / "test_mqtt_rx72n.py", "--log-port", board.uart, "--log-baud", board.baud,
               "--timeout", 600, "--reset-cmd", board.reset_command(), "--reset-timeout", MQTT_RESET_SECONDS]
    observe += require_tls(test)
    board.run(observe, timeout=700 + rxci.RFP_HOST_LOCK_WAIT_SECONDS, label="observe MQTT on the UART",
              log=logs / "observe.log")
    if test["backend"] != "compat":
        certificate = Path(required_file(board.config["certificate_variable"])).read_text(encoding="ascii")
        reconnect_after_server_disconnect(registry, board, test, board.config["thing"], certificate, logs)
        refuse_unverified_server(registry, board, test, logs)


def fleet_rx72n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """The board registers itself with the claim certificate; what it created is deleted at the end."""
    import rxci
    import rxci_aws

    common, app = builds
    template = os.environ.get(board.config["fleet_template_variable"], "")
    if not template:
        raise SystemExit(f"CI variable {board.config['fleet_template_variable']} is not available to this job.")
    board.install(common, app, logs)
    provision = [sys.executable, TOOLS / "provision_rx72n.py", "--fleet-provisioning", "--port", board.uart,
                 "--baud", board.baud, "--endpoint", endpoint(registry, test["tls"]), "--template-name", template,
                 "--claim-cert", required_file(board.config["claim_certificate_variable"]),
                 "--claim-key", required_file(board.config["claim_private_key_variable"]),
                 "--no-reset", "--reset-cmd", board.reset_command(), "--reset-after-open", "--boot-wait", 12,
                 "--cli-timeout", 25, "--attempts", RX72N_PROVISION_ATTEMPTS,
                 "--summary-json", logs / "provision_summary.json"]
    board.run(provision, timeout=RX72N_PROVISION_STEP_SECONDS, label="provision the claim credentials")
    observe = [sys.executable, TOOLS / "test_fleet_rx72n.py", "--log-port", board.uart, "--log-baud", board.baud,
               "--timeout", 600, "--reset-cmd", board.reset_command(), "--reset-timeout", FLEET_RESET_SECONDS,
               "--summary-json", logs / "fleet_summary.json"]
    observe += require_tls(test)
    try:
        # No --app-reset-retries: one attempt, so one reset (FLEET_APP_RESET_RETRIES is not set in this CI).
        board.run(observe, timeout=700 + rxci.RFP_HOST_LOCK_WAIT_SECONDS, label="observe Fleet Provisioning on the UART",
                  log=logs / "observe.log")
    finally:
        rxci_aws.delete_fleet_resources(rxci.aws_session(), logs / "fleet_summary.json")


def cleanup_ota(logs: Path, aws_session) -> None:
    """Delete the OTA update, its job and files, and the pipeline-owned thing. Safe to call twice."""
    import rxci_aws

    folder = logs / "ota"
    updates = [logs / name / "ota_job_meta.json" for name in OTA_FOLDERS if (logs / name / "ota_job_meta.json").is_file()]
    alias = folder / "ephemeral_thing_meta.json"
    if not updates and not alias.is_file():
        return
    env = {**os.environ, **rxci_aws.environment(aws_session())}
    steps = []
    for update in updates:
        steps.append([sys.executable, TOOLS / "verify_ota_aws_state.py", "cleanup", "--meta-json", update,
                      "--output-json", update.parent / "post_cleanup_state.json"])
    if alias.is_file():
        steps.append([sys.executable, TOOLS / "manage_ephemeral_iot_thing.py", "cleanup", "--meta-json", alias,
                      "--output-json", folder / "ephemeral_thing_cleanup.json"])
    failed = 0
    for step in steps:
        print(f"+ aws cleanup: {Path(str(step[1])).name}", flush=True)
        failed += subprocess.run([str(part) for part in step], cwd=ROOT, env=env, timeout=600).returncode != 0
    if failed:
        raise RuntimeError("AWS resources of the OTA test could not be deleted; see the job log.")
    for record in (*updates, alias):
        record.unlink(missing_ok=True)


def cleanup_left(logs: Path) -> list[str]:
    """Records of AWS changes not undone yet. A record is removed only after the cleanup."""
    records = [INACTIVE_CERTIFICATE] + [f"{folder}/ota_job_meta.json" for folder in OTA_FOLDERS] + ["ota/ephemeral_thing_meta.json"]
    return [record for record in records if (logs / record).is_file()]


def rejection_images(logs: Path, older_rsu: Path, payload: Path) -> tuple[Path, Path, str]:
    """The newest image to install, the payload of the older version, and that version (tools/release_number.py).

    The OTA tests build the application in two versions. Here the newer one is installed, so the other one is older.
    """
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils

    folder = logs.parent / "ota-images"        # not with the logs, which the job uploads
    folder.mkdir(parents=True, exist_ok=True)
    key = serialization.load_pem_private_key(TEST_SIGNING_KEY.read_bytes(), password=None)
    older = older_rsu.read_bytes()
    newest = payload.read_bytes()
    r, s = utils.decode_dss_signature(key.sign(newest, ec.ECDSA(hashes.SHA256())))
    header = bytearray(older[:RSU_HEADER])
    header[RSU_SIGNATURE] = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    (folder / "running.rsu").write_bytes(header + newest)
    (folder / "older.bin").write_bytes(older[RSU_HEADER:])
    number = int.from_bytes(older[RSU_HEADER:RSU_HEADER + 4], "little")
    return folder / "running.rsu", folder / "older.bin", f"{number >> 24}.{number >> 16 & 0xFF}.{number & 0xFFFF}"


# The first instruction of an image, behind its metadata, and an instruction that jumps to itself (BRA.B, distance 0).
RSU_METADATA = 0x100
STOP_HERE = b"\x2e\x00"
# The root CA of the RSA certificates of AWS IoT Core in the application, and a place in its public key.
ROOT_CA = b"-----BEGIN CERTIFICATE-----\nMIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF\n"
ROOT_CA_KEY = 480


def rollback_images(logs: Path, payload: Path) -> tuple[Path, Path]:
    """The payload of the new version, once so that it stops at the start, and once so that it cannot verify the server."""
    folder = logs.parent / "ota-images"        # not with the logs, which the job uploads
    folder.mkdir(parents=True, exist_ok=True)
    image = payload.read_bytes()
    start = int.from_bytes(image[4:8], "little")
    entry = RSU_METADATA + int.from_bytes(image[-4:], "little") - start
    if not RSU_METADATA <= entry < len(image) - 4:
        raise RuntimeError("The reset vector of the new version is outside the image")
    stops = bytearray(image)
    stops[entry:entry + len(STOP_HERE)] = STOP_HERE
    (folder / "stops.bin").write_bytes(stops)
    offline, place = bytearray(image), image.find(ROOT_CA)
    if place < 0:
        raise RuntimeError("The new version does not contain the root CA of AWS IoT Core")
    while place >= 0:
        key = place + ROOT_CA_KEY
        offline[key] = ord("A") if offline[key] != ord("A") else ord("B")
        place = image.find(ROOT_CA, place + 1)
    (folder / "offline.bin").write_bytes(offline)
    return folder / "stops.bin", folder / "offline.bin"


def create_failing_updates(board: Board, logs: Path, thing: str, payload: Path, older: Path | None, signer: Path, version: str,
                           older_version: str, bucket: str, role: str, prefix: str, env: dict, hide: tuple = ()) -> None:
    """Create the updates that the device must reject, or without an older version those that it must leave again
    (tools/test_ota_rejection.py). It takes the oldest job first."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    known = serialization.load_pem_private_key(TEST_SIGNING_KEY.read_bytes(), password=None)
    unknown = ec.generate_private_key(ec.SECP256R1())
    if older:
        updates = zip(REJECTED_FOLDERS, (payload, payload, payload, older), (version, version, version, older_version),
                      (None, unknown, known, known))
    else:
        updates = zip(ROLLBACK_FOLDERS, rollback_images(logs, payload), (version, version), (known, known))
    for name, image, number, key in updates:
        folder = logs / name
        folder.mkdir(parents=True, exist_ok=True)
        if key:
            signature = folder / "payload.sig.der"
            signature.write_bytes(key.sign(image.read_bytes(), ec.ECDSA(hashes.SHA256())))
            signed = ["--custom-signature-der", signature, "--code-signer-cert", signer]
        else:
            signed = ["--unsigned"]
        board.run([sys.executable, TOOLS / "create_bg96_ota_update.py", "--thing-name", thing, "--input-payload", image,
                   "--file-version", number, "--bucket", bucket, "--role-arn", role, "--region", rxci.REGION,
                   "--artifact-dir", folder, "--ota-id-prefix", f"{prefix}-{name.removeprefix('ota-')}", *signed],
                  timeout=600, label=f"create the OTA update that must fail ({name.removeprefix('ota-')})", env=env, hide=hide)


def require_failed_jobs(logs: Path, session, thing: str, folders: tuple) -> None:
    """The device reported every update as failed to AWS IoT."""
    iot = session.client("iot", region_name=rxci.REGION)
    for name in folders:
        job = json.loads((logs / name / "ota_job_meta.json").read_text(encoding="utf-8"))["aws_iot_job_id"]
        for attempt in range(JOB_STATUS_ATTEMPTS):
            status = iot.describe_job_execution(jobId=job, thingName=thing)["execution"]["status"]
            if status == "FAILED":
                break
            time.sleep(JOB_STATUS_WAIT_SECONDS)
        print(f"AWS IoT job of {name}: {status}", flush=True)
        if status != "FAILED":
            raise RuntimeError(f"AWS IoT shows the job of {name} as {status}, not FAILED")


def observe_failing_updates(board: Board, test: dict, logs: Path, version: list) -> None:
    folder = logs / "ota"
    observe = [sys.executable, TOOLS / "test_ota_rejection.py", "--port", board.uart, "--baud", board.baud,
               *version, "--timeout", failing_seconds(test),
               "--reset-cmd", board.reset_command(), "--reset-timeout", OTA_RESET_SECONDS,
               "--startup-reset-retries", OTA_REJECTION_RESETS,
               "--raw-log", folder / "ota_uart_raw.log", "--summary-json", folder / "ota_summary.json", *require_tls(test)]
    limit = failing_seconds(test) + 200 + (1 + OTA_REJECTION_RESETS) * rxci.RFP_HOST_LOCK_WAIT_SECONDS
    board.run(observe, timeout=limit, label="observe the failing OTA updates on the UART",
              log=logs / "observe.log")


def failing_seconds(test: dict) -> int:
    return OTA_ROLLBACK_SECONDS if test["feature"] == "ota-rollback" else OTA_REJECTION_SECONDS


def failing_updates(test: dict, logs: Path, app: Path, payload: Path, version: str) -> tuple:
    """What an OTA test with failing updates installs, its older payload and version, the option of the observing tool, and
    the folders of the updates. The updates that the device must reject need the newer version on the board."""
    if test["feature"] == "ota-reject":
        running, older, older_version = rejection_images(logs, app, payload)
        return running, older, older_version, ["--older-version", older_version], REJECTED_FOLDERS
    return app, None, "", ["--rolled-back-version", version], ROLLBACK_FOLDERS


def ota_rx72n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """The board runs the normal application and updates itself to the candidate through AWS IoT OTA."""
    import rxci
    import rxci_aws

    common, app, candidate = builds
    failing = test["feature"] in ("ota-reject", "ota-rollback")
    config = board.config
    thing = config["thing"]
    alias = f"{thing}-ota-{os.environ.get('CI_PIPELINE_ID', '0')}-{os.environ.get('CI_JOB_ID', '0')}"
    role = os.environ.get(config["ota_service_role_variable"], "")
    values = {name: os.environ.get(config[name], "") for name in ("ota_bucket_variable", "ota_signing_profile_variable")}
    if not role or not all(values.values()):
        raise SystemExit("The OTA bucket, signing profile and service role variables are not available to this job.")
    if not role.startswith("arn:"):
        role = "arn:aws:iam::" + role
    folder = logs / "ota"
    folder.mkdir(parents=True, exist_ok=True)
    env = rxci_aws.environment(rxci.aws_session())
    try:
        # A thing of its own keeps other pipelines from consuming this one-shot OTA job.
        board.run([sys.executable, TOOLS / "manage_ephemeral_iot_thing.py", "create", "--base-thing-name", thing,
                   "--thing-name", alias, "--region", rxci.REGION,
                   "--owner-project-id", os.environ.get("CI_PROJECT_ID", "0"),
                   "--owner-pipeline-id", os.environ.get("CI_PIPELINE_ID", "0"),
                   "--owner-job-id", os.environ.get("CI_JOB_ID", "0"),
                   "--meta-json", folder / "ephemeral_thing_meta.json"], timeout=300,
                  label="create the thing of this run", env=env)
        running = app / "app.rsu"
        if failing:
            running, older, older_version, version, folders = failing_updates(
                test, logs, app / "app.rsu", candidate / "candidate.rsu", config["ota_candidate_version"])
            create_failing_updates(board, logs, alias, candidate / "candidate.rsu", older, candidate / "codesign_cert.pem",
                                    config["ota_candidate_version"], older_version, values["ota_bucket_variable"], role,
                                    f"{thing}-ota", env)
        else:
            board.run([sys.executable, TOOLS / "create_ota_update.py", "--artifact-dir", folder, "--thing-name", alias,
                       "--input-rsu", candidate / "candidate.rsu", "--file-version", config["ota_candidate_version"],
                       "--bucket", values["ota_bucket_variable"], "--signing-profile", values["ota_signing_profile_variable"],
                       "--role-arn", role, "--region", rxci.REGION, "--ota-id-prefix", f"{thing}-ota"], timeout=600,
                      label="create the OTA update", env=env)
        board.install(common, app, logs, rsu=running)
        provision = [sys.executable, TOOLS / "provision_rx72n.py", "--port", board.uart, "--baud", board.baud,
                     "--thing-name", alias, "--endpoint", endpoint(registry, test["tls"]),
                     "--cert", required_file(config["certificate_variable"]),
                     *private_key_arguments(board, test),
                     "--codesigner-cert", candidate / "codesign_cert.pem", "--format",
                     "--reset-cmd", board.reset_command(), "--reset-after-open", "--boot-wait", 12,
                     "--cli-timeout", 25, "--attempts", RX72N_PROVISION_ATTEMPTS, "--no-reset",
                     "--summary-json", logs / "provision_summary.json"]
        board.run(provision, timeout=RX72N_PROVISION_STEP_SECONDS, label="provision the device credentials")
        provision_tsip_keys(board, test)
        if failing:
            observe_failing_updates(board, test, logs, version)
            return require_failed_jobs(logs, rxci.aws_session(), alias, folders)
        observe = [sys.executable, TOOLS / "test_ota.py", "--port", board.uart, "--baud", board.baud,
                   "--timeout", 900, "--expected-version", config["ota_candidate_version"],
                   "--reset-cmd", board.reset_command(), "--reset-timeout", OTA_RESET_SECONDS,
                   "--reset-after-open", "--no-reset",
                   "--raw-log", folder / "ota_uart_raw.log", "--summary-json", folder / "ota_summary.json"]
        observe += require_tls(test)
        board.run(observe, timeout=1100 + rxci.RFP_HOST_LOCK_WAIT_SECONDS, label="observe the OTA update on the UART",
                  log=logs / "observe.log")
    finally:
        cleanup_ota(logs, rxci.aws_session)


def ota_rx65n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """OTA over the cellular link with a thing and certificate created for this run."""
    import rxci
    import rxci_aws

    common, app, candidate = builds
    failing = test["feature"] in ("ota-reject", "ota-rollback")
    config = board.config
    role = os.environ.get(config["ota_service_role_variable"], "")
    if not role:
        raise SystemExit(f"CI variable {config['ota_service_role_variable']} is not available to this job.")
    if not role.startswith("arn:"):
        role = "arn:aws:iam::" + role
    folder = logs / "ota"
    folder.mkdir(parents=True, exist_ok=True)
    running = app / "app.rsu"
    if failing:
        running, older, older_version, version, folders = failing_updates(
            test, logs, running, candidate / "candidate_payload.bin", config["ota_candidate_version"])
    board.install(common, app, logs, rsu=running)
    session = rxci.aws_session()
    name = f"{rxci_aws.owner()}-rx65n"
    tool = [sys.executable, TOOLS / "bg96_bootloader_integration.py"]
    serial = ["--uart-port", board.uart, "--baud", board.baud]
    programmer = ["--rfp-cli", board.rfp.executable, "--rfp-device", board.rfp.device, "--rfp-tool", board.rfp.tool,
                  "--rfp-interface", board.rfp.interface, "--rfp-speed", board.rfp.speed,
                  "--rfp-auth-id", board.rfp.auth_id]
    tsip = test["backend"] == "tsip"
    try:
        if tsip:
            base = os.environ.get(config["thing_variable"], "")
            if not base:
                raise SystemExit(f"CI variable {config['thing_variable']} is not available to this job.")
            name = f"{base}-ota-{os.environ.get('CI_PIPELINE_ID', '0')}-{os.environ.get('CI_JOB_ID', '0')}"
            board.run([sys.executable, TOOLS / "manage_ephemeral_iot_thing.py", "create", "--base-thing-name", base,
                       "--thing-name", name, "--region", rxci.REGION,
                       "--owner-project-id", os.environ.get("CI_PROJECT_ID", "0"),
                       "--owner-pipeline-id", os.environ.get("CI_PIPELINE_ID", "0"),
                       "--owner-job-id", os.environ.get("CI_JOB_ID", "0"),
                       "--meta-json", folder / "ephemeral_thing_meta.json"], timeout=300,
                      label="create the thing of this run", env=rxci_aws.environment(session))
            credentials = None
        else:
            credentials = rxci_aws.create_thing(session, name, config["iot_policy"])
        if failing:
            create_failing_updates(board, logs, name, candidate / "candidate_payload.bin", older,
                                    candidate / "codesign_cert.pem", config["ota_candidate_version"], older_version,
                                    config["ota_bucket"], role, "rx65n-bg96-ota",
                                    rxci_aws.environment(session))
        else:
            board.run([sys.executable, TOOLS / "create_bg96_ota_update.py", "--artifact-dir", folder, "--thing-name", name,
                       "--input-payload", candidate / "candidate_payload.bin",
                       "--file-version", config["ota_candidate_version"], "--bucket", config["ota_bucket"],
                       "--custom-signature-der", candidate / "candidate_payload.sig.der",
                       "--code-signer-cert", candidate / "codesign_cert.pem", "--role-arn", role,
                       "--region", rxci.REGION, "--ota-id-prefix", "rx65n-bg96-ota"], timeout=600,
                      label="create the OTA update", env=rxci_aws.environment(session))
        provision = [*tool, "--action", "provision-mqtt", *serial, *programmer, "--provision-cli-timeout", 25,
                     "--provision-char-delay", 0.002, "--provision-line-delay", 0.5, "--no-reset-after-provision"]
        env = {"RX65N_BG96_AWS_IOT_THING_NAME": name,
               "RX65N_BG96_AWS_IOT_ENDPOINT_OVERRIDE": endpoint(registry, test["tls"])}
        if tsip:
            # The tool takes the fixed certificate of the board from its CI variable.
            board.run([*provision, "--skip-private-key"], timeout=BG96_PROVISION_STEP_SECONDS, label="provision the device credentials",
                      env=env)
            provision_tsip_keys(board, test)
        else:
            with tempfile.TemporaryDirectory(prefix="rxci-") as temporary:
                certificate, key = Path(temporary) / "certificate.pem", Path(temporary) / "private_key.pem"
                certificate.write_text(credentials["certificate"], encoding="utf-8")
                key.write_text(credentials["private_key"], encoding="utf-8")
                board.watch("the private key made for this run", credentials["private_key"])
                board.run(provision, timeout=BG96_PROVISION_STEP_SECONDS, label="provision the device credentials",
                          env={**env, "AWS_IOT_CERT": str(certificate), "AWS_IOT_PRIVKEY": str(key)})
        board.run([sys.executable, TOOLS / "bg96_ota_prepare.py", *serial, *programmer,
                   "--code-signer-cert", candidate / "codesign_cert.pem"], timeout=BG96_OTA_PREPARE_STEP_SECONDS,
                  label="provision the code signing certificate")
        if failing:
            observe_failing_updates(board, test, logs, version)
            return require_failed_jobs(logs, rxci.aws_session(), name, folders)
        observe = [sys.executable, TOOLS / "bg96_ota_monitor.py", *serial, *programmer,
                   "--expected-version", config["ota_candidate_version"], "--timeout", 900, "--app-reset-retries", BG96_APP_RESET_RETRIES,
                   "--activate-reset-delay", 15, "--raw-log", folder / "ota_uart_raw.log", "--summary-json", folder / "ota_summary.json"]
        observe += require_tls(test)
        board.run(observe, timeout=BG96_OTA_MONITOR_STEP_SECONDS, label="observe the OTA update on the UART",
                  log=logs / "observe.log")
    finally:
        try:
            cleanup_ota(logs, rxci.aws_session)
        finally:
            rxci_aws.sweep(rxci.aws_session(), prefix=rxci_aws.owner())


def fleet_rx65n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """Fleet Provisioning over the cellular link. The claim credentials come from CI variables."""
    import rxci
    import rxci_aws

    common, app = builds
    board.install(common, app, logs)
    tool = [sys.executable, TOOLS / "bg96_bootloader_integration.py"]
    target = ["--uart-port", board.uart, "--baud", board.baud, "--rfp-cli", board.rfp.executable,
              "--rfp-device", board.rfp.device, "--rfp-tool", board.rfp.tool, "--rfp-interface", board.rfp.interface,
              "--rfp-speed", board.rfp.speed, "--rfp-auth-id", board.rfp.auth_id]
    env = {"RX65N_BG96_AWS_IOT_ENDPOINT_OVERRIDE": endpoint(registry, test["tls"])}
    board.run([*tool, "--action", "provision-fleet", *target], timeout=BG96_PROVISION_STEP_SECONDS,
              label="provision the claim credentials", env=env)
    observe = [sys.executable, TOOLS / "test_fleet_rx72n.py", "--label", "CK-RX65N BG96", "--log-port", board.uart,
               "--log-baud", board.baud, "--timeout", 900, "--app-reset-retries", 2,
               "--reset-cmd", board.reset_command(), "--reset-timeout", FLEET_RESET_SECONDS,
               "--summary-json", logs / "fleet_summary.json"]
    observe += require_tls(test)
    try:
        # Three attempts, each with one reset.
        board.run(observe, timeout=1500 + 3 * rxci.RFP_HOST_LOCK_WAIT_SECONDS,
                  label="observe Fleet Provisioning on the UART", log=logs / "observe.log")
    finally:
        rxci_aws.delete_fleet_resources(rxci.aws_session(), logs / "fleet_summary.json")


def mqtt_rx65n(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """Cellular board: the device credentials are created for this run and deleted at the end."""
    import configure_bg96_mqtt_credentials as bg96
    import rxci
    import rxci_aws

    common, app = builds
    board.install(common, app, logs)
    session = rxci.aws_session()
    name = f"{rxci_aws.owner()}-rx65n"
    tool = [sys.executable, TOOLS / "bg96_bootloader_integration.py"]
    target = ["--uart-port", board.uart, "--baud", board.baud, "--rfp-cli", board.rfp.executable,
              "--rfp-device", board.rfp.device, "--rfp-tool", board.rfp.tool, "--rfp-interface", board.rfp.interface,
              "--rfp-speed", board.rfp.speed, "--rfp-auth-id", board.rfp.auth_id]
    provision = [*tool, "--action", "provision-mqtt", *target, "--provision-cli-timeout", 25,
                 "--provision-char-delay", 0.002, "--provision-line-delay", 0.5, "--no-reset-after-provision"]
    env = {"RX65N_BG96_AWS_IOT_ENDPOINT_OVERRIDE": endpoint(registry, test["tls"])}
    try:
        if test["backend"] == "tsip":
            # The fixed thing and certificate of the board: the tool reads them from their CI variables.
            board.run([*provision, "--skip-private-key"], timeout=BG96_PROVISION_STEP_SECONDS, label="provision the device credentials",
                      env=env)
            provision_tsip_keys(board, test)
            name = bg96.env_value(bg96.DYNAMIC_THING_NAME_VARS)[0]
            device_certificate = bg96.normalize_certificate_pem(bg96.env_value(bg96.DYNAMIC_CLIENT_CERT_VARS)[0])
        else:
            credentials = rxci_aws.create_thing(session, name, board.config["iot_policy"])
            device_certificate = credentials["certificate"]
            with tempfile.TemporaryDirectory(prefix="rxci-") as folder:
                certificate, key = Path(folder) / "certificate.pem", Path(folder) / "private_key.pem"
                certificate.write_text(credentials["certificate"], encoding="utf-8")
                key.write_text(credentials["private_key"], encoding="utf-8")
                board.watch("the private key made for this run", credentials["private_key"])
                board.run(provision, timeout=BG96_PROVISION_STEP_SECONDS, label="provision the device credentials",
                          env={**env, "RX65N_BG96_AWS_IOT_THING_NAME": name, "AWS_IOT_CERT": str(certificate),
                               "AWS_IOT_PRIVKEY": str(key)})
        if test["feature"] == "reconnect":
            observe_reconnect(board, test, logs)
            return
        board.run([*tool, "--action", "reset-app", *target], timeout=BG96_RESET_APP_STEP_SECONDS,
                  label="start the application")
        observe = [*tool, "--action", "verify-mqtt", *target, "--require-mqtt-pubsub", "--app-startup-timeout", 420,
                   "--mqtt-timeout", 900, "--app-reset-retries", BG96_APP_RESET_RETRIES]
        observe += require_tls(test)
        board.run(observe, timeout=BG96_VERIFY_MQTT_STEP_SECONDS, label="observe cellular attach and MQTT on the UART",
                  log=logs / "observe.log")
        reconnect_after_server_disconnect(registry, board, test, name, device_certificate, logs)
        refuse_unverified_server(registry, board, test, logs, same_network=False)
    finally:
        rxci_aws.sweep(session, prefix=rxci_aws.owner())


def install_rx671(registry: dict, board: Board, kind: str, common: Path, app: Path, logs: Path,
                  *, fleet_observer: list | None = None) -> None:
    """Decrypt the application (it carries credentials) just for the install."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = hashlib.sha256(b"rxci image v1\0" + Path(
        required_file(board.config["image_secret_variable"][kind])).read_bytes().replace(b"\r", b"").strip()).digest()
    blob = (app / "app.rsu.enc").read_bytes()
    with tempfile.TemporaryDirectory(prefix="rxci-") as folder:
        rsu = Path(folder) / "app.rsu"
        rsu.write_bytes(AESGCM(key).decrypt(blob[:12], blob[12:], b"rxci"))
        board.install(common, app, logs, rsu=rsu, fleet_observer=fleet_observer)


def erase_application(board: Board) -> None:
    """Remove an application that carries credentials from the board."""
    board.run(board.rfp.erase_ota_install_areas_command(), label="erase the application (it carries credentials)")


def fleet_rx671(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """The application carries the Wi-Fi and claim credentials and registers itself."""
    import rxci
    import rxci_aws

    common, app = builds
    observe = [sys.executable, TOOLS / "test_fleet_rx72n.py", "--log-port", board.uart, "--log-baud", board.baud,
               "--timeout", 900, "--reset-cmd", board.reset_command(), "--reset-timeout", FLEET_RESET_SECONDS,
               "--app-reset-retries", RX671_FLEET_APP_RESET_RETRIES,
               "--label", f"RX671/Type 1YN {('TSIP' if test['backend'] == 'tsip' else 'software')}",
               "--summary-json", logs / "fleet_summary.json",
               "--junit-output", logs / "fleet-junit.xml"]
    observe += [*require_tls(test), "--minimum-tls-handshakes", 2]
    try:
        install_rx671(registry, board, "fleet", common, app, logs, fleet_observer=observe)
    finally:
        try:
            erase_application(board)
        finally:
            rxci_aws.delete_fleet_resources(rxci.aws_session(), logs / "fleet_summary.json")


def rx671_programmer(board: Board) -> list:
    return ["--rfp-cli", board.rfp.executable, "--rfp-device", board.rfp.device, "--rfp-tool", board.rfp.tool,
            "--rfp-interface", board.rfp.interface, "--rfp-speed", board.rfp.speed, "--rfp-auth-id", board.rfp.auth_id]


def tsip_thing(board: Board) -> tuple[str, str]:
    """Name of the CI variable that holds the fixed thing of the TSIP board, and the thing itself."""
    variable = board.config["tsip_thing_variable"]
    thing = os.environ.get(variable, "")
    if not thing:
        raise SystemExit(f"CI variable {variable} is not available to this job.")
    return variable, thing


def rx671_device(board: Board, test: dict) -> list:
    """Options for the fixed thing of the board. The thing name goes through an environment variable, so it is not echoed.

    TSIP: a plaintext private key never reaches the board: the wrapped client key belongs to the fixed certificate.
    """
    if test["backend"] == "tsip":
        return ["--thing-name-env", tsip_thing(board)[0],
                "--certificate", required_file(board.config["tsip_certificate_variable"]), "--tsip"]
    return ["--thing-name-env", board.config["thing_variable"],
            "--certificate", required_file(board.config["certificate_variable"]),
            "--private-key", required_file(board.config["private_key_variable"])]


def provision_rx671(registry: dict, board: Board, test: dict, device: list, bundle: Path, logs: Path, *,
                    server: str = "", root_ca: Path | None = None) -> None:
    """Provisioner image, then Wi-Fi, endpoint and device credentials through its CLI; TSIP keys through tsipprov.

    server and root_ca replace the endpoint and the root CA for the test with a server that cannot be verified. The data
    flash (8 KiB) has no room for the root CA besides the TSIP keys and every certificate, so the one of the code signer,
    which only an OTA update needs, is then left out.
    """
    board.run([sys.executable, TOOLS / "provision_rx671_ota.py", "--provisioner-mot", bundle / "provisioner.mot",
               "--bootloader-mot", bundle / "bootloader.mot", "--endpoint", server or endpoint(registry, test["tls"]),
               *device,
               *(["--root-ca", root_ca] if root_ca else ["--codesigner-certificate", bundle / "signer.crt.pem"]),
               "--codesigner-public-key", bundle / "signer.pub.pem", "--port", board.uart, "--baud", board.baud,
               *rx671_programmer(board), "--rfp-timeout", PROVISIONER_RFP_SECONDS, "--boot-timeout", 180,
               "--artifact-dir", logs / "provisioner"], timeout=PROVISIONER_STEP_SECONDS,
              label="provision Wi-Fi, the device credentials and the code signing key")


def ota_rx671(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """OTA over Wi-Fi. Wi-Fi and device credentials are entered through the provisioner, not compiled in.

    The TSIP backend uses the fixed thing and certificate of the board (they belong to its wrapped keys), so the
    thing is neither created nor deleted; only the OTA update, its job and its files are.
    """
    import rxci
    import rxci_aws

    (bundle,) = builds
    failing = test["feature"] in ("ota-reject", "ota-rollback")
    config = board.config
    tsip = test["backend"] == "tsip"
    role = os.environ.get(config["ota_service_role_variable"], "")
    bucket = os.environ.get(config["ota_bucket_variable"], "")
    if not role or not bucket:
        raise SystemExit("The OTA bucket and service role variables are not available to this job.")
    if not role.startswith("arn:"):
        role = "arn:aws:iam::" + role
    folder = logs / "ota"
    folder.mkdir(parents=True, exist_ok=True)
    session = rxci.aws_session()
    name = f"{rxci_aws.owner()}-rx671"
    erase_chip = [*board.rfp.common_command(), "-erase-chip", "-reset", "-noquery"]
    try:
        if tsip:
            name = tsip_thing(board)[1]
            credentials = None
        else:
            credentials = rxci_aws.create_thing(session, name, config["iot_policy"])
        baseline, versions = bundle / "baseline.rsu", (config["ota_baseline_version"], config["ota_candidate_version"])
        if failing:
            baseline, older, older_version, _, folders = failing_updates(
                test, logs, baseline, bundle / "candidate.ota.bin", config["ota_candidate_version"])
            if older:
                versions = (config["ota_candidate_version"], older_version)
            create_failing_updates(board, logs, name, bundle / "candidate.ota.bin", older, bundle / "signer.crt.pem",
                                    config["ota_candidate_version"], older_version, bucket, role, "rx671-ota",
                                    rxci_aws.environment(session), hide=(name,) if tsip else ())
        else:
            board.run([sys.executable, TOOLS / "create_bg96_ota_update.py", "--artifact-dir", folder, "--thing-name", name,
                       "--input-payload", bundle / "candidate.ota.bin", "--file-version", config["ota_candidate_version"],
                       "--bucket", bucket, "--custom-signature-der", bundle / "candidate.ota-signature.der",
                       "--code-signer-cert", bundle / "signer.crt.pem", "--certificate-name", "rx671-ota-signer.crt.pem",
                       "--role-arn", role, "--region", rxci.REGION, "--ota-id-prefix", "rx671-ota"], timeout=600,
                      label="create the OTA update", env=rxci_aws.environment(session), hide=(name,) if tsip else ())
        board.run(erase_chip, label="erase chip")
        if tsip:
            provision_rx671(registry, board, test, rx671_device(board, test), bundle, logs)
        else:
            with tempfile.TemporaryDirectory(prefix="rxci-") as temporary:
                certificate, key = Path(temporary) / "certificate.pem", Path(temporary) / "private_key.pem"
                certificate.write_text(credentials["certificate"], encoding="utf-8")
                key.write_text(credentials["private_key"], encoding="utf-8")
                board.watch("the private key made for this run", credentials["private_key"])
                provision_rx671(registry, board, test, ["--thing-name", name, "--certificate", certificate,
                                                        "--private-key", key], bundle, logs)
        observe = [sys.executable, TOOLS / "test_rx671_ota.py", "--baseline-rsu", baseline,
                   "--baseline-version", versions[0], "--candidate-version", versions[1],
                   *require_tls(test),
                   "--port", board.uart, "--baud", board.baud, *rx671_programmer(board),
                   "--rfp-timeout", RX671_OTA_RFP_SECONDS,
                   "--boot-timeout", 180, "--startup-reset-retries", RX671_OTA_STARTUP_RESETS, "--ota-timeout", failing_seconds(test) if failing else 900,
                   "--raw-log", folder / "ota_uart_raw.log",
                   "--summary-json", folder / "ota_summary.json", "--junit-output", folder / "ota-junit.xml"]
        if failing:
            observe.append("--expect-rejection" if older else "--expect-rollback")
        # rfp-cli releases the boot loader once and runs once per startup reset.
        board.run(observe, timeout=(600 + failing_seconds(test) if failing else 1500) + (1 + RX671_OTA_STARTUP_RESETS) * rxci.RFP_HOST_LOCK_WAIT_SECONDS,
                  label=f"observe the {'failing OTA updates' if failing else 'OTA update'} on the UART", log=logs / "observe.log")
        if failing:
            require_failed_jobs(logs, rxci.aws_session(), name, folders)
    finally:
        try:
            # The data flash holds the Wi-Fi passphrase and the device key of this run.
            board.run(erase_chip, label="erase chip (it holds credentials)")
        finally:
            try:
                cleanup_ota(logs, rxci.aws_session)
            finally:
                rxci_aws.sweep(rxci.aws_session(), prefix=rxci_aws.owner())


def install_rx671_baseline(registry: dict, board: Board, test: dict, device: list, bundle: Path, logs: Path, **settings) -> None:
    """The provisioner image starts only on an erased chip: the boot loader leaves the code flash in dual-bank mode."""
    board.run([*board.rfp.common_command(), "-erase-chip", "-reset", "-noquery"], label="erase chip")
    provision_rx671(registry, board, test, device, bundle, logs, **settings)
    board.download(bundle / "baseline.rsu", logs)


def mqtt_rx671(registry: dict, board: Board, test: dict, builds: list, logs: Path) -> None:
    """The baseline application of the OTA bundle: no credentials in the build, they are entered through the provisioner."""
    (bundle,) = builds
    device = rx671_device(board, test)
    try:
        install_rx671_baseline(registry, board, test, device, bundle, logs)
        if test["feature"] == "reconnect":
            observe_reconnect(board, test, logs)
            return
        observe = [sys.executable, TOOLS / "ci" / "test_rx671_wifi_uart.py", "--port", board.uart, "--baud", board.baud,
                   "--timeout", WIFI_UART_SECONDS, "--mode", "mqtt", "--reset-cmd", board.reset_command(),
                   "--reset-timeout", WIFI_UART_RESET_SECONDS, "--startup-retries", WIFI_UART_ATTEMPTS - 1,
                   *require_tls(test),
                   "--output-log", logs / "uart.log", "--junit-output", logs / "uart-junit.xml"]
        board.run(observe, timeout=WIFI_UART_STEP_SECONDS, label="observe Wi-Fi and MQTT on the UART",
                  log=logs / "observe.log")
        reconnect_after_server_disconnect(
            registry, board, test, os.environ[device[device.index("--thing-name-env") + 1]],
            Path(device[device.index("--certificate") + 1]).read_text(encoding="ascii"), logs)
        refuse_unverified_server_rx671(registry, board, test, device, bundle, logs)
    finally:
        # The data flash holds the Wi-Fi passphrase and the device credentials.
        board.run([*board.rfp.common_command(), "-erase-chip", "-reset", "-noquery"], label="erase chip (it holds credentials)")


def refuse_unverified_server_rx671(registry: dict, board: Board, test: dict, device: list, bundle: Path, logs: Path) -> None:
    """Like refuse_unverified_server. The application has no CLI, so each case installs the board again.

    Nothing is restored: the test erases the chip at the end.
    """
    import test_tls_rejection as rejection

    relay = test["tls"] == "tls13"
    with tempfile.TemporaryDirectory(prefix="rxci-") as folder:
        root_ca = Path(folder) / "other_root_ca.pem"
        root_ca.write_text(rejection.other_root_ca(), encoding="ascii")
        for case, settings in (
                ("hostname", {"server": rejection.other_name(endpoint(registry, test["tls"]), relay)}),
                ("root-ca", {"root_ca": root_ca})):
            case_logs = logs / f"refuse-{case}"
            case_logs.mkdir(parents=True, exist_ok=True)
            install_rx671_baseline(registry, board, test, device, bundle, case_logs, **settings)
            command = [sys.executable, TOOLS / "test_tls_rejection.py", "--port", board.uart, "--baud", board.baud,
                       "--reset-cmd", board.reset_command(), "--timeout", TLS_REJECTION_SECONDS[board.name],
                       "--provisioned", "--case", case]
            if relay and case == "hostname":
                command.append("--relay")
            board.run(command, timeout=120 + TLS_REJECTION_SECONDS[board.name] + rxci.RFP_HOST_LOCK_WAIT_SECONDS,
                      label=f"refuse a server that cannot be verified ({case})", log=case_logs / "tls_rejection.log")


RECIPES = {("rx72n", "mqtt"): mqtt_rx72n, ("rx72n", "reconnect"): mqtt_rx72n, ("rx72n", "fleet"): fleet_rx72n, ("rx72n", "ota"): ota_rx72n,
           ("rx65n", "mqtt"): mqtt_rx65n, ("rx65n", "reconnect"): mqtt_rx65n, ("rx65n", "fleet"): fleet_rx65n, ("rx65n", "ota"): ota_rx65n,
           ("rx671", "mqtt"): mqtt_rx671, ("rx671", "reconnect"): mqtt_rx671, ("rx671", "fleet"): fleet_rx671, ("rx671", "ota"): ota_rx671,
           ("rx72n", "ota-reject"): ota_rx72n, ("rx65n", "ota-reject"): ota_rx65n, ("rx671", "ota-reject"): ota_rx671,
           ("rx72n", "ota-rollback"): ota_rx72n, ("rx65n", "ota-rollback"): ota_rx65n, ("rx671", "ota-rollback"): ota_rx671}


def write_junit(path: Path, name: str, seconds: float, failure: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = f"<failure message={quoteattr(failure[:200])}>{escape(failure)}</failure>" if failure else ""
    path.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="rxci" tests="1" failures="{1 if failure else 0}">'
        f'<testcase classname="rxci" name={quoteattr(name)} time="{seconds:.1f}">{body}</testcase></testsuite>\n',
        encoding="utf-8")


def step_name(error: subprocess.SubprocessError) -> str:
    """Name of the failed step: the label given to Board.run, or the tool of a command started without it."""
    if hasattr(error, "step"):
        return error.step
    command = error.cmd if isinstance(error.cmd, (list, tuple)) else [error.cmd]
    return Path(str(command[1] if len(command) > 1 else command[0])).name


def run_test(registry: dict, test: dict, builds: list, logs: Path) -> int:
    recipe = RECIPES.get((test["board"], test["feature"]))
    if recipe is None or not test["ready"]:
        raise SystemExit(f"Test is not implemented yet: {test['name']}")
    logs.mkdir(parents=True, exist_ok=True)
    board = Board(registry, test["board"])
    started = time.monotonic()
    failure = ""
    unexpected = None
    # A cancelled job receives SIGTERM: leave through the finally blocks instead of dying in place.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("the job was cancelled"))
    board.lock()
    try:
        board.check_rx72n_lease()
    except (RuntimeError, OSError) as error:
        failure = str(error)
        write_junit(logs / "junit.xml", test["name"], time.monotonic() - started, failure)
        print(f"FAIL  {test['name']}  {failure}", flush=True)
        return 1
    try:
        recipe(registry, board, test, builds, logs)
        rxci_ota_times.write(test, logs)
        rxci_ota_memory.check(test, logs)
    except subprocess.CalledProcessError as error:
        failure = f"step failed with exit code {error.returncode}: {step_name(error)}"
    except subprocess.TimeoutExpired as error:
        failure = f"step exceeded {error.timeout:.0f} s: {step_name(error)}"
    except (RuntimeError, OSError, ValueError) as error:
        failure = f"{type(error).__name__}: {error}"
    except SystemExit as error:
        failure = str(error)
    except Exception as error:  # For example a botocore ClientError of the AWS cleanup.
        failure = f"{type(error).__name__}: {error}"
        unexpected = error
    finally:
        try:
            if test["board"] == "rx72n" and (test.get("backend") == "compat" or test["feature"] == "reconnect"):
                board.park()
            else:
                board.rest()
        except (subprocess.SubprocessError, OSError) as error:
            failure = failure or f"could not park the board: {error}"
    leak = check_logs(logs, board.secrets)
    if leak:
        failure = f"credentials in the logs: {leak}" + (f" ({failure})" if failure else "")
    seconds = time.monotonic() - started
    left = cleanup_left(logs)
    if left:
        failure = failure or f"the AWS cleanup did not finish: {', '.join(left)}"
    write_junit(logs / "junit.xml", test["name"], seconds, failure)
    if left:
        # No "finished" mark: after_script (finish_test) deletes them again.
        print(f"The AWS cleanup did not finish ({', '.join(left)}); after_script will try again.", flush=True)
    elif unexpected is None:
        (logs / "finished").write_text("the test process parked the board and cleaned up\n", encoding="utf-8")
    print(f"{'FAIL' if failure else 'PASS'}  {test['name']}  {seconds:.0f} s  {failure}", flush=True)
    if unexpected is not None:
        raise unexpected  # Shows the traceback; without the "finished" mark after_script cleans up again.
    return 1 if failure else 0


def finish_test(registry: dict, test: dict, logs: Path, aws_session) -> int:
    """after_script of a test job. Does the cleanup again when the test process could not finish it."""
    from rxci import needs_aws_cleanup

    if (logs / "finished").is_file():
        return 0
    print("The test process did not finish its cleanup (cancelled or timed out). Cleaning up now.", flush=True)
    board = Board(registry, test["board"])
    if board.try_lock():
        try:
            board.check_rx72n_lease()
            board.park()
        except (RuntimeError, subprocess.SubprocessError, OSError) as error:
            print(f"could not park the board: {error}", flush=True)
    else:
        print(f"{board.name} is in use by another job; it is not parked here.", flush=True)
    if not needs_aws_cleanup(test):
        return 0

    import rxci_aws

    try:
        session = aws_session()
        rxci_aws.activate_certificate(session, logs / INACTIVE_CERTIFICATE)
        deleted = rxci_aws.sweep(session, prefix=rxci_aws.owner())
        deleted += rxci_aws.delete_fleet_resources(session, logs / "fleet_summary.json")
        cleanup_ota(logs, aws_session)
        print(f"deleted {len(deleted)} AWS resource(s) of this job", flush=True)
    except SystemExit as error:
        print(f"AWS cleanup skipped: {error}", flush=True)
    return 0
