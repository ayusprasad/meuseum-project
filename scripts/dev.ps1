param([switch]$Https)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
if (-not (Test-Path -LiteralPath '.env')) { throw 'Missing .env. Copy .env.example and set DATASET_DIR and local model configuration.' }
$settings = @{}
Get-Content -LiteralPath '.env' | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { $settings[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'") }
}
if (-not $settings['LLM_MODEL'] -or -not $settings['LLM_BASE_URL']) { throw 'Set LLM_BASE_URL and LLM_MODEL in .env.' }
if (-not $settings['DATASET_DIR'] -or -not (Test-Path -LiteralPath $settings['DATASET_DIR'])) { throw 'DATASET_DIR in .env does not exist.' }
if (-not (Test-Path -LiteralPath 'data/museum.db')) { throw 'Run ./scripts/run.ps1 ingest before starting.' }
if ($Https -and (-not $env:VITE_HTTPS_KEY -or -not $env:VITE_HTTPS_CERT -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_KEY) -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_CERT))) { throw 'Set VITE_HTTPS_KEY and VITE_HTTPS_CERT to valid certificate files before using -Https.' }
try { $tags = Invoke-RestMethod 'http://localhost:11434/api/tags' -TimeoutSec 5 } catch { throw 'Ollama is not reachable at localhost:11434. Start Ollama and retry.' }
foreach ($model in @($settings['LLM_MODEL'], $settings['LLM_FAST_MODEL']) | Select-Object -Unique) {
    if ($model -and $model -notin @($tags.models.name)) { throw "Ollama model '$model' is missing; create or pull it before starting." }
}
$running = @()
try {
    $health = $null
    try { $health = Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2 } catch { }
    if (-not $health) {
        $shell = (Get-Process -Id $PID).Path
        $runner = Join-Path $projectRoot 'scripts/run.ps1'
        $running += Start-Process -FilePath $shell -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',("`"$runner`""),'backend') -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $projectRoot 'data/backend.log') -RedirectStandardError (Join-Path $projectRoot 'data/backend-error.log')
        $deadline = (Get-Date).AddSeconds(300)
        do { Start-Sleep -Milliseconds 500; try { $health=Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2 } catch { } } while (-not $health -and (Get-Date) -lt $deadline)
        if (-not $health) { throw 'Backend did not start; inspect data/backend-error.log.' }
    }
    if ($health.llm_state -ne 'warm') { Write-Warning "Backend model state is '$($health.llm_state)'; check Ollama and data/backend-error.log." }
    $scheme=if($Https){'https'}else{'http'}
    $frontendUp=$false
    try { $null=Invoke-WebRequest "$scheme`://127.0.0.1:5173/" -TimeoutSec 2 -SkipCertificateCheck; $frontendUp=$true } catch { }
    if (-not $frontendUp) {
        $shell = (Get-Process -Id $PID).Path
        $runner = Join-Path $projectRoot 'scripts/run.ps1'
        if (-not $Https) { Remove-Item Env:VITE_HTTPS_KEY,Env:VITE_HTTPS_CERT -ErrorAction SilentlyContinue }
        $running += Start-Process -FilePath $shell -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',("`"$runner`""),'frontend') -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $projectRoot 'data/frontend.log') -RedirectStandardError (Join-Path $projectRoot 'data/frontend-error.log')
        $deadline=(Get-Date).AddSeconds(30)
        do { Start-Sleep -Milliseconds 500; try { $null=Invoke-WebRequest "$scheme`://127.0.0.1:5173/" -TimeoutSec 2 -SkipCertificateCheck; $frontendUp=$true } catch { } } while (-not $frontendUp -and (Get-Date) -lt $deadline)
        if (-not $frontendUp) { throw 'Frontend did not start; inspect data/frontend-error.log.' }
    }
    Write-Host "Guide: $scheme`://localhost:5173/"
    Write-Host 'API: http://127.0.0.1:8000/api/health'
    Write-Host 'Press Ctrl+C to stop services started by this launcher.'
    while ($true) { Start-Sleep -Seconds 2; foreach ($proc in $running) { if ($proc.HasExited) { throw "A service exited; inspect data/*-error.log." } } }
} finally { foreach ($proc in $running) { if (-not $proc.HasExited) { & taskkill.exe /PID $proc.Id /T /F 2>$null | Out-Null } } }
