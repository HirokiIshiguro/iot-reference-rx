param([switch]$TsipHeaders)

$ErrorActionPreference = 'Stop'
$common = (Resolve-Path (Join-Path $PSScriptRoot '../../../Common/FreeRTOS_common')).Path
$deps = (Resolve-Path (Join-Path $PSScriptRoot '../../../Middleware/3rdparty')).Path
$stock = Join-Path $deps 'mbedtls'
$build = Join-Path $PWD "board-mac-test-$PID"
New-Item -ItemType Directory -Path $build | Out-Null
Push-Location $build
try {
    $flags = @('/nologo', '/std:c11', '/I', $PSScriptRoot, '/DMBEDTLS_CONFIG_FILE="sha256_config.h"')
    $library = $stock
    $tsipFlag = @()
    if ($TsipHeaders) {
        $library = Join-Path $deps 'mbedtls_with_TSIP'
        $tsipFlag = @('/DTSIP_TLS_API_ENABLE')
    }
    & cl.exe @flags @tsipFlag /I "$library/include" /c "$common/rx72n_board_mac.c"
    if ($LASTEXITCODE -ne 0) { throw "Board MAC source compilation failed ($LASTEXITCODE)." }

    & cl.exe @flags /I "$stock/include" /I $common /Feboard_mac_test.exe rx72n_board_mac.obj `
        "$common/unique_id.c" "$PSScriptRoot/test_board_mac.c" `
        "$stock/library/platform_util.c" "$stock/library/sha256.c"
    if ($LASTEXITCODE -ne 0) { throw "Board MAC test compilation failed ($LASTEXITCODE)." }
    & ./board_mac_test.exe
    if ($LASTEXITCODE -ne 0) { throw "Board MAC test failed ($LASTEXITCODE)." }
} finally {
    Pop-Location
    Get-ChildItem -LiteralPath $build -File | Remove-Item
    Remove-Item -LiteralPath $build
}
