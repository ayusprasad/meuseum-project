param(
    [switch]$Https,
    [switch]$Lan,
    [switch]$Open,
    [switch]$NonInteractive,
    [int]$Port = 5173,
    [int]$BackendPort = 8000
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$launchFlags = @()
if ($Https) { $launchFlags += '-Https' }
if ($Lan) { $launchFlags += '-Lan' }
if ($Open) { $launchFlags += '-Open' }
if ($NonInteractive) { $launchFlags += '-NonInteractive' }
$launchCommand = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Port $Port -BackendPort $BackendPort"
if ($launchFlags.Count) { $launchCommand += ' ' + ($launchFlags -join ' ') }
Write-Host "Working command: $launchCommand"
try {
    $selfProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $PID" -ErrorAction Stop
    $parentProcess = Get-Process -Id $selfProcess.ParentProcessId -ErrorAction Stop
    if ($parentProcess.ProcessName -ieq 'cmd') {
        Write-Warning "Launched from cmd.exe. Open PowerShell and run: $launchCommand"
    }
} catch { }

$logDir = Initialize-LogDirectory -ProjectRoot $projectRoot

# 1. Execution policy & host power/battery advisories
$userPol = $null
try { $userPol = Get-ExecutionPolicy -Scope CurrentUser -ErrorAction Stop } catch {
    Write-Warning 'Could not read the CurrentUser execution policy; continuing with this PowerShell process policy.'
}
if ($userPol -in @('Restricted', 'Undefined')) {
    Write-Warning 'PowerShell CurrentUser execution policy is Restricted/Undefined. Fix once: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned'
}
$powerOut = (& powercfg /getactivescheme 2>$null) -join ' '
if ($powerOut -and $powerOut -notmatch 'High performance|Ultimate Performance') {
    Write-Warning 'Windows power plan is not High performance (CPU throttling can slow local LLM/retrieval). Switch: powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a3c635c'
}
$battery = Get-CimSafe 'Win32_Battery' | Select-Object -First 1
if ($battery -and $battery.BatteryStatus -eq 1) {
    Write-Warning "Running on battery ($($battery.EstimatedChargeRemaining)%). Plug in AC power for consistent local LLM speed."
}

# 2. Runtime preflight: Python >= 3.11, Node >= 18, deps, .env, DATASET_DIR, data/museum.db, disk/RAM
$rt = Get-ProjectRuntime -ProjectRoot $projectRoot
if (-not $rt.Python) {
    throw 'Python >= 3.11 not found. Install Python 3.11+, create .venv (`py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt`), and retry.'
}
if (-not $rt.Node) {
    throw 'Node.js >= 18 not found. Install Node.js LTS from https://nodejs.org and retry.'
}
if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }

if (-not (Test-Path -LiteralPath 'frontend\node_modules\vite\bin\vite.js')) {
    if ($NonInteractive) {
        throw 'frontend/node_modules missing. Fix: Set-Location frontend; npm install'
    }
    $ans = Read-Host 'frontend/node_modules is missing. Run npm install now? (Y/n)'
    if ($ans -eq '' -or $ans -match '^[Yy]') {
        Push-Location frontend
        try { & npm install } finally { Pop-Location }
    } else {
        throw 'Run `Set-Location frontend; npm install` before starting.'
    }
}

if (-not (Test-Path -LiteralPath '.env')) {
    throw 'Missing .env. Fix: Copy-Item .env.example .env and set DATASET_DIR, LLM_BASE_URL, and LLM_MODEL.'
}
$settings = Read-EnvMap -EnvPath (Join-Path $projectRoot '.env')
foreach ($name in $settings.Keys) {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name, [EnvironmentVariableTarget]::Process))) {
        [Environment]::SetEnvironmentVariable($name, [string]$settings[$name], [EnvironmentVariableTarget]::Process)
    }
}
if (-not $settings['LLM_MODEL'] -or -not $settings['LLM_BASE_URL']) {
    throw 'Set LLM_BASE_URL and LLM_MODEL in .env before starting.'
}
if (-not $settings['DATASET_DIR'] -or -not (Test-Path -LiteralPath $settings['DATASET_DIR'])) {
    throw 'DATASET_DIR in .env is missing or does not exist. Edit .env to point to your PDF folder.'
}

