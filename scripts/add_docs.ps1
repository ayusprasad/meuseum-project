[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$Path, [int]$BackendPort = 8000)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
. (Join-Path $PSScriptRoot 'common.ps1')
$source = (Resolve-Path -LiteralPath $Path).Path
$rt = Get-ProjectRuntime -ProjectRoot $root
if (-not $rt.Python) { throw 'Python >= 3.11 is required.' }
if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }
& $rt.Python -m ingest.watch --add $source --queue-only
if ($LASTEXITCODE -ne 0) { throw 'Could not queue the PDFs.' }
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 3
    if ($health.upload_watcher_running) { Write-Host 'The running guide will ingest these documents automatically.'; exit 0 }
} catch { }
& $rt.Python -m ingest.watch --once
if ($LASTEXITCODE -ne 0) { throw 'Upload watcher failed. Check data/uploads/rejected/ and the server logs.' }
