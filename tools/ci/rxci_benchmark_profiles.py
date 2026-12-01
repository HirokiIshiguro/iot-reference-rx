"""Build and measure the existing non-TLS-1.2 RX72N, BG96 and RX671 profiles."""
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


CERTIFICATE = "RX671_TSIP_LANBENCH_CLIENT_CERT_PEM"
WIFI = ("SAFFTI_001_WIFI_SSID", "SAFFTI_001_WIFI_PASSPHRASE")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def yaml_string(repo, name):
    """Read one quoted, top-level variable from the pinned benchmark definition."""
    text = (repo / ".gitlab-ci.yml").read_text(encoding="utf-8")
    matches = re.findall(rf'^  {re.escape(name)}: "([^"\r\n]+)"\s*$', text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"Pinned CI definition does not define exactly one {name}")
    return matches[0]


def invoke(repo, argv, *, env=None, log=None, timeout=1500, pass_fds=()):
    # Upstream tools write peer addresses, UART messages or command arguments.
    # Keep these files in the unexported job checkout.
    if log is None:
        subprocess.run(argv, cwd=repo, env=env, timeout=timeout, check=True, pass_fds=pass_fds)
        return
    with log.open("ab") as stream:
        try:
            result = subprocess.run(argv, cwd=repo, env=env, timeout=timeout,
                                    stdout=stream, stderr=subprocess.STDOUT, pass_fds=pass_fds)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{log.stem} timed out") from None
    if result.returncode:
        raise RuntimeError(f"{log.name.removesuffix('.log')} failed (exit {result.returncode})")


def build_firmware(repo, parent, firmware, entry, registry, peer):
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
            invoke(repo, ["pwsh", "-NoProfile", "-File", parent / "tools/build_rx_e2studio_project.ps1",
                          "-Executable", cli, "-Workspace", workspace, "-ProjectPath", repo,
                          "-OutputLog", repo / "e2studio_build.log", "-TimeoutSeconds", "1200",
                          "-ExpectedOutputs", mot], env=env, log=repo / "compile.log")
            env["MBEDTLS_BUILD_VARIANT"] = profile
            invoke(repo, ["pwsh", "-NoProfile", "-File", "tools/ci/write_benchmark_manifest.ps1",
                          "-ProjectRoot", repo, "-OutputPath", firmware / "upstream.json"],
                   env=env, log=repo / "manifest.log")
        elif project == 146:
            mot = repo / "HardwareDebug/ck_rx65n_v1_bg96.mot"
            if not peer:
                raise ValueError("Missing the pipeline's BG96 peer")
            env.update(RX65N_BG96_PEER_HOST=peer["host"], RX65N_BG96_PEER_PORT=str(peer["port"]))
            # PowerShell -File cannot pass a Boolean parameter as a native string.
            invoke(repo, ["pwsh", "-NoProfile", "-Command",
                          "& ./tools/ci/build_bg96_benchmark.ps1 -Executable $env:E2STUDIO_CLI "
                          "-Workspace $env:RXCI_BENCH_WORKSPACE -OutputLog ./e2studio_build.log "
                          "-ServerHost $env:RX65N_BG96_PEER_HOST -ServerPort $env:RX65N_BG96_PEER_PORT "
                          "-HardwareRequested $true"],
                   env={**env, "E2STUDIO_CLI": cli, "RXCI_BENCH_WORKSPACE": str(workspace)},
                   log=repo / "compile.log")
        else:
            software = project == 212
            if not all(os.environ.get(name) for name in WIFI):
                raise ValueError("RX671 speed build requires the /oss Wi-Fi variables")
            prefix = "RX671_SOFTWARE_BENCHMARK" if software else "RX671_BENCHMARK"
            for suffix, source in zip(("SSID", "PASSPHRASE"), WIFI, strict=True):
                env[f"{prefix}_WIFI_{suffix}"] = os.environ[source]
                env[f"RX671_EK_WIFI_{suffix}"] = os.environ[source]
            script = ("tools/build_rx671_software_benchmark.ps1" if software
                      else "tools/build_rx671_benchmark_profile.ps1")
            project_path = yaml_string(repo, "PROJECT_REL_PATH")
            mot = repo / project_path / "HardwareDebug" / (yaml_string(repo, "PROJECT_NAME") + ".mot")
            invoke(repo, ["pwsh", "-NoProfile", "-File", script, "-ProjectRoot", repo,
                          "-Profile", profile, "-E2Studio", cli, "-Workspace", workspace,
                          "-LanbenchHost", yaml_string(repo, prefix + "_HOST"),
                          "-LanbenchBytes", yaml_string(repo, prefix + "_BYTES"),
                          "-StartDelayMs", yaml_string(repo, prefix + "_START_DELAY_MS")],
                   env=env, log=repo / "compile.log")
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
        # encrypted-firmware mechanism even though the artifact has access:none.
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
    if project in (212, 221):
        prefix = "RX671_SOFTWARE_BENCHMARK" if project == 212 else "RX671_BENCHMARK"
        host = yaml_string(repo, prefix + "_HOST")
        for port in ((5001, 5443) if project == 212 else (5001,) if variant == "tcp" else (5443,)):
            try:
                with socket.create_connection((host, port), timeout=5):
                    pass
            except OSError:
                raise RuntimeError("LAN benchmark peer is unavailable") from None

    from install_normal_boot import check_bench_lease, check_ci_identity, check_devices

    board.lock()
    fd = board._lock.fileno()
    check_bench_lease(board.target, fd)
    check_ci_identity(board.target)
    check_devices(board.target)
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
            if not peer:
                raise ValueError("Missing the pipeline's BG96 peer")
            # Standalone lease validation defaults to FD 9. A child shell
            # duplicates the descriptor already held by this process.
            command = [*with_lease(fd), sys.executable, "tools/ci/monitor_bg96_probe.py", "--parent", parent,
                       "--benchmark-sha", entry["commit"], "--endpoint-label", "pipeline-peer",
                       "--server-host", peer["host"], "--server-port", str(peer["port"]), "--timeout", "900",
                       "--raw-log", repo / "bg96-uart.log", "--summary", logs / "summary.json",
                       "--junit", logs / "junit.xml"]
            invoke(repo, command, env=env, log=repo / "observe.log", timeout=960, pass_fds=(fd,))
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


