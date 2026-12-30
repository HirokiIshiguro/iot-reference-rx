# Shared RX project import/build adapter for the Renesas command-line launcher.
# Import every project, then build exact configurations in one standard CDT JVM.

function Remove-RxE2Workspace {
    param([Parameter(Mandatory = $true)][string]$Path)
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $roots = @('C:\b\ws', 'C:\ai\codex\ws', 'C:\Temp', [IO.Path]::GetTempPath())
    $allowed = @($roots | Where-Object {
        $prefix = [IO.Path]::GetFullPath($_).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
        $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
    })
    if ($allowed.Count -eq 0) { throw "RX build workspace is outside the dedicated workspace roots: $full" }
    if (Test-Path -LiteralPath $full) {
        if ((Get-Item -LiteralPath $full -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'RX build workspace cleanup does not accept a reparse point.'
        }
        Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction Stop
    }
}

function Remove-RxProjectBuildDirectory {
    param([Parameter(Mandatory = $true)][string]$ProjectPath)
    $project = (Resolve-Path -LiteralPath $ProjectPath -ErrorAction Stop).Path.TrimEnd('\', '/')
    $build = [IO.Path]::GetFullPath((Join-Path $project 'HardwareDebug'))
    if (-not $build.StartsWith($project + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or
        (Split-Path -Leaf $build) -ne 'HardwareDebug') {
        throw 'RX generated build directory is outside the selected project.'
    }
    if (Test-Path -LiteralPath $build) {
        if ((Get-Item -LiteralPath $build -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'RX generated build cleanup does not accept a reparse point.'
        }
        Remove-Item -LiteralPath $build -Recurse -Force
    }
}

# Hash public source inputs only. Generated build directories and submodule
# contents are not project-generation inputs. Keep caller-injected profiles as
# the baseline; callers restore their intentional edits in finally.
function Get-RxE2StudioProjectInputState {
    param([string[]]$ProjectPaths, [string[]]$BuildDirectories, [string[]]$ExcludedPaths, [switch]$RejectUntracked)
    $state = @{}
    foreach ($project in $ProjectPaths) {
        $root = (Resolve-Path -LiteralPath $project -ErrorAction Stop).Path.TrimEnd('\', '/')
        $untracked = @{}
        $gitFiles = @(& git -C $root ls-files --error-unmatch -- .project 2>$null)
        if ($LASTEXITCODE -eq 0 -and $gitFiles.Count -gt 0) {
            $inventory = (@(& git -C $root ls-files -z --cached --others --exclude-standard -- .) -join "`n")
            if ($LASTEXITCODE -ne 0) { throw 'Cannot enumerate RX project source inputs.' }
            $files = @($inventory -split "`0" | Where-Object { $_ } | ForEach-Object { Join-Path $root $_ })
            if ($RejectUntracked) {
                $others = (@(& git -C $root ls-files -z --others --exclude-standard -- .) -join "`n")
                if ($LASTEXITCODE -ne 0) { throw 'Cannot enumerate unregistered RX source inputs.' }
                foreach ($other in @($others -split "`0" | Where-Object { $_ })) {
                    $untracked[[IO.Path]::GetFullPath((Join-Path $root $other))] = $true
                }
            }
        } else {
            # Source-copy IDT projects have no Git metadata. Do not descend into
            # their supplied dependency trees or the disposable IDE workspace.
            $files = [Collections.Generic.List[string]]::new()
            $pending = [Collections.Generic.Stack[string]]::new()
            $pending.Push($root)
            while ($pending.Count -gt 0) {
                foreach ($item in Get-ChildItem -LiteralPath $pending.Pop() -Force -ErrorAction Stop) {
                    if ($item.PSIsContainer) {
                        if ($item.Name -notin (@('.git', '.metadata', 'lib') + $BuildDirectories) -and
                            -not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                            $pending.Push($item.FullName)
                        }
                    # Generated RCPC sidecars follow the checkout's *.rcpc
                    # ignore rule. The Git inventory still protects tracked RCPC.
                    } elseif ($item.Extension -ine '.rcpc') { $files.Add($item.FullName) }
                }
            }
        }
        foreach ($path in $files) {
            $full = [IO.Path]::GetFullPath($path)
            $relative = [IO.Path]::GetRelativePath($root, $full)
            if (($relative -split '[\\/]')[0] -in $BuildDirectories -or $full -in $ExcludedPaths) { continue }
            if (Test-Path -LiteralPath $full -PathType Leaf) {
                if ($RejectUntracked -and $untracked.ContainsKey($full)) {
                    throw "RX project has unregistered source inputs; inspect or register before retrying: $full"
                }
                $state[$full] = (Get-FileHash -LiteralPath $full -Algorithm SHA256 -ErrorAction Stop).Hash
            }
        }
    }
    return $state
}

# Read the redirected bytes before any StreamReader can replace invalid UTF-8.
# Buffers are private, bounded to 32 MiB per stream, and never written as artifacts.
function Initialize-RxBuildOutputCapture {
    if ('RxBuildOutputCapture' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
public sealed class RxBuildOutputCapture {
    [DllImport("kernel32.dll")] public static extern uint GetACP();
    public byte[] Bytes;
    public long ByteCount;
    public bool LimitExceeded;
    public static async Task<RxBuildOutputCapture> ReadAsync(Stream input) {
        const int limit = 32 * 1024 * 1024;
        var result = new RxBuildOutputCapture();
        using (var buffer = new MemoryStream()) {
            var block = new byte[8192];
            int count;
            while ((count = await input.ReadAsync(block, 0, block.Length).ConfigureAwait(false)) > 0) {
                result.ByteCount += count;
                int retained = (int)Math.Min(count, limit - buffer.Length);
                buffer.Write(block, 0, retained);
                if (retained != count) result.LimitExceeded = true;
            }
            result.Bytes = buffer.ToArray();
        }
        return result;
    }
    public string Text;
    public int Utf8Lines, FallbackLines, UndecodableLines, UpstreamReplacementLines;
    public void Decode(Encoding fallback) {
        var strictUtf8 = new UTF8Encoding(false, true);
        var text = new StringBuilder();
        int start = Bytes.Length >= 3 && Bytes[0] == 0xEF && Bytes[1] == 0xBB && Bytes[2] == 0xBF ? 3 : 0;
        for (int end = start; end < Bytes.Length; end++) {
            if (Bytes[end] != 10 && end != Bytes.Length - 1) continue;
            int length = end - start + 1;
            string line;
            try {
                line = strictUtf8.GetString(Bytes, start, length);
                Utf8Lines++;
                if (line.IndexOf('\uFFFD') >= 0) UpstreamReplacementLines++;
            } catch (DecoderFallbackException) {
                try {
                    line = fallback.GetString(Bytes, start, length);
                    FallbackLines++;
                } catch (DecoderFallbackException) {
                    // The private text records the loss; the public summary only counts it.
                    line = Encoding.UTF8.GetString(Bytes, start, length);
                    UndecodableLines++;
                }
            }
            text.Append(line);
            start = end + 1;
        }
        Text = text.ToString();
        Bytes = null;
    }
}
'@
}

# This projection accepts no source contents and copies no diagnostic message.
# A caller must review each public basename; unknown paths/names are omitted.
function Get-RxBuildDiagnosticSummary {
    param([object[]]$Streams, [string[]]$PublicFileNames, [int]$FallbackCodePage, [string]$FallbackSource,
          [switch]$IncludeUndefinedLinkSymbols)
    $allowed = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($name in $PublicFileNames) { [void]$allowed.Add($name) }
    $diagnostics = [Collections.Generic.List[object]]::new()
    $metadata = [Collections.Generic.List[object]]::new()
    $failure = $false
    foreach ($stream in $Streams) {
        $capture = $stream.capture
        [void]$metadata.Add([ordered]@{
            stream = $stream.name
            byte_count = $capture.ByteCount
            capture_limit_exceeded = $capture.LimitExceeded
            fallback_code_page = $FallbackCodePage
            fallback_source = $FallbackSource
            utf8_line_count = $capture.Utf8Lines
            fallback_line_count = $capture.FallbackLines
            undecodable_line_count = $capture.UndecodableLines
            upstream_replacement_line_count = $capture.UpstreamReplacementLines
            encoding_status = if ($capture.UpstreamReplacementLines -gt 0) { 'upstream_replacement_present' }
                elseif ($capture.UndecodableLines -gt 0) { 'undecodable_bytes' }
                elseif ($capture.FallbackLines -gt 0) { 'fallback_used' } else { 'strict_utf8' }
        })
        foreach ($line in ($capture.Text -split '\r?\n')) {
            $item = [ordered]@{ stream = $stream.name }
            $filename = $null
            if ($IncludeUndefinedLinkSymbols.IsPresent -and
                $line -cmatch '^\s*(?:\*\*\s+)?E0562310(?:\s+\(E\))?(?:\s*:\s*|\s+)Undefined external symbol "(?<symbol>[A-Za-z_?$@][A-Za-z0-9_?$@.]{0,255})" (?:referenced|referred to) in "(?<object>[^"\r\n]+)"') {
                $item.code = 'E0562310'
                $item.category = 'ccrx_error'
                $item.symbol = $Matches.symbol
                $objectName = ($Matches.object -split '[\\/]')[-1]
                if ($objectName -match '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,250}\.(?:obj|o|lib)$') {
                    $item.referencing_object = $objectName
                }
                $failure = $true
            } elseif ($line -cmatch '^(?:"(?<file>[^"\r\n]+)"|(?<file>[^()\r\n]+))\((?<line>[1-9][0-9]*)\)\s*:\s*(?<code>[CEFWM]05[0-9]{5})\b' -or
                $line -cmatch '^(?<code>[CEFWM]05[0-9]{5})\s*:') {
                $item.code = $Matches.code
                $item.category = switch ($Matches.code[0]) {
                    'C' { 'ccrx_internal' } 'E' { 'ccrx_error' } 'F' { 'ccrx_fatal' }
                    'W' { 'ccrx_warning' } 'M' { 'ccrx_message' }
                }
                if ($Matches.ContainsKey('file')) {
                    $filename = ($Matches.file -split '[\\/]')[-1]
                    $lineNumber = 0
                    if ([int]::TryParse($Matches.line, [ref]$lineNumber)) { $item.line = $lineNumber }
                }
                if ($item.category -in @('ccrx_internal', 'ccrx_error', 'ccrx_fatal')) { $failure = $true }
            } elseif ($line -cmatch '^make(?:\[[0-9]+\])?: \*\*\* \[(?<target>[^\]\r\n]+)\] Error (?<number>[1-9][0-9]*)\s*$') {
                $goal = ($Matches.target -split ':')[-1].Trim()
                $item.category = if ($goal -ceq 'clean') { 'make_clean_error' } else { 'make_error' }
                $number = 0
                if ([int]::TryParse($Matches.number, [ref]$number)) { $item.error_number = $number }
                $filename = ($goal -split '[\\/]')[-1]
                if ($item.category -eq 'make_error') { $failure = $true }
            } elseif ($line -cmatch '^make(?:\[[0-9]+\])?: \*\*\* No rule to make target [\x27\x60]clean[\x27\x60]\.\s+Stop\.\s*$') {
                $item.category = 'make_clean_missing_rule'
            } else { continue }
            if ($filename -and $allowed.Contains($filename)) { $item.file = $filename }
            [void]$diagnostics.Add($item)
        }
    }
    return [ordered]@{
        schema_version = 1
        classification = if ($failure) { 'failed' } else { 'no_failure_diagnostic' }
        streams = @($metadata.ToArray())
        diagnostics = @($diagnostics.ToArray())
    }
}

# One name for all builds of this PC, whichever account and checkout they run in.
$RxE2StudioStartMutex = 'Global\rx-e2studio-cli-start'

function Get-RxFreeCommitBytes {
    # What Windows can still commit: RAM and page file, less what all processes have committed.
    1KB * [long](Get-CimInstance -ClassName Win32_OperatingSystem -Property FreeVirtualMemory -ErrorAction Stop).FreeVirtualMemory
}

function Enter-RxE2StudioStart {
    # The builds of this PC start e2 studio one at a time, and only while Windows can commit enough memory (#304).
    # Returns the mutex that Exit-RxE2StudioStart releases.
    param(
        [Parameter(Mandatory = $true)][long]$NeedBytes,
        [Parameter(Mandatory = $true)][int]$WaitSeconds
    )
    # Builds can run under several accounts. Create() opens an existing mutex with full access.
    $everyone = [Security.Principal.SecurityIdentifier]::new([Security.Principal.WellKnownSidType]::WorldSid, $null)
    $security = [Security.AccessControl.MutexSecurity]::new()
    $security.AddAccessRule([Security.AccessControl.MutexAccessRule]::new($everyone, 'FullControl', 'Allow'))
    $createdNew = $false
    $mutex = [Threading.MutexAcl]::Create($false, $RxE2StudioStartMutex, [ref]$createdNew, $security)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $owned = $false
    try {
        foreach ($wait in @(0, $WaitSeconds)) {
            if (-not $owned) {
                if ($wait -gt 0) { Write-Host 'e2studio-cli waits: another build is starting e2 studio.' }
                # A build that was killed abandons the mutex; the next one then owns it.
                try { $owned = $mutex.WaitOne($wait * 1000) } catch [Threading.AbandonedMutexException] { $owned = $true }
            }
        }
        if (-not $owned) {
            throw "e2studio-cli was not started: other builds were starting e2 studio for $WaitSeconds seconds."
        }
        $told = $false
        while (($free = Get-RxFreeCommitBytes) -lt $NeedBytes) {
            $state = '{0:N1} GB of memory can still be committed, and the start needs {1:N1} GB' -f ($free / 1GB), ($NeedBytes / 1GB)
            if ($clock.Elapsed.TotalSeconds -ge $WaitSeconds) {
                throw "e2studio-cli was not started: $state. Waited $WaitSeconds seconds."
            }
            if (-not $told) { Write-Host "e2studio-cli waits: $state." }
            $told = $true
            Start-Sleep -Seconds ([Math]::Min(5, [Math]::Max(1, $WaitSeconds)))
        }
        if ($clock.Elapsed.TotalSeconds -ge 1) {
            Write-Host ('e2studio-cli waited {0:N0} s for its start.' -f $clock.Elapsed.TotalSeconds)
        }
        return $mutex
    } catch {
        if ($owned) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
        throw
    }
}

function Exit-RxE2StudioStart {
    param([Parameter(Mandatory = $true)][Threading.Mutex]$Mutex)
    $Mutex.ReleaseMutex()
    $Mutex.Dispose()
}

function Invoke-RxE2StudioBuild {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string]$WorkspacePath,
        [Parameter(Mandatory = $true)][string[]]$ProjectPaths,
        [Parameter(Mandatory = $true)][string[]]$BuildTargets,
        [Parameter(Mandatory = $true)][string]$OutputLog,
        [ValidateRange(1, 2147483)][int]$TimeoutSeconds = 600,
        [string[]]$ExpectedOutputs = @(),
        # Opt-in public projection. The ordinary OutputLog remains private.
        [string]$DiagnosticSummaryPath,
        [string[]]$PublicDiagnosticFileNames = @(),
        # Publish only the linker identifier and referencing object basename for E0562310.
        [switch]$IncludeUndefinedLinkSymbols,
        # Zero reads the actual Windows ACP. An explicit page is a caller contract,
        # e.g. 932 for a verified Japanese native tool, never a locale-name guess.
        [ValidateRange(0, 65535)][int]$DiagnosticFallbackCodePage = 0,
        # Accepted for caller compatibility; timeouts never permit make fallback.
        [switch]$AllowTimeoutExitCode,
        # CI builds share one PC. Before the start, a CI build waits this long for the memory below; TimeoutSeconds does
        # not count the wait. 6 GB: e2 studio (1.5 GB), its linker (2.1 GB) and a reserve for the linkers of other builds.
        [ValidateRange(1, 86400)][int]$StartWaitSeconds = 1800,
        [long]$StartNeedBytes = 6GB
    )

    if ($PSVersionTable.PSVersion.Major -lt 7) {
        throw 'RX e2studio-cli builds require PowerShell 7.'
    }
    # A busy PC takes longer for every build. In the CI, tools/ci/rxci_process.py stops a build that stands still (#305).
    # This is the largest number allowed, about 25 days.
    if ($env:GITLAB_CI -eq 'true') { $TimeoutSeconds = 2147483 }
    $tool = (Resolve-Path -LiteralPath $Executable -ErrorAction Stop).Path
    if ((Split-Path -Leaf $tool) -ine 'e2studio-cli.exe') {
        throw 'RX builds require the e2studio-cli.exe command launcher.'
    }
    $workspace = [IO.Path]::GetFullPath($WorkspacePath)
    $log = [IO.Path]::GetFullPath($OutputLog)
    [void](New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log))
    $utf8 = [Text.UTF8Encoding]::new($false)
    Initialize-RxBuildOutputCapture
    $fallbackSource = if ($DiagnosticFallbackCodePage -eq 0) { 'windows_acp' } else { 'explicit' }
    $fallbackCodePage = if ($DiagnosticFallbackCodePage -eq 0) { [int][RxBuildOutputCapture]::GetACP() } else { $DiagnosticFallbackCodePage }
    $fallback = [Text.Encoding]::GetEncoding($fallbackCodePage, [Text.EncoderExceptionFallback]::new(), [Text.DecoderExceptionFallback]::new())
    if ([string]::Join(',', $fallback.GetBytes("`r`n")) -ne '13,10') {
        throw 'RX diagnostic fallback must preserve ASCII line boundaries.'
    }
    foreach ($name in $PublicDiagnosticFileNames) {
        if ($name -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:c|h|s|src|asm|obj|o|lib|mot|abs|map)$' -or $name.Contains('..')) {
            throw 'Public RX diagnostic filenames must be reviewed basenames with a supported source/output extension.'
        }
    }
    $summaryPath = if ($DiagnosticSummaryPath) { [IO.Path]::GetFullPath($DiagnosticSummaryPath) } else { $null }
    if ($summaryPath) {
        if ([IO.Path]::GetExtension($summaryPath) -ine '.json' -or $summaryPath -ieq $log -or $summaryPath -in $ExpectedOutputs) {
            throw 'RX diagnostic summary must use a separate JSON output path.'
        }
        foreach ($project in $ProjectPaths) {
            $root = (Resolve-Path -LiteralPath $project -ErrorAction Stop).Path.TrimEnd('\', '/')
            if ($summaryPath.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
                throw 'RX diagnostic summary must stay outside project source inputs.'
            }
        }
    }

    $importArguments = [Collections.Generic.List[string]]::new()
    $projectNames = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($project in $ProjectPaths) {
        $path = (Resolve-Path -LiteralPath $project -ErrorAction Stop).Path
        $descriptor = Join-Path $path '.project'
        if (-not (Test-Path -LiteralPath $descriptor -PathType Leaf)) {
            throw "e2 studio project descriptor is missing: $descriptor"
        }
        $xml = [Xml.XmlDocument]::new()
        $xml.Load($descriptor)
        $name = $xml.SelectSingleNode('/projectDescription/name')
        if (-not $name -or [string]::IsNullOrWhiteSpace($name.InnerText) -or
            -not $projectNames.Add($name.InnerText)) {
            throw 'e2 studio project names must be non-empty and unique.'
        }
        [void]$importArguments.Add('-import')
        [void]$importArguments.Add($path)
    }
    $buildArguments = [Collections.Generic.List[string]]::new()
    foreach ($target in $BuildTargets) {
        $parts = $target.Split('/')
        if ($parts.Count -ne 2 -or -not $projectNames.Contains($parts[0]) -or
            [string]::IsNullOrWhiteSpace($parts[1])) {
            throw "Build target must identify an imported project/configuration: $target"
        }
        # CLI selectors accept regular expressions. Quote an exact project and
        # configuration so a name containing punctuation cannot select siblings.
        $selector = '^' + [regex]::Escape($target) + '$'
        [void]$buildArguments.Add('-build')
        [void]$buildArguments.Add($selector)
    }
    if ($projectNames.Count -eq 0 -or $BuildTargets.Count -eq 0) {
        throw 'At least one RX project and build target are required.'
    }

    $buildDirectories = @($BuildTargets | ForEach-Object { ($_ -split '/')[1] })
    $expected = @($ExpectedOutputs | ForEach-Object {
        if (-not [IO.Path]::IsPathFullyQualified($_)) { throw 'Expected RX build outputs must use absolute paths.' }
        [IO.Path]::GetFullPath($_)
    })
    $inputState = Get-RxE2StudioProjectInputState -ProjectPaths $ProjectPaths `
        -BuildDirectories $buildDirectories -ExcludedPaths (@($log) + $expected) -RejectUntracked
    # A preflight rejection must not overwrite the preceding failed run's log.
    [IO.File]::WriteAllText($log, '', $utf8)
    $buildStartUtc = [DateTime]::UtcNow

    # Keep import-time metadata in memory. Parent helpers restore source files
    # in finally; only a rejected configuration persists these private snapshots.
    $importSnapshots = [Collections.Generic.List[object]]::new()
    $captureMetadata = {
        param([string]$Phase)
        $files = @{}
        foreach ($project in $ProjectPaths) {
            foreach ($file in Get-ChildItem -LiteralPath $project -File -Force) {
                if ($file.Name -in @('.project', '.cproject') -or $file.Extension -eq '.rcpc') {
                    $files[$file.FullName] = [IO.File]::ReadAllBytes($file.FullName)
                }
            }
        }
        [void]$importSnapshots.Add(@{ phase = $Phase; files = $files })
    }
    & $captureMetadata 'before-imports'

    $timer = [Diagnostics.Stopwatch]::StartNew()
    $remainingMs = [Math]::Floor(($TimeoutSeconds * 1000.0) - $timer.Elapsed.TotalMilliseconds)
    if ($remainingMs -le 0) {
        throw "e2studio-cli import/build timed out after $TimeoutSeconds seconds. See $log"
    }
    # Without a private config.ini, Equinox links the installation as a parent
    # and p2 can still open the parent registry for writing.
    $configurationRoot = Join-Path ([IO.Path]::GetTempPath()) ('rx-e2-' + [IO.Path]::GetRandomFileName())
    [void](New-Item -ItemType Directory -Path $configurationRoot -ErrorAction Stop)
    $configuration = Join-Path $configurationRoot 'cfg'
    $configurationCleanupFailed = $false
    $startMutex = $null
    try {
        $installedConfiguration = Join-Path (Split-Path -Parent $tool) 'configuration'
        $bundleDirectory = 'org.eclipse.equinox.simpleconfigurator'
        [void](New-Item -ItemType Directory -Path (Join-Path $configuration $bundleDirectory) -ErrorAction Stop)
        $configIni = Join-Path $configuration 'config.ini'
        Copy-Item -LiteralPath (Join-Path $installedConfiguration 'config.ini') -Destination $configIni -ErrorAction Stop
        Copy-Item -LiteralPath (Join-Path $installedConfiguration "$bundleDirectory/bundles.info") `
            -Destination (Join-Path $configuration $bundleDirectory) -ErrorAction Stop
        $toolchainDirectory = 'com.renesas.cdt.core'
        $toolchainStore = Join-Path $installedConfiguration "$toolchainDirectory/toolchainStore.xml"
        if (Test-Path -LiteralPath $toolchainStore -PathType Leaf -ErrorAction Stop) {
            $privateToolchains = Join-Path $configuration $toolchainDirectory
            [void](New-Item -ItemType Directory -Path $privateToolchains -ErrorAction Stop)
            Copy-Item -LiteralPath $toolchainStore -Destination $privateToolchains -ErrorAction Stop
        }
        $installedPreferences = Join-Path $installedConfiguration '.settings'
        if (Test-Path -LiteralPath $installedPreferences -PathType Container -ErrorAction Stop) {
            $privatePreferences = Join-Path $configuration '.settings'
            [void](New-Item -ItemType Directory -Path $privatePreferences -ErrorAction Stop)
            Get-ChildItem -LiteralPath $installedPreferences -Filter '*.prefs' -File -Force -ErrorAction Stop |
                Copy-Item -Destination $privatePreferences -ErrorAction Stop
        }
        [IO.File]::AppendAllText($configIni, "`nosgi.configuration.cascaded=false`neclipse.p2.data.area=@config.dir/../p2/`n")
        $arguments = @('-nosplash', '-configuration', $configuration, '-data', $workspace, '-application',
            'org.eclipse.cdt.managedbuilder.core.headlessbuild') +
            $importArguments.ToArray() + $buildArguments.ToArray()
        $psi = [Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = $tool
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        # Without a limit, the JVM allows itself a quarter of the RAM and commits up to 4.3 GB at its start; with this one,
        # 1.5 GB (#304). e2studio-cli reads neither e2studio.ini nor -vmargs. An option of the caller comes last and wins.
        $psi.Environment['JAVA_TOOL_OPTIONS'] = "-Xmx2g $($env:JAVA_TOOL_OPTIONS)".Trim()
        foreach ($argument in $arguments) { [void]$psi.ArgumentList.Add($argument) }
        if ($env:GITLAB_CI -eq 'true') {
            $timer.Stop()
            $startMutex = Enter-RxE2StudioStart -NeedBytes $StartNeedBytes -WaitSeconds $StartWaitSeconds
            $timer.Start()
        }
        [IO.File]::AppendAllText($log, '+ e2studio-cli ' + ($arguments -join ' ') + [Environment]::NewLine, $utf8)
        Write-Host "e2studio-cli headless import/build; output: $log"
        $process = [Diagnostics.Process]::Start($psi)
        $stdout = [RxBuildOutputCapture]::ReadAsync($process.StandardOutput.BaseStream)
        $stderr = [RxBuildOutputCapture]::ReadAsync($process.StandardError.BaseStream)
        if ($startMutex) {
            # The JVM commits its first heap within 10 seconds. Only then can the next build see what is left.
            [void]$process.WaitForExit([int][Math]::Min(10000, $remainingMs))
            Exit-RxE2StudioStart -Mutex $startMutex
            $startMutex = $null
        }
        $remainingMs = [Math]::Max(0, [Math]::Floor(($TimeoutSeconds * 1000.0) - $timer.Elapsed.TotalMilliseconds))
        $timedOut = -not $process.WaitForExit([int]$remainingMs)
        if ($timedOut) {
            try { $process.Kill($true) }
            catch { throw "Could not terminate timed-out e2studio-cli: $($_.Exception.Message)" }
            if (-not $process.WaitForExit(10000)) {
                throw 'Timed-out e2studio-cli is still running; make fallback is unsafe.'
            }
        }
        # An exited launcher can leave an orphan holding its output pipes. Drain
        # both streams only within the remaining import/build budget, never forever.
        # After a timeout kill, allow a bounded grace to retain the terminated tool's
        # private output; this never permits a make fallback.
        $drainWaitMs = if ($timedOut) { 5000 } else {
            [Math]::Max(0, [Math]::Floor(($TimeoutSeconds * 1000.0) - $timer.Elapsed.TotalMilliseconds))
        }
        $streams = [Threading.Tasks.Task]::WhenAll([Threading.Tasks.Task[]]@($stdout, $stderr))
        if (-not $streams.Wait([int]$drainWaitMs)) {
            [IO.File]::AppendAllText($log, 'Output drain timed out; make fallback is unsafe.' + [Environment]::NewLine, $utf8)
            throw "e2studio-cli output drain timed out after $TimeoutSeconds seconds; make fallback is unsafe. See $log"
        }
        $stdout.Result.Decode($fallback)
        $stderr.Result.Decode($fallback)
        $text = [string]::Join([Environment]::NewLine, @($stdout.Result.Text, $stderr.Result.Text))
        [IO.File]::AppendAllText($log, $text + [Environment]::NewLine, $utf8)
    } finally {
        if ($startMutex) { Exit-RxE2StudioStart -Mutex $startMutex }
        try {
            if (Test-Path -LiteralPath $configuration -PathType Container) {
                foreach ($equinoxLog in Get-ChildItem -LiteralPath $configuration -Filter '*.log' -File -ErrorAction Stop) {
                    [IO.File]::AppendAllText($log, "`n--- Equinox: $($equinoxLog.Name) ---`n", $utf8)
                    [IO.File]::AppendAllText($log, [IO.File]::ReadAllText($equinoxLog.FullName) + "`n", $utf8)
                }
            }
        } catch {
            Write-Warning 'Could not collect Equinox logs.' -WarningAction Continue
        }
        try {
            Remove-RxE2Workspace -Path $configurationRoot
        } catch {
            try {
                [IO.File]::AppendAllText($log, "`nCould not remove temporary Eclipse configuration: $($_.Exception.Message)`n", $utf8)
            } catch {
                Write-Warning 'Could not record the Eclipse configuration cleanup failure.' -WarningAction Continue
            }
            $configurationCleanupFailed = $true
        }
    }
    if ($summaryPath) {
        $summary = Get-RxBuildDiagnosticSummary -Streams @(
            @{ name = 'stdout'; capture = $stdout.Result }, @{ name = 'stderr'; capture = $stderr.Result }
        ) -PublicFileNames $PublicDiagnosticFileNames -FallbackCodePage $fallbackCodePage -FallbackSource $fallbackSource `
            -IncludeUndefinedLinkSymbols:$IncludeUndefinedLinkSymbols
        [void](New-Item -ItemType Directory -Force -Path (Split-Path -Parent $summaryPath))
        [IO.File]::WriteAllText($summaryPath, (ConvertTo-Json -InputObject $summary -Depth 5), $utf8)
    }
    if ($stdout.Result.LimitExceeded -or $stderr.Result.LimitExceeded) {
        throw "e2studio-cli output exceeded the private capture limit; diagnostics are incomplete. See $log"
    }
    & $captureMetadata 'after-headless-run'
    $afterState = Get-RxE2StudioProjectInputState -ProjectPaths $ProjectPaths `
        -BuildDirectories $buildDirectories -ExcludedPaths (@($log) + $expected)
    $changed = @(@($inputState.Keys) + @($afterState.Keys) | Sort-Object -Unique | Where-Object {
        -not $inputState.ContainsKey($_) -or -not $afterState.ContainsKey($_) -or
        $inputState[$_] -ne $afterState[$_]
    })
    if ($changed.Count -gt 0) {
        # Paths and hashes suffice; never print or archive source/header bodies.
        $changes = @($changed | ForEach-Object {
            [ordered]@{
                path = $_
                change = if (-not $inputState.ContainsKey($_)) { 'added' } elseif (-not $afterState.ContainsKey($_)) { 'deleted' } else { 'modified' }
                before_sha256 = $inputState[$_]
                after_sha256 = $afterState[$_]
            }
        })
        [IO.File]::AppendAllText($log, 'Unexpected RX project input changes:' + [Environment]::NewLine +
            (ConvertTo-Json -InputObject $changes -Depth 3 -Compress) + [Environment]::NewLine, $utf8)
    }
    if ($timedOut) {
        throw "e2studio-cli import/build timed out after $TimeoutSeconds seconds. See $log"
    }
    if ($text -match '(?im)^No Config matched\b') {
        try {
            $diagnostics = Join-Path ([IO.Path]::GetTempPath()) ('rx-e2-import-' + [guid]::NewGuid().ToString('N'))
            [void](New-Item -ItemType Directory -Path $diagnostics)
            $index = [Collections.Generic.List[object]]::new()
            for ($number = 0; $number -lt $importSnapshots.Count; $number++) {
                $snapshot = $importSnapshots[$number]
                $folder = Join-Path $diagnostics ([string]$number)
                [void](New-Item -ItemType Directory -Path $folder)
                $mapping = @{}
                foreach ($path in @($snapshot.files.Keys | Sort-Object)) {
                    $filename = [string]$mapping.Count + '-' + [IO.Path]::GetFileName($path)
                    [IO.File]::WriteAllBytes((Join-Path $folder $filename), $snapshot.files[$path])
                    $mapping[$path] = [string]$number + '/' + $filename
                }
                [void]$index.Add(@{ phase = $snapshot.phase; files = $mapping })
            }
            [IO.File]::WriteAllText((Join-Path $diagnostics 'index.json'), (ConvertTo-Json -InputObject @($index.ToArray()) -Depth 5), $utf8)
            $workspaceLog = Join-Path $workspace '.metadata/.log'
            if (Test-Path -LiteralPath $workspaceLog -PathType Leaf) {
                Copy-Item -LiteralPath $workspaceLog -Destination (Join-Path $diagnostics 'workspace.log')
            }
            [IO.File]::AppendAllText($log, 'Private import metadata diagnostics: ' + $diagnostics + [Environment]::NewLine, $utf8)
        } catch {
            [IO.File]::AppendAllText($log, 'Could not preserve import metadata diagnostics.' + [Environment]::NewLine, $utf8)
        }
    }
    # The installed launcher returns zero even when an import path cannot
    # be found or no workspace was supplied. Reject those command failures.
    if ($text -match '(?im)^(?:Command requires a workspace\.|Project: .+ can\x27t be found|Unknown command\b|Error importing\b|Import failed\b|No Config matched\b)') {
        throw "e2studio-cli headless build was rejected. See $log"
    }
    if ($process.ExitCode -ne 0) {
        # The JVM names the memory it did not get, for example "Native memory allocation (mmap) failed to map 1937768448 bytes".
        $memory = [regex]::Match($text, '(?im)^.*(?:insufficient memory for the Java Runtime Environment|java\.lang\.OutOfMemoryError).*$')
        if ($memory.Success) {
            $bytes = [regex]::Match($text, '(?i)failed to (?:map|allocate|reserve|commit) (\d+) bytes').Groups[1].Value
            $size = if ($bytes) { ' It did not get {0:N1} GB.' -f ([double]$bytes / 1GB) } else { '' }
            throw ("e2studio-cli ran out of memory (exit code $($process.ExitCode)).$size " +
                ('{0:N1} GB can be committed now. See {1}' -f ((Get-RxFreeCommitBytes) / 1GB), $log))
        }
        throw "e2studio-cli failed with exit code $($process.ExitCode). See $log"
    }
    # The launcher can return zero after CC-RX/compiler/assembler/linker errors.
    # CC-RX manual Table 10.1: C internal, E error, F fatal; W/M continue.
    # Inspect diagnostic codes, not arbitrary words that may occur in warnings.
    if ($text -match '(?im)\b[CEF]05\d{5}\b') {
        throw "e2studio-cli reported a compiler, assembler or linker error. See $log"
    }
    if ($changed.Count -gt 0) {
        throw "e2studio-cli changed project inputs unexpectedly; preserve the log and inspect before retrying. See $log"
    }
    foreach ($output in $expected) {
        if (-not (Test-Path -LiteralPath $output -PathType Leaf)) {
            throw "Expected RX build output is missing: $output"
        }
        $item = Get-Item -LiteralPath $output
        if ($item.Length -eq 0 -or $item.LastWriteTimeUtc -lt $buildStartUtc) {
            throw "Expected RX build output is empty or stale: $output"
        }
    }
    if ($configurationCleanupFailed) {
        throw "Could not remove temporary Eclipse configuration. See $log"
    }
    return 0
}

# CLI and legacy Crypto come from monorepos; their selected source directories
# have no nested dependencies. Other runtime/test roots retain their pinned
# recursive dependencies. Source-copy IDT builds must already contain them.
function Assert-RxSubmodulePins {
    param(
        [Parameter(Mandatory = $true)][string]$Repository,
        [string[]]$Access = @(),
        [switch]$Recursive
    )
    $arguments = @('-C', $Repository) + $Access + @('submodule', 'status')
    if ($Recursive) { $arguments += '--recursive' }
    $rows = @(& git @arguments)
    if ($LASTEXITCODE -ne 0) { throw "Cannot read submodule status: $Repository" }
    $invalid = @(
        foreach ($row in $rows) {
            if ($row.StartsWith(' ')) { continue }
            if ($Recursive -and $row -match '^-([0-9a-f]+) (.+)$') {
                # A missing gitlink has no ref description. Find the checkout
                # that owns it and check the update mode that Git itself used.
                $path = Join-Path $Repository $Matches[2]
                $owner = Split-Path -Parent $path
                while ($owner -ne $Repository -and
                       -not (Test-Path -LiteralPath (Join-Path $owner '.git'))) {
                    $owner = Split-Path -Parent $owner
                }
                $relative = [IO.Path]::GetRelativePath($owner, $path).Replace('\', '/')
                $entries = @(& git -C $owner config --file .gitmodules --get-regexp '^submodule\..*\.path$')
                $declaredSkip = $false
                foreach ($entry in $entries) {
                    $key, $value = $entry -split '\s+', 2
                    if ($value -cne $relative) { continue }
                    $update = & git -C $owner @Access config --get ($key -replace '\.path$', '.update')
                    $declaredSkip = $LASTEXITCODE -eq 0 -and $update -ceq 'none'
                    break
                }
                if ($declaredSkip) { continue }
            }
            $row
        }
    )
    if ($invalid.Count) {
        throw "Missing or mismatched submodules in ${Repository}:`n$($invalid -join "`n")"
    }
}

function Initialize-RxBuildDependencies {
    param(
        [Parameter(Mandatory = $true)][string]$ProjectRoot,
        [string]$GitConfigInclude,
        [switch]$VerifyPins
    )
    $root = (Resolve-Path -LiteralPath $ProjectRoot -ErrorAction Stop).Path
    $gitRoot = & git -C $root rev-parse --show-toplevel 2>$null
    if ($LASTEXITCODE -ne 0 -or [IO.Path]::GetFullPath($gitRoot).TrimEnd('\', '/') -ine $root.TrimEnd('\', '/')) {
        if ($VerifyPins) { throw "Cannot verify submodules outside the checkout: $root" }
        return
    }
    $sourceOnly = @('Middleware/FreeRTOS-Plus-CLI', 'Middleware/freertos_plus')
    $rows = @(& git -C $root config --file .gitmodules --get-regexp '^submodule\..*\.path$')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read pinned RX dependency paths.' }
    $include = $GitConfigInclude
    if (-not $include) { $include = & git -C $root config --get include.path 2>$null }
    $access = @()
    if ($include) { $access = @('-c', "include.path=$include") }
    if ($VerifyPins) { Assert-RxSubmodulePins -Repository $root -Access $access }
    foreach ($row in $rows) {
        $parts = $row -split '\s+', 2
        if ($parts.Count -ne 2) { throw 'Invalid submodule path entry.' }
        $relative = $parts[1]
        if ($sourceOnly -contains $relative) { continue }
        $dependency = Join-Path $root $relative
        if (-not (Test-Path -LiteralPath (Join-Path $dependency '.gitmodules') -PathType Leaf)) { continue }
        $messages = & git -C $dependency @access submodule update --init --recursive --depth 1 2>&1
        if ($LASTEXITCODE -ne 0) {
            # The reason of Git is only here: the caller sees no more than the name of the dependency.
            $messages | Select-Object -Last 20 |
                ForEach-Object { Write-Host ("$_" -replace '(?i)(https?://)[^/\s]*@', '$1') }
            if ($VerifyPins) { Assert-RxSubmodulePins -Repository $dependency -Access $access -Recursive }
            throw "Pinned nested dependency initialization failed: $relative"
        }
        if ($VerifyPins) { Assert-RxSubmodulePins -Repository $dependency -Access $access -Recursive }
    }
}

function Assert-RxCommonKernel {
    param([Parameter(Mandatory = $true)][string]$ProjectRoot)
    $guard = Join-Path $ProjectRoot 'tools/ci/check_common_kernel.py'
    if (-not (Test-Path -LiteralPath $guard -PathType Leaf)) {
        throw 'Common Kernel/SC regeneration guard is missing.'
    }
    $python = if ($env:RX72N_IDT_PYTHON) { $env:RX72N_IDT_PYTHON } else { 'python' }
    & $python $guard --repo-root $ProjectRoot
    if ($LASTEXITCODE -ne 0) { throw 'Shared Kernel or SC configuration drifted; preserve the generated files and inspect the guard failure.' }
}
