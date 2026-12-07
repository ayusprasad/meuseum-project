$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$rt = Get-ProjectRuntime -ProjectRoot $projectRoot
$python = $rt.Python
if (-not $python) {
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*uvicorn*backend.app.main*' } | Select-Object -First 1
    if ($running -and $running.ExecutablePath) {
        $python = $running.ExecutablePath
    } else {
        $python = (Get-Command python).Source
    }
}
$sep = [IO.Path]::PathSeparator
$paths = @($projectRoot)
foreach ($sub in @('vendor', 'vendor_stt', 'vendor_web')) {
    $p = Join-Path $projectRoot $sub
    if (Test-Path -LiteralPath $p) { $paths += $p }
}
if ($env:PYTHONPATH) { $paths += $env:PYTHONPATH }
$env:PYTHONPATH = ($paths -join $sep)
& $python scripts/verify_all.py
exit $LASTEXITCODE