$dbOk = $false
if (Test-Path -LiteralPath 'data\museum.db') {
    $countOut = & $rt.Python -c "import sqlite3; db=sqlite3.connect('data/museum.db'); print(db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0])" 2>$null
    if ($countOut -match '^\d+$' -and [int]$countOut -ge 200) { $dbOk = $true }
}
if (-not $dbOk) {
    if ($NonInteractive) {
        throw 'data/museum.db is missing or incomplete (<200 artifacts). Fix: python -m ingest'
    }
    $ans = Read-Host 'data/museum.db is missing or has <200 artifacts. Run ingest now? (Y/n)'
    if ($ans -eq '' -or $ans -match '^[Yy]') {
        & $rt.Python -m ingest
        if ($LASTEXITCODE -ne 0) { throw 'Ingest failed.' }
    } else {
        throw 'Run `python -m ingest` before starting.'
    }
}

$driveLetter = (Get-Item -LiteralPath $projectRoot).PSDrive.Name
$freeBytes = try { [System.IO.DriveInfo]::new("$driveLetter`:\").AvailableFreeSpace } catch { $null }
if ($null -ne $freeBytes -and $freeBytes -lt 500MB) {
    throw "Low free disk space ($([math]::Round($freeBytes/1MB, 0)) MB). Free at least 500 MB and retry."
} elseif ($null -ne $freeBytes -and $freeBytes -lt 2GB) {
    Write-Warning "Low free disk space ($([math]::Round($freeBytes/1GB, 2)) GB free)."
}
$os = Get-CimSafe 'Win32_OperatingSystem' | Select-Object -First 1
if ($os -and $os.FreePhysicalMemory -lt 1500000) {
    Write-Warning "Low free RAM ($([math]::Round($os.FreePhysicalMemory/1024, 0)) MB free). Local models + Ollama perform best with >= 1.5 GB free."
}

if ($Https -and (-not $env:VITE_HTTPS_KEY -or -not $env:VITE_HTTPS_CERT -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_KEY) -or -not (Test-Path -LiteralPath $env:VITE_HTTPS_CERT))) {
    throw 'Set VITE_HTTPS_KEY and VITE_HTTPS_CERT to valid certificate files before using -Https.'
}
if ($Lan -or $Https) {
    Write-Warning 'LAN/HTTPS mode binds the frontend to 0.0.0.0 so devices on your network can connect. Use only on a trusted network.'
    $fw = Get-NetFirewallProfile -ErrorAction SilentlyContinue | Where-Object { $_.Enabled } | Select-Object -First 1
    if ($fw) {
        Write-Host "Firewall tip: if a phone cannot reach port $Port, allow inbound TCP $Port in Windows Defender Firewall (Private profile)."
    }
}

# 3. Duplicate-instance & port checks
$existingPids = Read-PidState -ProjectRoot $projectRoot
if ($existingPids) {
    $alive = @()
    foreach ($f in @('backend_pid', 'frontend_pid', 'prod_pid')) {
        $p = $existingPids.$f
        if ($p -and (Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue)) { $alive += "$f=$p" }
    }
    if ($alive.Count -gt 0) {
        if ($NonInteractive) {
            throw "An instance of Museum Artifact Guide is already running ($($alive -join ', ')). Stop it first with: .\scripts\stop.ps1"
        }
        $ans = Read-Host "Museum Artifact Guide is already running ($($alive -join ', ')). Stop it and restart? (Y/n)"
        if ($ans -eq '' -or $ans -match '^[Yy]') {
            & (Join-Path $PSScriptRoot 'stop.ps1')
            Start-Sleep -Seconds 1
        } else {
            exit 0
        }
    }
}

foreach ($chk in @(@{Label='Backend'; Port=$BackendPort}, @{Label='Frontend'; Port=$Port})) {
    $owner = Get-PortOwner -Port $chk.Port
    if ($owner) {
        if ($owner.IsThisApp) {
            if ($NonInteractive) {
                throw "$($chk.Label) port $($chk.Port) is already used by this app (PID $($owner.Pid)). Run: .\scripts\stop.ps1"
            }
            $ans = Read-Host "$($chk.Label) port $($chk.Port) is used by an earlier instance of this app (PID $($owner.Pid)). Stop it? (Y/n)"
            if ($ans -eq '' -or $ans -match '^[Yy]') {
                Stop-ProcessTreeSafe -TargetPid $owner.Pid
                Start-Sleep -Seconds 1
            } else {
                throw "Stop PID $($owner.Pid) or pass a free port."
            }
        } else {
            $flagName = if ($chk.Label -eq 'Backend') { 'BackendPort' } else { 'Port' }
            throw "$($chk.Label) port $($chk.Port) is in use by $($owner.Name) (PID $($owner.Pid)). Stop that process or pass -$flagName <free-port>."
        }
    }
}

# 4. Ollama service & model check
$env:OLLAMA_KEEP_ALIVE = if ($env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE } else { '30m' }
$tags = $null
try { $tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3 } catch { }
if (-not $tags) {
    $ollamaCmd = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollamaCmd) { throw 'Ollama is not running and `ollama` was not found in PATH. Start Ollama first.' }
    Write-Host 'Starting Ollama service...'
    Start-Process -FilePath $ollamaCmd -ArgumentList @('serve') -WindowStyle Hidden | Out-Null
    $deadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 500
        try { $tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 } catch { }
    } while (-not $tags -and (Get-Date) -lt $deadline)
    if (-not $tags) { throw 'Ollama did not respond at 127.0.0.1:11434 within 30s.' }
}

