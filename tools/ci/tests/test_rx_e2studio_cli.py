"""Exercise RX launcher orchestration without an IDE or firmware build."""
import os
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "tools/rx_e2studio_cli.ps1"
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PWSH = shutil.which("pwsh")


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(os.name == "nt" and PWSH and CSC.is_file(), "Windows PowerShell 7/C# fixture required")
class RxCliProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="rx-e2-cli-tests-")
        cls.directory = Path(cls.temporary.name)
        source = cls.directory / "launcher.cs"
        cls.executable = cls.directory / "e2studio-cli.exe"
        configuration = cls.directory / "configuration"
        bundle_directory = configuration / "org.eclipse.equinox.simpleconfigurator"
        bundle_directory.mkdir(parents=True)
        (configuration / "config.ini").write_text("osgi.configuration.cascaded=true\n", encoding="ascii")
        (bundle_directory / "bundles.info").write_text("# installed bundles\n", encoding="ascii")
        toolchain_directory = configuration / "com.renesas.cdt.core"
        toolchain_directory.mkdir()
        cls.toolchain_store = toolchain_directory / "toolchainStore.xml"
        cls.toolchain_store.write_text('<toolchain version="3.07.00"/>', encoding="ascii")
        (configuration / ".settings").mkdir()
        (configuration / ".settings" / "fixture.prefs").write_text("fixture=value", encoding="ascii")
        (configuration / ".settings" / "cache.tmp").touch()
        source.write_text(r'''
using System;
using System.IO;
using System.Threading;
using System.Diagnostics;
using System.Text;
public class Launcher {
    static void WriteBytes(Stream stream, Encoding encoding, string value) {
        byte[] bytes = encoding.GetBytes(value);
        stream.Write(bytes, 0, bytes.Length);
        stream.Flush();
    }
    public static int Main(string[] args) {
        if (args.Length == 1 && args[0] == "--fixture-child") {
            Thread.Sleep(30000);
            return 0;
        }
        if (args.Length == 1 && args[0] == "--fixture-middle") {
            var grandchild = Process.Start(new ProcessStartInfo(
                Process.GetCurrentProcess().MainModule.FileName, "--fixture-child") {
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = Environment.GetEnvironmentVariable("RXCLI_FIXTURE_MODE") == "orphan-stderr"
            });
            File.WriteAllText(Environment.GetEnvironmentVariable("RXCLI_FIXTURE_CHILD_PID"), grandchild.Id.ToString());
            return 0;
        }
        File.AppendAllText(Environment.GetEnvironmentVariable("RXCLI_FIXTURE_ARGUMENTS"),
            String.Join("|", args) + "\n");
        string config = args[Array.IndexOf(args, "-configuration") + 1];
        string ini = File.ReadAllText(Path.Combine(config, "config.ini")).TrimEnd();
        if (!ini.EndsWith("osgi.configuration.cascaded=false\neclipse.p2.data.area=@config.dir/../p2/") ||
            File.ReadAllText(Path.Combine(config, "org.eclipse.equinox.simpleconfigurator", "bundles.info")).Trim() != "# installed bundles") {
            return 91;
        }
        string mode = Environment.GetEnvironmentVariable("RXCLI_FIXTURE_MODE");
        string tools = Path.Combine(config, "com.renesas.cdt.core", "toolchainStore.xml");
        if (mode == "unregistered") {
            if (File.Exists(tools)) return 92;
        } else {
            if (File.ReadAllText(tools) != "<toolchain version=\"3.07.00\"/>") return 93;
            File.WriteAllText(tools, "updated by launcher");
        }
        if (File.ReadAllText(Path.Combine(config, ".settings", "fixture.prefs")) != "fixture=value" ||
            File.Exists(Path.Combine(config, ".settings", "cache.tmp"))) {
            return 94;
        }
        File.WriteAllText(Path.Combine(config, "startup.log"), "EQUINOX_LOG_SENTINEL");
        if (mode != "no-config-bom" && mode != "capture-overflow") Console.WriteLine("RAW_TOOL_OUTPUT_SENTINEL");
        Stream stdout = Console.OpenStandardOutput();
        Stream stderr = Console.OpenStandardError();
        var utf8 = new UTF8Encoding(false);
        if (mode == "mixed-encoding") {
            WriteBytes(stdout, utf8, "fixture.c(7): W0520513: UTF8 \u65E5\u672C\r\n");
            WriteBytes(stdout, Encoding.GetEncoding(932), "fixture.c(8): W0520198: CP932 \u65E5\u672C\r\n");
            WriteBytes(stderr, Encoding.GetEncoding(932), "fixture.c(9): E0520020: CP932 \u65E5\u672C\r\n");
        }
        if (mode == "upstream-replacement") WriteBytes(stdout, utf8, "fixture.c(4): W0520513: \uFFFD\r\n");
        if (mode == "code-only") Console.WriteLine("E0520020: SENSITIVE_SYNTHETIC_MARKER");
        if (mode == "undecodable") { stdout.WriteByte(0x81); stdout.Flush(); }
        if (mode == "capture-overflow") {
            byte[] block = new byte[1024 * 1024];
            for (int i = 0; i < block.Length; i++) block[i] = (byte)'x';
            // Put the limit inside a three-byte UTF-8 sequence, then keep
            // writing. The capture must still drain and reject success.
            for (int i = 0; i < 31; i++) stdout.Write(block, 0, block.Length);
            stdout.Write(block, 0, block.Length - 1);
            WriteBytes(stdout, utf8, "\u65E5\r\n");
            stdout.Write(block, 0, block.Length);
        }
        if (mode == "jvm-options") Console.WriteLine("JVM=" + Environment.GetEnvironmentVariable("JAVA_TOOL_OPTIONS"));
        if (mode == "make-error") Console.WriteLine("make: *** [makefile:42: src/fixture.obj] Error 1");
        if (mode == "clean-success") Console.WriteLine("make: *** No rule to make target 'clean'. Stop.");
        if (mode == "undefined-link") {
            Console.WriteLine("E0562310:Undefined external symbol \"_tls13_probe\" referenced in \"C:\\PRIVATE_PATH\\aws_iot_mqtt_smoke.obj\"");
            Console.WriteLine("** E0562310 (E) Undefined external symbol \"_other_probe\" referred to in \"./fixture.obj\" (1)");
        }
        if (mode == "sensitive") {
            Console.WriteLine("ccrx -define=SENSITIVE_SYNTHETIC_MARKER -include=E0520020");
            Console.WriteLine("C:/SENSITIVE_SYNTHETIC_MARKER/fixture.c(11): W0520513: SENSITIVE_SYNTHETIC_MARKER");
            Console.WriteLine("SENSITIVE_SYNTHETIC_MARKER.c(12): E0520020: private message");
            Console.WriteLine("make: *** [SENSITIVE_SYNTHETIC_MARKER.obj] Error 2");
        }
        int importFlag = Array.IndexOf(args, "-import");
        int buildFlag = Array.IndexOf(args, "-build");
        if (mode == "delay-child") {
            var child = Process.Start(new ProcessStartInfo(
                Process.GetCurrentProcess().MainModule.FileName, "--fixture-child") {
                UseShellExecute = false, CreateNoWindow = true
            });
            File.WriteAllText(Environment.GetEnvironmentVariable("RXCLI_FIXTURE_CHILD_PID"), child.Id.ToString());
        }
        if (mode == "orphan-pipe" || mode == "orphan-stderr") {
            var middle = Process.Start(new ProcessStartInfo(
                Process.GetCurrentProcess().MainModule.FileName, "--fixture-middle") {
                UseShellExecute = false, CreateNoWindow = true
            });
            if (!middle.WaitForExit(10000)) return 90;
            // Occupy half of the orphan tests' 12s shared budget so a new
            // full drain budget remains distinguishable under host load.
            Thread.Sleep(6000);
            File.WriteAllText(Environment.GetEnvironmentVariable("RXCLI_FIXTURE_EXIT_MARKER"), "0");
            return 0;
        }
        if (mode == "delay" || mode == "delay-child") Thread.Sleep(2000);
        if (mode == "reject" && importFlag >= 0) {
            Console.WriteLine("Project: file:/fixture can't be found");
            return 0;
        }
        if (mode == "warning") {
            Console.WriteLine("Warning: NLS unused message: failedReadDuringWrite in: org.eclipse.core.internal.filesystem.messages");
            Console.WriteLine("fixture.c(1): W0520198: fixture warning");
            Console.WriteLine("M0520001: fixture information");
        }
        if (mode == "build-error" && buildFlag >= 0) return 23;
        if (mode == "no-memory") {
            Console.WriteLine("# There is insufficient memory for the Java Runtime Environment to continue.");
            Console.WriteLine("# Native memory allocation (mmap) failed to map 1937768448 bytes. Error detail: G1 virtual space");
            return 1;
        }
        if (mode.StartsWith("typed-")) Console.WriteLine("fixture.c(1): " + mode.Substring(6) + ": fixture diagnostic");
        if (mode == "source-drift") File.WriteAllText(Path.Combine(args[importFlag+1], ".cproject"), "UNEXPECTED_PROFILE");
        if (mode == "project-drift") File.AppendAllText(Path.Combine(args[importFlag+1], ".project"), "\n");
        if (mode == "scfg-drift") File.WriteAllText(Path.Combine(args[importFlag+1], "fixture.scfg"), "UNEXPECTED_SC_CONFIG");
        if (mode == "generated-header-drift") File.WriteAllText(Path.Combine(args[importFlag+1], "smc_gen", "r_config", "r_bsp_config.h"), "UNEXPECTED_HEADER");
        if (mode == "rcpc-named-header-drift") File.WriteAllText(Path.Combine(args[importFlag+1], "src", "profile.rcpc.h"), "UNEXPECTED_HEADER");
        if (mode == "new-source") File.WriteAllText(Path.Combine(args[importFlag+1], "src", "new-generated.c"), "UNEXPECTED_SOURCE");
        if (mode == "deleted-source") File.Delete(Path.Combine(args[importFlag+1], "src", "fixture.c"));
        if (mode.StartsWith("rcpc-")) {
            for (int i = 0; i < args.Length - 1; i++) {
                if (args[i] != "-import") continue;
                string project = args[i + 1];
                string rcpc = Path.Combine(project, Path.GetFileName(project) + ".rcpc");
                if (mode == "rcpc-modified") File.WriteAllText(rcpc, "REGENERATED_RCPC");
                if (mode == "rcpc-deleted") File.Delete(rcpc);
                if (mode == "rcpc-added") File.WriteAllText(Path.Combine(project, "src", "new-generated.rcpc"), "REGENERATED_RCPC");
            }
        }
        string outputs = Environment.GetEnvironmentVariable("RXCLI_FIXTURE_OUTPUTS");
        if (!String.IsNullOrEmpty(outputs) && mode != "missing-output" && mode != "make-error") {
            foreach (string output in outputs.Split('|')) {
                Directory.CreateDirectory(Path.GetDirectoryName(output));
                File.WriteAllText(output, mode == "empty-output" ? "" : "FRESH_OUTPUT");
                if (mode == "stale-output") File.SetLastWriteTimeUtc(output, DateTime.UtcNow.AddDays(-1));
            }
        }
        if ((mode == "no-config" || mode == "no-config-bom") && buildFlag >= 0) {
            File.WriteAllText(Path.Combine(args[importFlag + 1], ".cproject"), "AFTER_HEADLESS");
            File.WriteAllText(Path.Combine(args[importFlag + 1], Path.GetFileName(args[importFlag + 1]) + ".rcpc"), "AFTER_HEADLESS_RCPC");
            string workspace = args[Array.IndexOf(args, "-data") + 1];
            Directory.CreateDirectory(Path.Combine(workspace, ".metadata"));
            File.WriteAllText(Path.Combine(workspace, ".metadata", ".log"), "WORKSPACE_DIAGNOSTIC");
            if (mode == "no-config-bom") WriteBytes(stdout, utf8, "\uFEFF");
            WriteBytes(stdout, utf8, "No Config matched " + args[buildFlag + 1] + ". Skipping...\r\n");
            Console.WriteLine("Build completed successfully");
            return 0;
        }
        return 0;
    }
}
''', encoding="utf-8")
        subprocess.run([str(CSC), "/nologo", "/target:exe", "/out:" + str(cls.executable), str(source)],
                       check=True, capture_output=True, timeout=30)
        cls.projects = []
        for name in ("a.project", "b.project"):
            project = cls.directory / name
            project.mkdir()
            (project / ".project").write_text(
                "<projectDescription><name>" + name + "</name></projectDescription>", encoding="utf-8")
            (project / ".cproject").write_text("EFFECTIVE_" + name, encoding="utf-8")
            (project / (name + ".rcpc")).write_text("GENERATED_INPUT", encoding="utf-8")
            cls.projects.append(project)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        for project in self.projects:
            (project / ".project").write_text(
                "<projectDescription><name>" + project.name + "</name></projectDescription>", encoding="utf-8")
            (project / ".cproject").write_text("EFFECTIVE_" + project.name, encoding="utf-8")
            (project / (project.name + ".rcpc")).write_text("GENERATED_INPUT", encoding="utf-8")
            (project / "fixture.scfg").write_text("EXPECTED_SC_CONFIG", encoding="utf-8")
            source = project / "src"
            source.mkdir(exist_ok=True)
            (source / "fixture.c").write_text("EXPECTED_SOURCE", encoding="utf-8")
            (source / "profile.rcpc.h").write_text("EXPECTED_HEADER", encoding="utf-8")
            (source / "new-generated.c").unlink(missing_ok=True)
            (source / "new-generated.rcpc").unlink(missing_ok=True)
            generated = project / "smc_gen" / "r_config"
            generated.mkdir(parents=True, exist_ok=True)
            (generated / "r_bsp_config.h").write_text("EXPECTED_HEADER", encoding="utf-8")

    def invoke(self, mode="success", timeout=5, allow_timeout=False, targets=None, expected_outputs=None,
               preserve_calls=False, summary=False, fallback_code_page=None, public_names=None, strict_mode=False,
               include_link_symbols=False, prelude="", parameters="", ci=False):
        calls = self.directory / (self._testMethodName + ".arguments")
        log = self.directory / (self._testMethodName + ".log")
        self.summary_path = self.directory / (self._testMethodName + ".summary.json")
        self.summary_path.unlink(missing_ok=True)
        targets = targets or ["a.project/HardwareDebug", "b.project/HardwareDebug"]
        code = (
            "$ErrorActionPreference='Stop'; . " + literal(HELPER) + "; " + prelude
            + ("Set-StrictMode -Version Latest; " if strict_mode else "")
            + "$result=Invoke-RxE2StudioBuild -Executable " + literal(self.executable)
            + " -WorkspacePath " + literal(self.directory / "workspace")
            + " -ProjectPaths @(" + ",".join(map(literal, self.projects)) + ")"
            + " -BuildTargets @(" + ",".join(map(literal, targets)) + ")"
            + " -OutputLog " + literal(log) + " -TimeoutSeconds " + str(timeout)
            + (" -AllowTimeoutExitCode" if allow_timeout else "")
            + (" -ExpectedOutputs @(" + ",".join(map(literal, expected_outputs)) + ")" if expected_outputs else "")
            + (" -DiagnosticSummaryPath " + literal(self.summary_path) if summary else "")
            + (" -IncludeUndefinedLinkSymbols" if include_link_symbols else "")
            + (" -DiagnosticFallbackCodePage " + str(fallback_code_page) if fallback_code_page is not None else "")
            + (" -PublicDiagnosticFileNames @(" + ",".join(map(literal, public_names)) + ")" if public_names else "")
            + parameters + "; Write-Output ('RESULT=' + $result)"
        )
        if not preserve_calls:
            calls.unlink(missing_ok=True)
        environment = dict(os.environ, RXCLI_FIXTURE_OUTPUTS="|".join(map(str, expected_outputs or [])), RXCLI_FIXTURE_MODE=mode, RXCLI_FIXTURE_ARGUMENTS=str(calls),
                           RXCLI_FIXTURE_CHILD_PID=str(self.directory / (self._testMethodName + ".child-pid")),
                           RXCLI_FIXTURE_EXIT_MARKER=str(self.directory / (self._testMethodName + ".exit-marker")))
        environment.pop("GITLAB_CI", None)
        if ci:
            environment["GITLAB_CI"] = "true"
        # File capture lets the harness wait for pwsh itself. The orphan fixture
        # can also inherit outer standard handles, which must not make Python's
        # own communicate() wait for the fixture grandchild to close a pipe.
        stdout_path = self.directory / (self._testMethodName + ".stdout")
        stderr_path = self.directory / (self._testMethodName + ".stderr")
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", code],
                                    stdout=stdout, stderr=stderr, env=environment, timeout=120)
        result.stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
        result.stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
        return result, calls, log

    def test_imports_precede_exact_configuration_builds(self):
        result, calls, log = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT=0", result.stdout)
        rows = [line.split("|") for line in calls.read_text().splitlines()]
        self.assertEqual(1, len(rows))
        self.assertEqual(rows[0][:2], ["-nosplash", "-configuration"])
        configuration = Path(rows[0][2])
        self.assertTrue(configuration.is_absolute())
        self.assertEqual(configuration.name, "cfg")
        self.assertFalse(configuration.parent.exists(), "temporary Eclipse data must be removed")
        self.assertEqual(self.toolchain_store.read_text(encoding="ascii"), '<toolchain version="3.07.00"/>')
        self.assertIn("EQUINOX_LOG_SENTINEL", log.read_text(encoding="utf-8"))
        self.assertEqual(rows[0][3:], [
            "-data", str(self.directory / "workspace"), "-application",
            "org.eclipse.cdt.managedbuilder.core.headlessbuild",
            "-import", str(self.projects[0]), "-import", str(self.projects[1]),
            "-build", r"^a\.project/HardwareDebug$", "-build", r"^b\.project/HardwareDebug$",
        ])

    def test_jvm_gets_a_heap_limit_and_keeps_the_options_of_the_caller(self):
        for prelude, options in (("Remove-Item Env:JAVA_TOOL_OPTIONS -ErrorAction Ignore; ", "-Xmx2g"),
                                 ("$env:JAVA_TOOL_OPTIONS='-Xmx3g'; ", "-Xmx2g -Xmx3g")):
            with self.subTest(options=options):
                result, _, log = self.invoke("jvm-options", prelude=prelude)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"JVM={options}\n", log.read_text(encoding="utf-8").replace("\r", ""))

    def start_prelude(self, *free_gigabytes):
        """A mutex of this test alone, and what Windows can still commit: one value for each look, the last one for all later ones."""
        return ("$RxE2StudioStartMutex='Local\\rx-test-" + str(os.getpid()) + self._testMethodName + "'; "
                "$looks=[Collections.Generic.Queue[long]]::new([long[]]@(" + ",".join(f"{value}GB" for value in free_gigabytes) + ")); "
                "function Get-RxFreeCommitBytes { if ($looks.Count -gt 1) { $looks.Dequeue() } else { $looks.Peek() } }; "
                "function Start-Sleep { param($Seconds) [Threading.Thread]::Sleep(10) }; ")

    def test_ci_build_starts_at_once_when_the_memory_is_there(self):
        result, calls, _ = self.invoke(ci=True, prelude=self.start_prelude(20))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT=0", result.stdout)
        self.assertNotIn("waits", result.stdout)
        self.assertEqual(1, len(calls.read_text().splitlines()))

    def test_ci_build_waits_for_the_memory_and_then_starts(self):
        result, calls, _ = self.invoke(ci=True, prelude=self.start_prelude(3, 5.9, 6))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT=0", result.stdout)
        self.assertEqual(result.stdout.count("e2studio-cli waits: 3.0 GB of memory can still be committed, "
                                             "and the start needs 6.0 GB."), 1)
        self.assertEqual(1, len(calls.read_text().splitlines()))

    def test_ci_build_that_waited_too_long_is_not_started(self):
        result, calls, _ = self.invoke(ci=True, prelude=self.start_prelude(3), parameters=" -StartWaitSeconds 1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("e2studio-cli was not started: 3.0 GB of memory can still be committed", result.stderr)
        self.assertFalse(calls.exists())

    def test_build_outside_the_ci_does_not_wait(self):
        result, calls, _ = self.invoke(prelude=self.start_prelude(3))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("waits", result.stdout)
        self.assertEqual(1, len(calls.read_text().splitlines()))

    def start_in_background(self, name, body):
        code = "$ErrorActionPreference='Stop'; . " + literal(HELPER) + "; " + self.start_prelude(20) + body
        return subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-Command", code], encoding="utf-8", errors="replace",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def test_starts_take_turns_and_a_killed_build_does_not_block_the_next(self):
        enter = "$m=Enter-RxE2StudioStart -NeedBytes 10GB -WaitSeconds 60; [Console]::WriteLine('OWNS'); "
        for end, left_behind in (("[Threading.Thread]::Sleep(3000); Exit-RxE2StudioStart -Mutex $m", False),
                                 ("[Threading.Thread]::Sleep(3000); [Diagnostics.Process]::GetCurrentProcess().Kill()", True)):
            with self.subTest(left_behind=left_behind):
                first = self.start_in_background("first", enter + end)
                try:
                    self.assertEqual(first.stdout.readline().strip(), "OWNS")
                    second = self.start_in_background("second", enter + "Exit-RxE2StudioStart -Mutex $m")
                    output, _ = second.communicate(timeout=60)
                finally:
                    first.communicate(timeout=60)
                self.assertEqual(second.returncode, 0, output)
                self.assertIn("OWNS", output)
                self.assertIn("e2studio-cli waits: another build is starting e2 studio.", output)

    def test_out_of_memory_is_named_with_its_exit_code(self):
        result, _, _ = self.invoke("no-memory", prelude=self.start_prelude(3))
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"e2studio-cli ran out of memory \(exit code 1\)\. It did not get 1\.8 GB\.\s+3\.0 GB can be")

    def test_wait_limit_is_the_same_in_every_script(self):
        import re
        limits = {name: int(re.search(pattern, (ROOT / name).read_text(encoding="utf-8"))[1]) for name, pattern in (
            ("tools/rx_e2studio_cli.ps1", r"\$StartWaitSeconds = (\d+)"),
            ("tools/ci/rxci_runner.py", r"(?m)^START_WAIT_SECONDS = (\d+)$"))}
        self.assertEqual(len(set(limits.values())), 1, limits)

    def test_installation_without_toolchain_store(self):
        original = self.toolchain_store.read_bytes()
        self.toolchain_store.unlink()
        try:
            result, _, _ = self.invoke("unregistered")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("RESULT=0", result.stdout)
        finally:
            self.toolchain_store.write_bytes(original)

    def test_raw_tool_output_stays_in_log(self):
        result, _, log = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("RAW_TOOL_OUTPUT_SENTINEL", result.stdout + result.stderr)
        self.assertIn("RAW_TOOL_OUTPUT_SENTINEL", log.read_text(encoding="utf-8"))
        self.assertFalse(self.summary_path.exists(), "public projection is opt-in")

    def read_summary(self):
        summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
        self.assertEqual(set(summary), {"schema_version", "classification", "streams", "diagnostics"})
        self.assertEqual(summary["schema_version"], 1)
        stream_fields = {"stream", "byte_count", "capture_limit_exceeded", "fallback_code_page", "fallback_source",
                         "utf8_line_count", "fallback_line_count", "undecodable_line_count",
                         "upstream_replacement_line_count", "encoding_status"}
        for stream in summary["streams"]:
            self.assertEqual(set(stream), stream_fields)
            self.assertIn(stream["stream"], ("stdout", "stderr"))
        for diagnostic in summary["diagnostics"]:
            self.assertLessEqual(set(diagnostic), {"stream", "code", "category", "file", "line", "error_number", "symbol", "referencing_object"})
        return summary

    def test_mixed_utf8_cp932_streams_preserve_private_text_and_safe_codes(self):
        result, calls, log = self.invoke("mixed-encoding", summary=True, fallback_code_page=932,
                                         public_names=["fixture.c"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reported a compiler", result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        detail = log.read_text(encoding="utf-8")
        self.assertIn("UTF8 \u65E5\u672C", detail)
        self.assertEqual(detail.count("CP932 \u65E5\u672C"), 2)
        self.assertNotIn("\ufffd", detail)
        summary = self.read_summary()
        self.assertEqual(summary["classification"], "failed")
        streams = {stream["stream"]: stream for stream in summary["streams"]}
        self.assertEqual(streams["stdout"]["utf8_line_count"], 2)
        self.assertEqual(streams["stdout"]["fallback_line_count"], 1)
        self.assertEqual(streams["stderr"]["fallback_line_count"], 1)
        self.assertEqual(streams["stderr"]["fallback_source"], "explicit")
        self.assertEqual(summary["diagnostics"], [
            {"stream": "stdout", "code": "W0520513", "category": "ccrx_warning", "file": "fixture.c", "line": 7},
            {"stream": "stdout", "code": "W0520198", "category": "ccrx_warning", "file": "fixture.c", "line": 8},
            {"stream": "stderr", "code": "E0520020", "category": "ccrx_error", "file": "fixture.c", "line": 9},
        ])

    def test_valid_utf8_replacement_is_unrecoverable_upstream_loss(self):
        result, _, log = self.invoke("upstream-replacement", summary=True, fallback_code_page=932)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\ufffd", log.read_text(encoding="utf-8"))
        stream = self.read_summary()["streams"][0]
        self.assertEqual(stream["encoding_status"], "upstream_replacement_present")
        self.assertEqual(stream["upstream_replacement_line_count"], 1)
        self.assertEqual(stream["fallback_line_count"], 0)

    def test_undecodable_bytes_are_counted_without_raw_content(self):
        result, _, _ = self.invoke("undecodable", summary=True, fallback_code_page=932)
        self.assertEqual(result.returncode, 0, result.stderr)
        stream = self.read_summary()["streams"][0]
        self.assertEqual(stream["encoding_status"], "undecodable_bytes")
        self.assertEqual(stream["undecodable_line_count"], 1)
        self.assertEqual(stream["fallback_line_count"], 0)

    def test_zero_exit_make_failure_summary_does_not_bypass_missing_outputs(self):
        output = self.projects[0] / "HardwareDebug" / "make-failure.mot"
        output.unlink(missing_ok=True)
        result, calls, _ = self.invoke("make-error", expected_outputs=[output], summary=True,
                                        public_names=["fixture.obj"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected RX build output is missing", result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        summary = self.read_summary()
        self.assertEqual(summary["classification"], "failed")
        self.assertEqual(summary["diagnostics"], [
            {"stream": "stdout", "category": "make_error", "error_number": 1, "file": "fixture.obj"},
        ])

    def test_initial_clean_missing_rule_with_all_fresh_outputs_still_succeeds(self):
        outputs = [self.projects[0] / "HardwareDebug" / ("clean-success." + ext) for ext in ("mot", "abs", "map")]
        result, calls, _ = self.invoke("clean-success", expected_outputs=outputs, summary=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        summary = self.read_summary()
        self.assertEqual(summary["classification"], "no_failure_diagnostic")
        self.assertEqual(summary["diagnostics"], [{"stream": "stdout", "category": "make_clean_missing_rule"}])

    def test_summary_drops_unknown_text_paths_and_unapproved_filenames(self):
        result, _, log = self.invoke("sensitive", summary=True, public_names=["fixture.c"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SENSITIVE_SYNTHETIC_MARKER", log.read_text(encoding="utf-8"))
        public_text = self.summary_path.read_text(encoding="utf-8")
        self.assertNotIn("SENSITIVE_SYNTHETIC_MARKER", public_text)
        self.assertNotIn("RAW_TOOL_OUTPUT_SENTINEL", public_text)
        self.assertNotIn("ccrx -define", public_text)
        summary = self.read_summary()
        self.assertEqual(len(summary["diagnostics"]), 3)
        self.assertEqual(summary["diagnostics"][0]["file"], "fixture.c")
        self.assertNotIn("file", summary["diagnostics"][1])
        self.assertNotIn("file", summary["diagnostics"][2])

    def test_undefined_external_symbol_and_object_basename_are_opt_in(self):
        result, _, _ = self.invoke("undefined-link", summary=True, include_link_symbols=True, strict_mode=True)
        self.assertNotEqual(result.returncode, 0)
        summary = self.read_summary()
        self.assertEqual("failed", summary["classification"])
        self.assertEqual([
            ("_tls13_probe", "aws_iot_mqtt_smoke.obj"), ("_other_probe", "fixture.obj"),
        ], [(row["symbol"], row["referencing_object"]) for row in summary["diagnostics"]])
        self.assertNotIn("PRIVATE_PATH", self.summary_path.read_text(encoding="utf-8"))

        self.invoke("undefined-link", summary=True)
        self.assertTrue(all("symbol" not in row and "referencing_object" not in row
                            for row in self.read_summary()["diagnostics"]))

    def test_capture_overflow_drains_but_cannot_pass_with_fresh_outputs(self):
        output = self.projects[0] / "HardwareDebug" / "overflow.mot"
        result, calls, _ = self.invoke("capture-overflow", summary=True, expected_outputs=[output], timeout=10,
                                        fallback_code_page=932)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private capture limit", result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        stream = self.read_summary()["streams"][0]
        self.assertTrue(stream["capture_limit_exceeded"])
        self.assertGreater(stream["byte_count"], 32 * 1024 * 1024)
        self.assertEqual(stream["undecodable_line_count"], 1)

    def test_default_fallback_uses_verified_windows_acp(self):
        import ctypes
        result, _, _ = self.invoke(summary=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stream = self.read_summary()["streams"][0]
        self.assertEqual(stream["fallback_code_page"], ctypes.WinDLL("kernel32").GetACP())
        self.assertEqual(stream["fallback_source"], "windows_acp")

    def test_unsafe_public_filename_is_rejected_before_launcher(self):
        result, calls, _ = self.invoke(summary=True, public_names=["../fixture.c"])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls.exists())

    def test_code_only_diagnostic_works_with_caller_strict_mode(self):
        result, _, _ = self.invoke("code-only", summary=True, strict_mode=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reported a compiler", result.stderr)
        self.assertEqual(self.read_summary()["diagnostics"], [
            {"stream": "stdout", "category": "ccrx_error", "code": "E0520020"},
        ])

    def test_zero_exit_import_rejection_is_rejected(self):
        result, calls, _ = self.invoke("reject")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("was rejected", result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_build_exit_code_is_terminal(self):
        result, calls, _ = self.invoke("build-error")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed with exit code 23", result.stderr)
        self.assertNotIn("RESULT=", result.stdout)
        self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_zero_exit_typed_internal_error_error_and_fatal_are_terminal(self):
        for diagnostic in ("C0520000", "E0520020", "F0520035"):
            with self.subTest(diagnostic=diagnostic):
                result, calls, log = self.invoke("typed-" + diagnostic)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("reported a compiler, assembler or linker error", result.stderr)
                self.assertIn(diagnostic, log.read_text(encoding="utf-8"))
                self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_source_copy_profile_changes_new_and_deleted_sources_are_terminal(self):
        for mode in ("source-drift", "project-drift", "scfg-drift", "generated-header-drift",
                     "rcpc-named-header-drift", "new-source", "deleted-source"):
            with self.subTest(mode=mode):
                self.setUp()
                result, calls, log = self.invoke(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("changed project inputs unexpectedly", result.stderr)
                detail = log.read_text(encoding="utf-8")
                self.assertIn("Unexpected RX project input changes:", detail)
                self.assertIn('"before_sha256":', detail)
                self.assertIn('"after_sha256":', detail)
                self.assertNotIn("UNEXPECTED_PROFILE", detail)
                self.assertNotIn("UNEXPECTED_SOURCE", detail)
                self.assertEqual(len(calls.read_text().splitlines()), 1)

    @contextmanager
    def git_project(self, *, track_rcpc):
        project = self.projects[0]
        subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)
        try:
            (project / ".gitignore").write_text("HardwareDebug/\n*.rcpc\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", ".project", ".cproject", "src", "smc_gen",
                            "fixture.scfg", ".gitignore"], check=True, capture_output=True)
            if track_rcpc:
                subprocess.run(["git", "-C", str(project), "add", "-f", project.name + ".rcpc"],
                               check=True, capture_output=True)
            yield project
        finally:
            # Git objects are readonly on Windows. Only this owned temporary
            # fixture's .git is removed; no source repository is affected.
            git_dir = project / ".git"
            self.assertTrue(git_dir.resolve().is_relative_to(self.directory.resolve()))
            for entry in git_dir.rglob("*"):
                if entry.is_file():
                    entry.chmod(0o666)
            shutil.rmtree(git_dir)
            (project / ".gitignore").unlink(missing_ok=True)

    def test_source_copy_generated_rcpc_changes_are_not_source_drift(self):
        for mode in ("rcpc-modified", "rcpc-added", "rcpc-deleted"):
            with self.subTest(mode=mode):
                self.setUp()
                result, calls, log = self.invoke(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("RESULT=0", result.stdout)
                self.assertNotIn("Unexpected RX project input changes:", log.read_text(encoding="utf-8"))
                self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_git_ignored_rcpc_and_source_copy_have_same_drift_policy(self):
        for mode in ("rcpc-modified", "rcpc-added", "rcpc-deleted"):
            with self.subTest(mode=mode):
                self.setUp()
                with self.git_project(track_rcpc=False):
                    result, calls, log = self.invoke(mode)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn("Unexpected RX project input changes:", log.read_text(encoding="utf-8"))
                    self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_git_tracked_rcpc_remains_protected_even_when_ignored(self):
        for mode in ("rcpc-modified", "rcpc-deleted"):
            with self.subTest(mode=mode):
                self.setUp()
                with self.git_project(track_rcpc=True) as project:
                    result, calls, log = self.invoke(mode)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("changed project inputs unexpectedly", result.stderr)
                    self.assertIn(project.name + ".rcpc", log.read_text(encoding="utf-8"))
                    self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_git_project_generated_source_cannot_become_next_run_baseline(self):
        with self.git_project(track_rcpc=True) as project:
            result, calls, log = self.invoke("new-source")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("changed project inputs unexpectedly", result.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), 1)
            self.assertTrue((project / "src/new-generated.c").is_file())
            first_log = log.read_bytes()
            second, second_calls, _ = self.invoke(preserve_calls=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("unregistered source inputs", second.stderr)
            self.assertEqual(second_calls, calls)
            self.assertEqual(log.read_bytes(), first_log, "preflight rejection must preserve the first drift evidence")
            self.assertEqual(len(calls.read_text().splitlines()), 1, "second run must stop before the launcher")

    def test_declared_outputs_must_be_nonempty_and_fresh(self):
        for mode in ("success", "missing-output", "empty-output", "stale-output"):
            with self.subTest(mode=mode):
                output = self.projects[0] / "HardwareDebug" / (mode + ".mot")
                output.unlink(missing_ok=True)
                result, calls, _ = self.invoke(mode, expected_outputs=[output])
                self.assertEqual(result.returncode == 0, mode == "success", result.stderr)
                if mode != "success":
                    self.assertIn("Expected RX build output is", result.stderr)
                self.assertEqual(len(calls.read_text().splitlines()), 1)

    def test_zero_exit_with_no_configuration_preserves_private_snapshots(self):
        result, calls, log = self.invoke("no-config")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("build was rejected", result.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        self.assertIn("No Config matched", log.read_text(encoding="utf-8"))
        lines = log.read_text(encoding="utf-8").splitlines()
        diagnostic = Path(next(line.split(": ",1)[1] for line in lines if line.startswith("Private import metadata diagnostics: ")))
        try:
            snapshots = json.loads((diagnostic/"index.json").read_text(encoding="utf-8"))
            self.assertEqual(["before-imports", "after-headless-run"], [item["phase"] for item in snapshots])
            source = str(self.projects[0]/".cproject")
            self.assertEqual("EFFECTIVE_a.project",(diagnostic/snapshots[0]["files"][source]).read_text())
            self.assertEqual("AFTER_HEADLESS",(diagnostic/snapshots[1]["files"][source]).read_text())
            rcpc = str(self.projects[0] / (self.projects[0].name + ".rcpc"))
            self.assertEqual("GENERATED_INPUT", (diagnostic/snapshots[0]["files"][rcpc]).read_text())
            self.assertEqual("AFTER_HEADLESS_RCPC", (diagnostic/snapshots[1]["files"][rcpc]).read_text())
            self.assertEqual("WORKSPACE_DIAGNOSTIC", (diagnostic / "workspace.log").read_text())
        finally:
            self.assertEqual(diagnostic.parent,Path(tempfile.gettempdir()))
            self.assertTrue(diagnostic.name.startswith("rx-e2-import-"))
            shutil.rmtree(diagnostic)

    def test_initial_utf8_bom_and_crlf_preserve_no_configuration_rejection(self):
        result, _, log = self.invoke("no-config-bom", summary=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("build was rejected", result.stderr)
        detail = log.read_text(encoding="utf-8")
        self.assertIn("No Config matched", detail)
        self.assertNotIn("\ufeff", detail)
        diagnostic = Path(next(line.split(": ", 1)[1] for line in detail.splitlines()
                               if line.startswith("Private import metadata diagnostics: ")))
        self.assertEqual(diagnostic.parent, Path(tempfile.gettempdir()))
        self.assertTrue(diagnostic.name.startswith("rx-e2-import-"))
        shutil.rmtree(diagnostic)

    def test_nonfatal_plugin_warning_is_not_import_failure(self):
        result, _, _ = self.invoke("warning")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT=0", result.stdout)

    def test_timeout_is_terminal_even_with_compatibility_switch(self):
        result, calls, log = self.invoke("delay", timeout=1, allow_timeout=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("import/build timed out", result.stderr)
        self.assertNotIn("RESULT=124", result.stdout)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        self.assertIn("RAW_TOOL_OUTPUT_SENTINEL", log.read_text(encoding="utf-8"))
        self.assertNotIn("RAW_TOOL_OUTPUT_SENTINEL", result.stdout + result.stderr)

    def test_the_ci_has_no_time_limit(self):
        # tools/ci/rxci_process.py stops a build that stands still. The fixture takes longer than this limit.
        result, _, _ = self.invoke("delay", timeout=1, ci=True, prelude=self.start_prelude(20))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT=0", result.stdout)

    @contextmanager
    def fixture_child(self):
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.TerminateProcess.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]

        def running(pid):
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                    raise ctypes.WinError(ctypes.get_last_error())
                return code.value == 259
            finally:
                kernel.CloseHandle(handle)

        child_file = self.directory / (self._testMethodName + ".child-pid")
        try:
            yield child_file, running
        finally:
            if child_file.is_file():
                pid = int(child_file.read_text())
                # Keep one handle for identity verification and termination so
                # PID reuse cannot redirect cleanup to an unrelated process.
                handle = kernel.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, pid)
                if handle:
                    try:
                        image = ctypes.create_unicode_buffer(32768)
                        length = wintypes.DWORD(len(image))
                        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
                            raise ctypes.WinError(ctypes.get_last_error())
                        self.assertEqual(Path(image.value).resolve(), self.executable.resolve())
                        code = wintypes.DWORD()
                        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                            raise ctypes.WinError(ctypes.get_last_error())
                        if code.value == 259:
                            if not kernel.TerminateProcess(handle, 1):
                                raise ctypes.WinError(ctypes.get_last_error())
                            self.assertEqual(0, kernel.WaitForSingleObject(handle, 10000))
                    finally:
                        kernel.CloseHandle(handle)

    def test_timeout_terminates_the_owned_launcher_child(self):
        with self.fixture_child() as (child_file, running):
            result, calls, log = self.invoke("delay-child", timeout=1, allow_timeout=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("RESULT=124", result.stdout)
            self.assertIn("import/build timed out", result.stderr)
            self.assertIn("RAW_TOOL_OUTPUT_SENTINEL", log.read_text(encoding="utf-8"))
            self.assertNotIn("RAW_TOOL_OUTPUT_SENTINEL", result.stdout + result.stderr)
            self.assertEqual(1, len(calls.read_text().splitlines()))
            self.assertTrue(child_file.is_file(), "fixture must spawn its owned child before timeout")
            pid = int(child_file.read_text())
            deadline = time.monotonic() + 3
            while running(pid) and time.monotonic() < deadline:
                time.sleep(0.03)
            self.assertFalse(running(pid), "owned child survived the timed-out launcher")

    def test_orphan_pipe_after_zero_exit_fails_within_global_budget(self):
        with self.fixture_child() as (child_file, running):
            result, calls, log = self.invoke("orphan-pipe", timeout=12, allow_timeout=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("output drain timed out", result.stderr)
            self.assertNotIn("RESULT=124", result.stdout)
            self.assertEqual(1, len(calls.read_text().splitlines()))
            marker = self.directory / (self._testMethodName + ".exit-marker")
            self.assertEqual("0", marker.read_text(encoding="utf-8"))
            # The helper records drain failure after at most the remaining 6s.
            # Allow 3s of scheduling margin; a new full 12s drain budget fails.
            # Measure that record, excluding PowerShell/Python return overhead.
            self.assertLess(log.stat().st_mtime - marker.stat().st_mtime, 9.0)
            self.assertTrue(running(int(child_file.read_text())), "fixture orphan must still hold the pipe")
            self.assertIn("Output drain timed out", log.read_text(encoding="utf-8"))

    def test_stderr_only_orphan_pipe_cannot_pass(self):
        with self.fixture_child() as (child_file, running):
            result, calls, log = self.invoke("orphan-stderr", timeout=12, summary=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("output drain timed out", result.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), 1)
            self.assertTrue(running(int(child_file.read_text())))
            self.assertIn("Output drain timed out", log.read_text(encoding="utf-8"))
            self.assertFalse(self.summary_path.exists(), "incomplete streams must not produce a completed projection")

    def test_strict_timeout_throws(self):
        result, _, log = self.invoke("delay", timeout=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("import/build timed out", result.stderr)
        self.assertIn("RAW_TOOL_OUTPUT_SENTINEL", log.read_text(encoding="utf-8"))
        self.assertNotIn("RAW_TOOL_OUTPUT_SENTINEL", result.stdout + result.stderr)

    def test_unimported_build_target_is_rejected_before_process(self):
        result, calls, _ = self.invoke(targets=["other/HardwareDebug"])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls.exists())


if __name__ == "__main__":
    unittest.main()
