"""Build and measure the existing non-TLS-1.2 RX72N, BG96 and RX671 profiles."""
import ast
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile

import rxci_build
from rxci_benchmark_diagnostics import redact_text
from rxci_peer_capture import capture_peer
from rxci_process import logs_in_ram, run_tree
from rxci_runner import START_WAIT_SECONDS


# How long the RX65N measures depends on the uplink of the cellular network (Issue #307). Its monitor stops a measurement
# in which no trial ends for 30 minutes. This limit only has to fit into the script time of the job (185 minutes).
BG96_OBSERVE_SECONDS = 175 * 60
CERTIFICATE = "RX671_TSIP_LANBENCH_CLIENT_CERT_PEM"
WIFI = ("SAFFTI_001_WIFI_SSID", "SAFFTI_001_WIFI_PASSPHRASE")

# The pinned RX671 builders configure AWS IoT whenever any of these certificate
# inputs are present. A LAN-only build must inherit none of them.
RX671_MQTT_BUILD_SELECTORS = (
    "RX671_EK_AWS_IOT_CERT_PEM", "RX671_EK_AWS_IOT_CERT_PEM_FILE",
    "AWS_IOT_CERT_PEM", "AWS_IOT_CERT_FILE",
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def yaml_string(repo, name):
    """Read one quoted, top-level variable from the pinned benchmark definition."""
    text = (repo / ".gitlab-ci.yml").read_text(encoding="utf-8")
    matches = re.findall(rf'^  {re.escape(name)}: "([^"\r\n]+)"\s*$', text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"Pinned CI definition does not define exactly one {name}")
    return matches[0]


def invoke(repo, argv, *, env=None, log=None, timeout=1500, pass_fds=(), accepted_exit_codes=(0,)):
    # Upstream tools write peer addresses, UART messages or command arguments.
    # Keep these files in the unexported job checkout.
    if log is None:
        run_tree(argv, cwd=repo, env=env, timeout=timeout, check=True, pass_fds=pass_fds)
        return
    with logs_in_ram(argv, log) as (argv, output), output.open("ab") as stream:
        try:
            result = run_tree(argv, cwd=repo, env=env, timeout=timeout,
                              stdout=stream, stderr=subprocess.STDOUT, pass_fds=pass_fds)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{log.stem} timed out") from None
    if result.returncode not in accepted_exit_codes:
        raise RuntimeError(f"{log.name.removesuffix('.log')} failed (exit {result.returncode})")



def rx72n_observation_seconds(repo, manifest):
    """Budget 178's full single- and dual-stream matrix from its pinned sources."""
    source = repo / ("Projects/aws_ether_rx72n_envision_kit/e2studio_ccrx/"
                     "src/application_code/network_benchmark.c")
    defines = dict(re.findall(r"(?m)^#define[ 	]+(LANBENCH_[A-Z_]+)[ 	]+\([ 	]*([0-9]+)U[ 	]*\)",
                              source.read_text(encoding="utf-8")))
    summary = ast.parse((repo / "tools/ci/summarize_lanbench.py").read_text(encoding="utf-8"))
    expected = {"SINGLE_CONDITIONS", "DUAL_CONDITIONS"}
    phases = {target.id: len(ast.literal_eval(statement.value))
              for statement in summary.body if isinstance(statement, ast.Assign)
              for target in statement.targets if isinstance(target, ast.Name) and target.id in expected}
    workload = manifest["measurement_settings"]
    runs = workload["NETWORK_BENCH_WARMUP_RUNS"] + workload["NETWORK_BENCH_MEASURED_RUNS"]
    single, dual = phases["SINGLE_CONDITIONS"], phases["DUAL_CONDITIONS"]
    io_budget = int(defines["LANBENCH_SOCKET_TIMEOUT_MS"])
    quiet = int(defines["LANBENCH_CPU_QUIET_WINDOW_MS"])
    # Allow one I/O interval per stream, including the second-worker wait,
    # and a quiet window per run. The extra two minutes cover reset/network startup
    # and small protocol/processing delays. This is a budget, not a throughput floor.
    budget = (int(defines["LANBENCH_START_DELAY_MS"]) + 120_000
              + runs * (io_budget * (single + 2 * dual) + quiet * (single + dual)))
    return (budget + 999) // 1000


def set_rx72n_observation_timeout(repo, seconds):
    """Adapt the monitor and its wait in the disposable pinned 178 checkout."""
    path = repo / "tools/measure.py"
    script = path.read_text(encoding="utf-8")
    named = re.search(r"(?m)^MEASUREMENT_TIMEOUT_SECONDS = [0-9]+(?:[ \t]*\*[ \t]*[0-9]+)?$", script)
    if named is not None:
        script = script[:named.start()] + f"MEASUREMENT_TIMEOUT_SECONDS = {seconds}" + script[named.end():]
        path.write_text(script, encoding="utf-8")
        return

    monitor, = re.finditer(r'("--timeout", )"([0-9]+)"(, "--log", str\(uart_log\))', script)
    wait, = re.finditer(r"(monitor\.wait\(timeout=)([0-9]+)(\))", script)
    grace = int(wait[2]) - int(monitor[2])
    if grace <= 0:
        raise ValueError("178 monitor wait must allow the observer to exit")
    script = (script[:monitor.start(2)] + str(seconds) + script[monitor.end(2):wait.start(2)]
              + str(seconds + grace) + script[wait.end(2):])
    path.write_text(script, encoding="utf-8")


def rx671_compiler_timeout(parent):
    script = (parent / "tools/build_headless_rx671_wifi.ps1").read_text(encoding="utf-8")
    seconds, = re.findall(r"(?m)^\s*\[int\]\$E2StudioTimeoutSeconds\s*=\s*([0-9]+)\s*,", script)
    return seconds


def invoke_compile(repo, argv, *, env):
    """Show the headless wrapper and compiler output regardless of the exit status."""
    console = repo / "compile.log"
    try:
        invoke(repo, argv, env=env, log=console, timeout=1500 + START_WAIT_SECONDS)
    finally:
        # Local generated C headers escape the Wi-Fi passphrase as a string.
        passphrase = env.get(WIFI[1], "")
        escaped = passphrase.replace("\\", "\\\\").replace('"', '\\"')
        for path in (console, repo / "rx671_wifi_e2studio_build.log", repo / "e2studio_build.log"):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                print(f"Could not read {path.name}", flush=True)
                continue
            print(f"--- {path.name} ---", flush=True)
            print(redact_text(text, (passphrase, escaped)), flush=True)


def rx671_tls13_peer_port():
    port = int(os.environ.get("RX671_TSIP_LANBENCH_TLS13_PORT", "5443"))
    if not 1 <= port <= 65535:
        raise ValueError("RX671_TSIP_LANBENCH_TLS13_PORT must be between 1 and 65535")
    return port


def build_firmware(repo, parent, firmware, entry, registry):
    project = entry["project_id"]
    profile = entry["variant"]
    cli = os.environ.get("E2STUDIO_CLI") or registry["e2studio_cli"]
    env = {**os.environ, "CI_PROJECT_DIR": str(repo)}
    job = os.environ.get("CI_JOB_ID")
    prefix = f"rxbench-{job}-" if job else "rxbench-"
    with tempfile.TemporaryDirectory(prefix=prefix, dir=registry["workspace_root"]) as work:
        work = Path(work)
        workspace = work / "e2"
        if project == 190:
            mot = repo / "HardwareDebug" / "tsip_mbedtls13.mot"
            if profile == "software-throughput":
                metadata = repo / ".cproject"
                text = metadata.read_bytes()
                anchor = b'value="MBEDTLS_CONFIG_FILE=&lt;&quot;benchmark_mbedtls_config_with_tsip13.h&quot;&gt;"/>'
                if text.count(anchor) != 1:
                    raise ValueError("TLS 1.3 throughput compiler configuration anchor is ambiguous")
                define = b'<listOptionValue builtIn="false" value="LANBENCH_TLS13_SOFTWARE_THROUGHPUT=1"/>'
                metadata.write_bytes(text.replace(anchor, anchor + define))
            invoke_compile(repo, ["pwsh", "-NoProfile", "-File", parent / "tools/build_rx_e2studio_project.ps1",
                          "-Executable", cli, "-Workspace", workspace, "-ProjectPath", repo,
                          "-OutputLog", repo / "e2studio_build.log", "-TimeoutSeconds", "1200",
                          "-ExpectedOutputs", mot], env=env)
            env["MBEDTLS_BUILD_VARIANT"] = profile
            invoke(repo, ["pwsh", "-NoProfile", "-File", "tools/ci/write_benchmark_manifest.ps1",
                          "-ProjectRoot", repo, "-OutputPath", firmware / "upstream.json"],
                   env=env, log=repo / "manifest.log")
        elif project == 146:
            mot = repo / "HardwareDebug/ck_rx65n_v1_bg96.mot"
            tsip_version = {"tsip-tls12": "12", "tsip-tls13": "13"}.get(profile)
            tls_arguments = (f"-TsipTlsVersion {tsip_version}" if tsip_version else
                             "-NewTlsDirectory $env:RXCI_BENCH_TLS_DIRECTORY")
            # PowerShell -File cannot pass a Boolean parameter as a native string.
            invoke_compile(repo, ["pwsh", "-NoProfile", "-Command",
                          "& ./tools/ci/build_bg96_benchmark.ps1 -Executable $env:E2STUDIO_CLI "
                          "-Workspace $env:RXCI_BENCH_WORKSPACE -OutputLog ./e2studio_build.log "
                          "-HardwareRequested $true -RuntimeEndpoint "
                          + tls_arguments],
                   env={**env, "E2STUDIO_CLI": cli, "RXCI_BENCH_WORKSPACE": str(workspace),
                        "RXCI_BENCH_TLS_DIRECTORY": str(firmware.with_name("tls"))})
        else:
            software = project == 212
            if not all(os.environ.get(name) for name in WIFI):
                raise ValueError("RX671 speed build requires the /oss Wi-Fi variables")
            prefix = "RX671_SOFTWARE_BENCHMARK" if software else "RX671_BENCHMARK"
            for suffix, source in zip(("SSID", "PASSPHRASE"), WIFI, strict=True):
                env[f"{prefix}_WIFI_{suffix}"] = os.environ[source]
                env[f"RX671_EK_WIFI_{suffix}"] = os.environ[source]
            for name in RX671_MQTT_BUILD_SELECTORS:
                env.pop(name, None)
            script = ("tools/build_rx671_software_benchmark.ps1" if software
                      else "tools/build_rx671_benchmark_profile.ps1")
            project_path = yaml_string(repo, "PROJECT_REL_PATH")
            mot = repo / project_path / "HardwareDebug" / (yaml_string(repo, "PROJECT_NAME") + ".mot")
            timeout = ["-E2StudioTimeoutSeconds", rx671_compiler_timeout(parent)]
            port = ["-LanbenchTlsPort", str(rx671_tls13_peer_port())] if project == 221 and profile == "lanbench-tls13" else []
            # Without this switch, project 212 replaces the commit under test with its own pin.
            source = ["-UseExistingParent"] if software else []
            invoke_compile(repo, ["pwsh", "-NoProfile", "-File", script, "-ProjectRoot", repo,
                          "-Profile", profile, "-E2Studio", cli, "-Workspace", workspace, *timeout, *port, *source,
                          "-LanbenchHost", yaml_string(repo, prefix + "_HOST"),
                          "-LanbenchBytes", yaml_string(repo, prefix + "_BYTES"),
                          "-StartDelayMs", yaml_string(repo, prefix + "_START_DELAY_MS")],
                   env=env)
        sign(parent, mot, firmware, entry, registry, work)


def sign(parent, mot, firmware, entry, registry, work):
    board = entry["board"]
    rsu = work / "app.rsu"
    script = {"rx72n": "build_fwup_v2_rsu.py", "rx65n": "create_bg96_rsu.py",
              "rx671": "build_rx671_fwup_v2_rsu.py"}[board]
    extra = ["--prm", "tools/fwup/rx72n_envision_kit_dual_bank.prm.csv",
             "--format", "legacy-full-rsu"] if board == "rx72n" else []
    invoke(parent, [sys.executable, Path("tools") / script, "--mot", mot,
                    "--key", parent / "sample_keys/secp256r1.privatekey", "--output", rsu, *extra],
           log=mot.parents[1] / "sign.log")
    if board == "rx671":
        # The LAN firmware embeds Wi-Fi settings. Use the parent's existing
        # encrypted-firmware mechanism.
        rxci_build.encrypt_file(rsu, firmware / "app.rsu.enc", rxci_build.image_key(registry, board, "app"))
    else:
        (firmware / "app.rsu").write_bytes(rsu.read_bytes())


def load_script(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def provision_190(parent, repo, variant, board, env, fd):
    # The standalone runtime tool normally binds to the benchmark gitlink.
    # In the parent pipeline the source and artifacts were already checked
    # against CI_COMMIT_SHA. Supply that verified parent to the same tool.
    command = (
        "import sys; from pathlib import Path; "
        "sys.path.insert(0, 'tools/ci'); import provision_rx72n_benchmark_runtime as p; "
        "p.context = lambda *_a, **_kw: (Path(sys.argv[2]).resolve(), None, None, None); "
        "p.main()"
    )
    invoke(repo, [*with_lease(fd), sys.executable, "-c", command, "--parent", parent, "--variant", variant],
           env=env, log=repo / "provision.log", timeout=300, pass_fds=(fd,))
    board.run(board.rfp.run_command(), label="start TLS 1.3 benchmark")


def with_lease(fd):
    """Adapt the parent's held descriptor to the standalone tools' FD 9 convention."""
    return ["bash", "-c", 'fd=$1; shift; eval "exec 9>&$fd"; exec "$@"', "rxci", str(fd)]


def measure_firmware(repo, parent, firmware, logs, entry, registry, peer, finish=False):
    from rxci_board import Board

    project, variant = entry["project_id"], entry["variant"]
    board = Board(registry, entry["board"])
    state = repo / "park-pending"
    if finish:
        if state.is_file():
            board.lock()
            board.park()
            state.unlink()
        return
    if project in (212, 221):
        key_name = registry["boards"]["rx671"]["image_secret_variable"]["app"]
        if not Path(os.environ.get(key_name, "")).is_file():
            raise ValueError(f"{key_name} must be a GitLab file variable")
    if project == 221 and variant != "tcp":
        certificate = Path(os.environ.get(CERTIFICATE, ""))
        if not certificate.is_file():
            raise ValueError(f"{CERTIFICATE} must be a GitLab file variable")
    if project == 146:
        if not peer:
            raise ValueError("Missing the pipeline's BG96 peer")
        peer_tool = load_script(repo / "tools/aws/bench_peer.py")
        if not peer_tool.ping(peer["host"], peer["port"]):
            raise RuntimeError("BG96 EC2 peer did not answer PING from the measurement runner")
        print("BG96 EC2 peer answered PING from the measurement runner", flush=True)
    if project == 212:
        check_lanbench_peer(repo, "RX671_SOFTWARE_BENCHMARK_HOST")

    from install_normal_boot import check_bench_lease, check_ci_identity, check_devices

    board.lock()
    fd = board._lock.fileno()
    check_bench_lease(board.target, fd)
    check_ci_identity(board.target)
    check_devices(board.target)
    if project == 221:
        if variant == "lanbench-tls13":
            check_lanbench_peer(repo, "RX671_BENCHMARK_HOST", (rx671_tls13_peer_port(),))
        else:
            check_lanbench_peer(repo, "RX671_BENCHMARK_HOST")
    env = {**os.environ, "DEVICE_LOCK_ALREADY_HELD": "true", "DEVICE_LOCK_HELD_FD": str(fd),
           "TSIP_DEVICE_LOCK_HELD": "true", "CI_PROJECT_DIR": str(repo)}
    def stop(_number, _frame):
        raise SystemExit("Benchmark interrupted")

    signal.signal(signal.SIGTERM, stop)
    state.touch()
    installed = False
    try:
        if entry["board"] == "rx671":
            from rxci_board import install_rx671

            install_rx671(registry, board, "app", firmware / "common", firmware, repo)
        else:
            board.install(firmware / "common", firmware, repo)
        installed = True

        if project == 190:
            provision_190(parent, repo, variant, board, env, fd)
            log = repo / "lanbench.log"
            invoke(repo, [sys.executable, "tools/ci/monitor_lanbench.py", "--port", board.uart,
                          "--baud", str(board.baud), "--timeout", "480", "--log", log],
                   env=env, log=repo / "measure.log", timeout=510)
            invoke(repo, [sys.executable, "tools/ci/summarize_lanbench.py", "--log", log,
                          "--manifest", firmware / "upstream.json", "--output", logs / "summary.json"],
                   log=repo / "summary.log")
        elif project == 146:
            # Standalone lease validation defaults to FD 9. A child shell
            # duplicates the descriptor already held by this process.
            command = [*with_lease(fd), sys.executable, "tools/ci/monitor_bg96_probe.py", "--parent", parent,
                       "--benchmark-sha", entry["commit"], "--endpoint-label", "pipeline-peer",
                       "--server-host", peer["host"], "--server-port", str(peer["port"]),
                       "--runtime-endpoint", "--tls", "--timeout", str(BG96_OBSERVE_SECONDS),
                       "--raw-log", repo / "bg96-uart.log", "--summary", logs / "summary.json",
                       "--junit", logs / "junit.xml"]
            if entry["backend"] == "tsip":
                command += ["--tsip-version", "12" if entry["tls"] == "tls12" else "13"]
            invoke(repo, command, env=env, log=repo / "observe.log", timeout=BG96_OBSERVE_SECONDS + 60,
                   pass_fds=(fd,))
        else:
            measure_rx671(repo, logs, board, project, variant, env, fd)
    finally:
        try:
            if installed and project == 190:
                restore_logs = repo / "normal-restore"
                restore_logs.mkdir()
                board.install(firmware / "common", firmware, restore_logs, rsu=firmware / "restore.rsu")
        finally:
            board.park()
            state.unlink()


def check_lanbench_peer(repo, variable, ports=(5001, 5443)):
    host = yaml_string(repo, variable)
    for port in ports:
        try:
            with socket.create_connection((host, port), timeout=5):
                pass
        except OSError:
            raise RuntimeError("LAN benchmark peer is unavailable") from None


def measure_rx671(repo, logs, board, project, variant, env, fd):
    from rxci import RFP_HOST_LOCK_WAIT_SECONDS as lock_wait

    uart = ["--port", board.uart, "--baud", str(board.baud)]
    interpreter = [sys.executable]
    if project == 221:
        interpreter.append("-u")
        observe_seconds = int(yaml_string(repo, "RX671_BENCHMARK_TIMEOUT_SECONDS"))
        if observe_seconds <= 0:
            raise ValueError("RX671_BENCHMARK_TIMEOUT_SECONDS must be positive")
        options = ["--profile", variant, "--timeout", str(observe_seconds)]
        provision_seconds = int(yaml_string(repo, "RX671_TSIP_PROVISION_TIMEOUT_SECONDS"))
        chunk_size = yaml_string(repo, "RX671_TSIP_PROVISION_CHUNK_SIZE")
        process_timeout = observe_seconds + 30  # Let the observer write its summary and exit.
        # Both provisioning tools of 221 allow 60 s for one reset command (--reset-timeout default).
        reset_seconds = lock_wait + 60
        if variant != "tcp":
            # tools/provision.py resets at most twice (a fresh reset after an expired CLI window).
            invoke(repo, [*interpreter, "tools/provision.py", *uart, "--thing-name", "lanbenchd",
                          "--endpoint", "lanbenchd.local", "--cert", os.environ[CERTIFICATE],
                          "--cert-only", "--reset-cmd", board.reset_command(), "--reset-after-open",
                          "--reset-timeout", str(reset_seconds), "--no-reset", "--quiet"],
                   env=env, log=repo / "certificate.log", timeout=300 + 2 * lock_wait, pass_fds=(fd,))
        reset = (["--reset-cmd", board.reset_command(), "--reset-timeout", str(reset_seconds),
                  "--provision-if-prepare-fails"] if variant == "tcp" else [])
        invoke(repo, [*interpreter, "tools/provision_tsip_over_uart.py", "--target", "rx671",
                      "--root-ca", "lanbenchd", *uart, "--chunk-size", chunk_size, "--timeout", str(provision_seconds),
                      *reset, "--reset-after"], env=env, log=repo / "provision.log",
               timeout=400 + (lock_wait if reset else 0), pass_fds=(fd,))
    else:
        # The upstream observer can reset and repeat once on a throughput floor failure.
        observe_seconds = int(yaml_string(repo, "RX671_SOFTWARE_BENCHMARK_THROUGHPUT_TIMEOUT_SECONDS"))
        if observe_seconds <= 0:
            raise ValueError("RX671_SOFTWARE_BENCHMARK_THROUGHPUT_TIMEOUT_SECONDS must be positive")
        # The lock wait, then the 30 s that this step allowed the reset command itself so far.
        reset_seconds = lock_wait + 30
        options = ["--profile", variant, "--expected-bytes", yaml_string(repo, "RX671_SOFTWARE_BENCHMARK_BYTES"),
                   "--timeout", str(observe_seconds), "--reset-command", board.reset_command(),
                   "--reset-timeout", str(reset_seconds)]
        process_timeout = 2 * (observe_seconds + reset_seconds) + 30
    script = ("tools/ci/rx671_software_lanbench_uart.py" if project == 212 else "tools/ci/rx671_lanbench_uart.py")
    capture = (capture_peer(repo) if project == 221 and variant in ("tls-source", "lanbench-tls12", "lanbench-tls13")
               else contextlib.nullcontext())
    with capture:
        invoke(repo, [*interpreter, script, *uart, *options, "--output-log", repo / "lanbench.log",
                      "--summary-json", logs / "summary.json", "--junit-output", logs / "junit.xml"],
               env=env, timeout=process_timeout, log=repo / "observe.log",
               accepted_exit_codes=(0, 1) if project == 221 else (0,))


def lanbench_ca_files():
    configured = os.environ.get("LANBENCH_CA_DIR", "").strip()
    if not configured:
        raise RuntimeError("LANBENCH_CA_DIR is required for the TSIP benchmark peer")
    directory = Path(configured)
    if not directory.is_dir():
        raise RuntimeError(f"LANBENCH_CA_DIR is not a directory: {directory}")
    ca, key = directory / "rootca.crt", directory / "rootca.key"
    for path in (ca, key):
        if not path.is_file() or not os.access(path, os.R_OK):
            raise RuntimeError(f"LANBENCH CA file is missing or not readable: {path}")
    return ca, key


def peer_error_detail(error):
    """Report structured AWS metadata without exposing response bodies or commands."""
    response = getattr(error, "response", None)
    operation = getattr(error, "operation_name", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code", "")
        if (isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", code)
                and isinstance(operation, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", operation)):
            return f"AWS operation {operation}, error {code}"
    safe_peer_errors = {
        "Cellular TLS peer certificate does not verify",
        "Cellular TLS peer did not answer for both versions",
        "Invalid Cellular benchmark certificate files",
        "user data is too large",
    }
    if str(error) in safe_peer_errors:
        return str(error)
    return type(error).__name__


def peer_action(repo, action, path, pipeline, tls_directory, *, tsip=False):
    from rxci import aws_session

    if tsip and action == "peer-up":
        ca, key = lanbench_ca_files()
    module = load_script(repo / "tools/aws/bench_peer.py")
    stage = "prepare job workspace"
    try:
        with contextlib.ExitStack() as stack:
            log = stack.enter_context((repo / "peer.log").open("w", encoding="utf-8"))
            stack.enter_context(contextlib.redirect_stdout(log))
            stack.enter_context(contextlib.redirect_stderr(log))
            if tsip and action == "peer-up":
                stage = "issue TSIP server certificate"
                work = stack.enter_context(tempfile.TemporaryDirectory(prefix="rx65n-tsip-leaf-"))
                tls_directory = Path(work) / "tls"
                result = subprocess.run(
                    [sys.executable, repo / "tools/ci/generate_benchmark_tls.py", tls_directory,
                     "--issuer-ca", ca, "--issuer-key", key],
                    cwd=repo, capture_output=True, text=True, timeout=60)
                if result.returncode:
                    # The generator emits fixed stage labels and an exit status.
                    detail = re.search(
                        r"Cannot generate the Cellular benchmark certificate files "
                        r"\([a-zA-Z ]+\): (?:OpenSSL exit [0-9]+|[a-zA-Z]+Error)", result.stderr)
                    if detail:
                        stage += f": {detail.group()}"
                    elif "The supplied issuer does not match the LANBENCH CA in the firmware" in result.stderr:
                        stage += ": issuer does not match the fixed LANBENCH CA"
                    raise RuntimeError("Certificate generation failed")
            stage = "assume the shared /oss AWS role"
            session = aws_session()
            if action == "peer-up":
                stage = "launch and verify EC2 peer"
                result = module.peer_up(session, pipeline, tls_directory=tls_directory, tsip=True) if tsip else (
                    module.peer_up(session, pipeline, tls_directory=tls_directory))
                stage = "publish EC2 address"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"host": result["address"], "port": result["result"]["port"]}),
                                encoding="utf-8")
            else:
                stage = "find and terminate EC2 peer"
                if not module.peer_down(session, pipeline)["done"]:
                    raise RuntimeError("EC2 peer cleanup did not complete")
    except Exception as error:
        raise RuntimeError(f"BG96 {action}: {stage}: {peer_error_detail(error)}") from None