$installedModels = @($tags.models.name)
foreach ($model in @($settings['LLM_MODEL'], $settings['LLM_FAST_MODEL']) | Select-Object -Unique) {
    if ($model -and $model -notin $installedModels) {
        $ollamaCmd = (Get-Command ollama -ErrorAction SilentlyContinue).Source
        if (-not $ollamaCmd) { throw "Ollama model '$model' is missing and `ollama` CLI is not in PATH." }
        if ($model -eq 'museum-guide:1.5b' -and (Test-Path -LiteralPath 'data\Modelfile')) {
            Write-Host "Creating Ollama model '$model' from data\Modelfile..."
            & $ollamaCmd create $model -f 'data\Modelfile'
        } else {
            Write-Host "Pulling Ollama model '$model'..."
            & $ollamaCmd pull $model
        }
        if ($LASTEXITCODE -ne 0) { throw "Failed to prepare Ollama model '$model'." }
    }
}

# 5. Start backend and frontend with rotated logs
$qrScheme = if ($Https) { 'https' } else { 'http' }
$configuredQrBase = if ($settings['PUBLIC_BASE_URL']) { $settings['PUBLIC_BASE_URL'] } else { $settings['UPLOAD_QR_BASE_URL'] }
if (-not $configuredQrBase -or $configuredQrBase -match '^https?://(localhost|127\.0\.0\.1)(:\d+)?/?$') {
    $qrHost = if ($Lan -or $Https) { Get-LanIpAddress } else { 'localhost' }
    $computedQrBase = "$qrScheme`://$qrHost`:$Port"
    $env:PUBLIC_BASE_URL = $computedQrBase
    $env:UPLOAD_QR_BASE_URL = $computedQrBase
} else {
    $env:PUBLIC_BASE_URL = $configuredQrBase
    $env:UPLOAD_QR_BASE_URL = $configuredQrBase
}
$bOut = Join-Path $logDir 'backend.log'
$bErr = Join-Path $logDir 'backend-error.log'
$fOut = Join-Path $logDir 'frontend.log'
$fErr = Join-Path $logDir 'frontend-error.log'
foreach ($lf in @($bOut, $bErr, $fOut, $fErr)) { Rotate-LogFile -Path $lf }

