param(
    [switch]$Lan,
    [switch]$Https,
    [switch]$Rebuild,
    [switch]$Open,
    [int]$Port = 8000,
    [switch]$NonInteractive
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$logDir = Initialize-LogDirectory -ProjectRoot $projectRoot
$rt = Get-ProjectRuntime -ProjectRoot $projectRoot
if (-not $rt.Python) { throw 'Python >= 3.11 not found.' }
if (-not $rt.Node) { throw 'Node.js >= 18 not found.' }
if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }

if ($Https -and (-not $env:VITE_HTTPS_KEY -or -not $env:VITE_HTTPS_CERT -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_KEY) -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_CERT))) {
    throw 'Set VITE_HTTPS_KEY and VITE_HTTPS_CERT before using -Https.'
}
if ($Lan -or $Https) {
    Write-Warning 'LAN/HTTPS mode binds production server to 0.0.0.0. Use only on a trusted network.'
}

$distIndex = Join-Path $projectRoot 'frontend\dist\index.html'
if ($Rebuild -or -not (Test-Path -LiteralPath $distIndex)) {
    Write-Host 'Building frontend production bundle...'
    Push-Location (Join-Path $projectRoot 'frontend')
    try {
        & $rt.Node './node_modules/typescript/bin/tsc' -b
        if ($LASTEXITCODE -ne 0) { throw 'Frontend typecheck failed.' }
        & $rt.Node './node_modules/vite/bin/vite.js' build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend Vite build failed.' }
    } finally { Pop-Location }
}

$owner = Get-PortOwner -Port $Port
if ($owner) {
    if ($owner.IsThisApp) {
        if ($NonInteractive) { throw "Port $Port is in use by this app (PID $($owner.Pid)). Run .\scripts\stop.ps1 first." }
        Stop-ProcessTreeSafe -TargetPid $owner.Pid
        Start-Sleep -Seconds 1
    } else {
        throw "Port $Port is in use by $($owner.Name) (PID $($owner.Pid))."
    }
}

$env:OLLAMA_KEEP_ALIVE = if ($env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE } else { '30m' }
$env:SERVE_FRONTEND = 'true'

$pOut = Join-Path $logDir 'prod.log'
$pErr = Join-Path $logDir 'prod-error.log'
Rotate-LogFile -Path $pOut
Rotate-LogFile -Path $pErr

$bindHost = if ($Lan -or $Https) { '0.0.0.0' } else { '127.0.0.1' }
$args = @('-m', 'uvicorn', 'backend.app.main:app', '--host', $bindHost, '--port', "$Port")
if ($Https) {
    $args += @('--ssl-keyfile', $env:VITE_HTTPS_KEY, '--ssl-certfile', $env:VITE_HTTPS_CERT)
}

$prodProc = $null
try {
    $prodProc = Start-Process -FilePath $rt.Python -ArgumentList $args -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput $pOut -RedirectStandardError $pErr
    $scheme = if ($Https) { 'https' } else { 'http' }
    if ($Https) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
    $deadline = (Get-Date).AddSeconds(180)
    $health = $null
    do {
        Start-Sleep -Milliseconds 500
        if ($prodProc.HasExited) { throw "Production server exited early. Inspect $pErr" }
        try {
            $h = Invoke-RestMethod "$scheme`://127.0.0.1:$Port/api/health" -TimeoutSec 2
            if ($h -and $h.llm_state -in @('warm', 'not configured', 'unavailable')) { $health = $h }
        } catch { }
    } while (-not $health -and (Get-Date) -lt $deadline)
    if (-not $health) { throw "Production server did not become healthy within 180s. Inspect $pErr" }

    Save-PidState -ProjectRoot $projectRoot -State @{
        mode = 'prod'
        prod_pid = $prodProc.Id
        prod_port = $Port
        started_at = (Get-Date).ToString('o')
    }
    Write-Host "Production Guide: $scheme`://localhost:$Port/ (llm_state=$($health.llm_state), gzip+immutable assets+SPA fallback enabled)"
    if ($Lan -or $Https) { Write-Host "Phone: $scheme`://$(Get-LanIpAddress):$Port/" }
    Write-Host 'Press Ctrl+C to stop.'
    if ($Open) { Start-Process "$scheme`://localhost:$Port/" | Out-Null }
    while ($true) {
        Start-Sleep -Seconds 2
        if ($prodProc.HasExited) { throw "Production server exited. Inspect $pErr" }
    }
} finally {
    if ($prodProc -and -not $prodProc.HasExited) { Stop-ProcessTreeSafe -TargetPid $prodProc.Id }
    Remove-PidState -ProjectRoot $projectRoot
}