def measure_rx671(repo, logs, board, project, variant, env, fd):
    uart = ["--port", board.uart, "--baud", str(board.baud)]
    options = []
    process_timeout = 450
    if project == 221:
        observe_seconds = int(yaml_string(repo, "RX671_BENCHMARK_TIMEOUT_SECONDS"))
        if observe_seconds <= 0:
            raise ValueError("RX671_BENCHMARK_TIMEOUT_SECONDS must be positive")
        options = ["--profile", variant, "--timeout", str(observe_seconds)]
        process_timeout = observe_seconds + 30  # Let the observer write its summary and exit.
        if variant != "tcp":
            invoke(repo, [sys.executable, "tools/provision.py", *uart, "--thing-name", "lanbenchd",
                          "--endpoint", "lanbenchd.local", "--cert", os.environ[CERTIFICATE],
                          "--cert-only", "--reset-cmd", board.reset_command(), "--no-reset", "--quiet"],
                   env=env, log=repo / "certificate.log", timeout=300, pass_fds=(fd,))
        reset = (["--reset-cmd", board.reset_command(), "--provision-if-prepare-fails"] if variant == "tcp" else [])
        invoke(repo, [sys.executable, "tools/provision_tsip_over_uart.py", "--target", "rx671",
                      "--root-ca", "lanbenchd", *uart, "--chunk-size", "128", "--timeout", "180",
                      *reset, "--reset-after"], env=env, log=repo / "provision.log", timeout=400, pass_fds=(fd,))
    script = ("tools/ci/rx671_software_lanbench_uart.py" if project == 212 else "tools/ci/rx671_lanbench_uart.py")
    invoke(repo, [sys.executable, script, *uart, *options, "--output-log", repo / "lanbench.log",
                  "--summary-json", logs / "summary.json", "--junit-output", logs / "junit.xml"],
           env=env, timeout=process_timeout, log=repo / "observe.log")


def peer_action(repo, action, path, pipeline):
    from rxci import aws_session

    module = load_script(repo / "tools/aws/bench_peer.py")
    # Reuse the parent's /oss role. The pinned peer library manages the
    # pipeline-tagged instance and applies its existing stale-instance policy.
    try:
        with ((repo / "peer.log").open("w", encoding="utf-8") as log,
              contextlib.redirect_stdout(log), contextlib.redirect_stderr(log)):
            session = aws_session()
            if action == "peer-up":
                result = module.peer_up(session, pipeline)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"host": result["address"], "port": result["result"]["port"]}),
                                encoding="utf-8")
            elif not module.peer_down(session, pipeline)["done"]:
                raise RuntimeError("EC2 peer cleanup did not complete")
    except Exception:
        raise RuntimeError(f"BG96 {action} failed using the shared /oss AWS role") from None