$backendProc = $null
$frontendProc = $null
try {
    $backendProc = Start-Process -FilePath $rt.Python `
        -ArgumentList @('-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', "$BackendPort") `
        -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $bOut -RedirectStandardError $bErr

    $deadline = (Get-Date).AddSeconds(180)
    $health = $null
    do {
        Start-Sleep -Milliseconds 500
        if ($backendProc.HasExited) { throw "Backend exited early (code $($backendProc.ExitCode)). Inspect $bErr" }
        try {
            $h = Invoke-RestMethod "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 2
            if ($h -and $h.readiness.database -in @('ready', 'unavailable') -and $h.readiness.records -in @('ready', 'unavailable')) { $health = $h }
        } catch { }
    } while (-not $health -and (Get-Date) -lt $deadline)
    if (-not $health) { throw "Backend did not become healthy within 180s. Inspect $bErr" }
    if ($health.readiness.models -eq 'warming' -or $health.readiness.ollama -eq 'warming') {
        Write-Host "Backend is ready; local models are warming in the background (models=$($health.readiness.models), ollama=$($health.readiness.ollama))."
    } elseif ($health.readiness.models -eq 'unavailable' -or $health.readiness.ollama -eq 'unavailable') {
        Write-Warning "Backend is serving with a degraded model stage (models=$($health.readiness.models), ollama=$($health.readiness.ollama)). Check scripts/doctor.ps1 and $bErr"
    }
    if ($health.roaming_rag) {
        Write-Host 'Offline roaming RAG is active; internet search is disabled for answers.'
    } elseif ($health.web) {
        if ($health.web.message) { Write-Host $health.web.message }
        else { Write-Host "Internet fallback provider: $($health.web.provider)" }
        if ($health.web.provider_chain.Count -gt 0) { Write-Host "Provider fallback chain: $($health.web.provider_chain -join ' -> ')" }
        Write-Host "Allow internet search default: $($health.web.allow_web_default); daily quota remaining: $($health.web.quota_remaining)/$($health.web.quota_daily_limit); timeout: $($health.web.total_budget_s)s total / $($health.web.fetch_timeout_s)s per fetch"
    }

    $viteHost = if ($Lan -or $Https) { '0.0.0.0' } else { '127.0.0.1' }
    $viteEntry = Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js'
    $env:VITE_BACKEND_URL = "http://127.0.0.1:$BackendPort"
    if (-not $Https) { Remove-Item Env:VITE_HTTPS_KEY, Env:VITE_HTTPS_CERT -ErrorAction SilentlyContinue }
    $frontendProc = Start-Process -FilePath $rt.Node `
        -ArgumentList @("`"$viteEntry`"", '--host', $viteHost, '--port', "$Port", '--strictPort') `
        -WorkingDirectory (Join-Path $projectRoot 'frontend') -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $fOut -RedirectStandardError $fErr

    $scheme = if ($Https) { 'https' } else { 'http' }
    if ($Https) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
    $frontendUp = $false
    $fDeadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 400
        if ($frontendProc.HasExited) { throw "Frontend exited early (code $($frontendProc.ExitCode)). Inspect $fErr" }
        try {
            $null = Invoke-WebRequest "$scheme`://127.0.0.1:$Port/" -TimeoutSec 2 -UseBasicParsing
            $frontendUp = $true
        } catch { }
    } while (-not $frontendUp -and (Get-Date) -lt $fDeadline)
    if (-not $frontendUp) { throw "Frontend did not start within 30s. Inspect $fErr" }

    Save-PidState -ProjectRoot $projectRoot -State @{
        mode = 'dev'
        backend_pid = $backendProc.Id
        frontend_pid = $frontendProc.Id
        backend_port = $BackendPort
        frontend_port = $Port
        started_at = (Get-Date).ToString('o')
    }

    Write-Host "Guide: $scheme`://localhost:$Port/"
    Write-Host "API:   http://127.0.0.1:$BackendPort/api/health (models=$($health.readiness.models), ollama=$($health.readiness.ollama), artifacts=$($health.artifacts))"
    if ($health.readiness.stage_ms.Count -gt 0) { Write-Host "Startup stage timings (ms): $($health.readiness.stage_ms | ConvertTo-Json -Compress)" }
    if ($health.upload_watcher_running) { Write-Host 'Document watcher: active (drop PDFs into data\uploads\incoming or use Add document).' }
    if ($Lan -or $Https) {
        $lanIp = Get-LanIpAddress
        Write-Host "Phone: $scheme`://$lanIp`:$Port/"
    }
    Write-Host 'Press Ctrl+C to stop services started by this launcher.'

    if ($Open) { Start-Process "$scheme`://localhost:$Port/" | Out-Null }

    while ($true) {
        Start-Sleep -Seconds 2
        if ($backendProc.HasExited) { throw "Backend exited unexpectedly. Inspect $bErr" }
        if ($frontendProc.HasExited) { throw "Frontend exited unexpectedly. Inspect $fErr" }
    }
} finally {
    if ($frontendProc -and -not $frontendProc.HasExited) { Stop-ProcessTreeSafe -TargetPid $frontendProc.Id }
    if ($backendProc -and -not $backendProc.HasExited) { Stop-ProcessTreeSafe -TargetPid $backendProc.Id }
    Remove-PidState -ProjectRoot $projectRoot
}
