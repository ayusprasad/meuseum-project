$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path $python)) {
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*uvicorn*backend.app.main*' } | Select-Object -First 1
    if ($running -and $running.ExecutablePath) {
        $python = $running.ExecutablePath
    } else {
        $python = (Get-Command python).Source
    }
    $env:PYTHONPATH = (Join-Path $projectRoot 'vendor') + [IO.Path]::PathSeparator + $projectRoot
}
& $python scripts/verify_all.py
exit $LASTEXITCODE
