param(
    [string]$ProjectRoot = $(Split-Path $PSScriptRoot -Parent),
    [string]$AppMot = "",
    [string]$PrmCsv = "",
    [string]$SigningKey = "",
    [string]$Output = "",
    [string]$TlsBackend = $(if ($env:RX72N_TLS_BACKEND) { $env:RX72N_TLS_BACKEND } else { "software" })
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$projectRoot = (Resolve-Path $ProjectRoot).Path
$rsuBuilder = Join-Path $projectRoot "tools\build_fwup_v2_rsu.py"
$normalizedTlsBackend = $TlsBackend.ToLowerInvariant()
switch ($normalizedTlsBackend) {
    "software" { $appProjectName = "aws_ether_rx72n_envision_kit" }
    "tsip" { $appProjectName = "aws_ether_rx72n_envision_kit_tsip" }
    default { throw "Unsupported RX72N TLS backend: $TlsBackend. Use 'software' or 'tsip'." }
}

if ([string]::IsNullOrWhiteSpace($AppMot)) {
    $AppMot = Join-Path $projectRoot "Projects\$appProjectName\e2studio_ccrx\HardwareDebug\$appProjectName.mot"
}
if ([string]::IsNullOrWhiteSpace($PrmCsv)) {
    $PrmCsv = Join-Path $projectRoot "tools\fwup\rx72n_envision_kit_dual_bank.prm.csv"
}
if ([string]::IsNullOrWhiteSpace($SigningKey)) {
    $SigningKey = Join-Path $projectRoot "sample_keys\secp256r1.privatekey"
}
if ([string]::IsNullOrWhiteSpace($Output)) {
    $Output = Join-Path $projectRoot "rx72n_local_baseline.rsu"
}

if (-not (Test-Path $rsuBuilder)) {
    throw "RSU builder not found: $rsuBuilder"
}
if (-not (Test-Path $AppMot)) {
    throw "Application .mot not found: $AppMot"
}
if (-not (Test-Path $PrmCsv)) {
    throw "PRM CSV not found: $PrmCsv"
}
if (-not (Test-Path $SigningKey)) {
    throw "Signing key not found: $SigningKey"
}

$outputDir = Split-Path $Output -Parent
if ($outputDir) {
    New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
}

Write-Host "=== Generate RX72N RSU ==="
Write-Host "App MOT:    $AppMot"
Write-Host "PRM CSV:    $PrmCsv"
Write-Host "SigningKey: $SigningKey"
Write-Host "Output:     $Output"

$release = python (Join-Path $projectRoot "tools\release_number.py") $AppMot
if ($LASTEXITCODE -ne 0) { throw "Release number calculation failed: $LASTEXITCODE" }
python $rsuBuilder `
    --mot $AppMot `
    --prm $PrmCsv `
    --key $SigningKey `
    --sequence $release `
    --output $Output

if ($LASTEXITCODE -ne 0) {
    throw "RSU generation failed: $LASTEXITCODE"
}
