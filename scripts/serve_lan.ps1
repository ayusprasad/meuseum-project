[CmdletBinding()]
param(
    [string]$HostIp = '',
    [int]$Port = 5173,
    [int]$BackendPort = 8000,
    [switch]$Stop,
    [switch]$Cleanup,
    [switch]$Autostart,
    [switch]$Background,
    [switch]$Rebuild,
    [switch]$AllowUploads,
    [switch]$NonInteractive,
    [switch]$Open
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$fwRuleName = 'Museum Guide LAN'
$taskName = 'Museum Artifact Guide LAN'

function Get-LanFirewallStatus {
    param([int]$PublicPort)
    $rule = Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $rule) { return @{ Ok = $false; Exists = $false; Detail = 'Rule missing' } }
    $pf = $rule | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue
    $ports = @()
    if ($pf -and $pf.LocalPort) { $ports = @($pf.LocalPort) }
    $prof = [string]$rule.Profile
    $hasPrivate = ($prof -match 'Private|Any')
    $hasPublic = ($prof -match 'Public|Any')
    $ok = ($rule.Enabled -eq 'True') -and ($rule.Direction -eq 'Inbound') -and ($rule.Action -eq 'Allow') -and ($pf.Protocol -eq 'TCP') -and ($ports -contains "$PublicPort") -and $hasPrivate -and $hasPublic
    return @{
        Ok = $ok
        Exists = $true
        Detail = "Enabled=$($rule.Enabled), Port=$($ports -join ','), Profile=$prof"
    }
}

function Invoke-NativeChecked {
    param([string]$Exe, [string[]]$Arguments, [string]$FailMessage)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | Out-Null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($code -ne 0) { throw "$FailMessage (exit $code)" }
}

function Invoke-ElevatedPowerShell {
    param([string]$Command)
    $encoded = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($Command))
    $proc = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', $encoded)
    return ($proc.ExitCode -eq 0)
}

function Remove-LanFirewallRule {
    $rule = Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
    if (-not $rule) {
        Write-Host "Firewall rule '$fwRuleName' is not present."
        return
    }
    $cmd = "Remove-NetFirewallRule -DisplayName '$fwRuleName' -ErrorAction SilentlyContinue"
    if (Test-IsAdministrator) {
        Remove-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
        Write-Host "Removed firewall rule '$fwRuleName'."
        return
    }
    if (-not $NonInteractive) {
        try {
            if (Invoke-ElevatedPowerShell -Command $cmd) {
                Write-Host "Removed firewall rule '$fwRuleName'."
                return
            }
        } catch { }
    }
    $fwCmdEsc = $cmd.Replace("'", "''")
    Write-Warning "Administrator privileges are required to remove firewall rule '$fwRuleName'. Run this one-line command in an elevated PowerShell (or approve UAC):"
    Write-Host "  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -Command `"$fwCmdEsc`"'"
}

if ($Stop -or $Cleanup) {
    & (Join-Path $PSScriptRoot 'stop.ps1')
    if ($Cleanup) {
        Remove-LanFirewallRule
        $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        if ($existingTask) {
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
            Write-Host "Removed scheduled task '$taskName'."
        }
        $envFile = Join-Path $projectRoot '.env'
        if (Test-Path -LiteralPath $envFile) {
            Set-EnvValues -EnvPath $envFile -Updates @{ LAN_MODE = 'false' }
        }
    } else {
        $fwCheck = Get-LanFirewallStatus -PublicPort $Port
        if ($fwCheck.Exists) {
            Write-Host "Firewall rule '$fwRuleName' kept. Pass -Stop -Cleanup to remove it."
        }
    }
    exit 0
}

$logDir = Initialize-LogDirectory -ProjectRoot $projectRoot
$rt = Get-ProjectRuntime -ProjectRoot $projectRoot
if (-not $rt.Python) {
    throw 'Python >= 3.11 not found. Create .venv (`py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt`) and retry.'
}
if (-not $rt.Node) {
    throw 'Node.js >= 18 not found. Install Node.js LTS from https://nodejs.org and retry.'
}
if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }

if (-not (Test-Path -LiteralPath 'frontend\node_modules\vite\bin\vite.js')) {
    if ($NonInteractive) { throw 'frontend/node_modules missing. Fix: Set-Location frontend; pnpm install' }
    $ans = Read-Host 'frontend/node_modules is missing. Run npm install now? (Y/n)'
    if ($ans -eq '' -or $ans -match '^[Yy]') {
        Push-Location frontend
        try { & npm install } finally { Pop-Location }
    } else {
        throw 'Run `Set-Location frontend; npm install` before starting.'
    }
}

$envPath = Join-Path $projectRoot '.env'
if (-not (Test-Path -LiteralPath $envPath)) {
    throw 'Missing .env. Fix: Copy-Item .env.example .env and set DATASET_DIR.'
}
$settings = Read-EnvMap -EnvPath $envPath
if (-not $settings['LLM_MODEL'] -or -not $settings['LLM_BASE_URL']) {
    throw 'Set LLM_BASE_URL and LLM_MODEL in .env before starting.'
}
if (-not $settings['DATASET_DIR'] -or -not (Test-Path -LiteralPath $settings['DATASET_DIR'])) {
    throw 'DATASET_DIR in .env is missing or does not exist. Edit .env to point to your PDF folder.'
}
if (-not (Test-Path -LiteralPath 'data\museum.db')) {
    throw 'data/museum.db is missing. Run `python -m ingest` first.'
}
$artCount = & $rt.Python -c "import sqlite3; db=sqlite3.connect('data/museum.db'); print(db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0])" 2>$null
if (-not ($artCount -match '^\d+$' -and [int]$artCount -ge 200)) {
    throw 'data/museum.db is incomplete (<200 artifacts). Run `python -m ingest` first.'
}

# A. Detect active LAN IPv4 (or validate -HostIp override)
$lanAdapterLabel = 'manual override'
if ($HostIp) {
    $lanIp = (& $rt.Python -c "import sys; from backend.app.lan import validate_host_ip; print(validate_host_ip(sys.argv[1]))" $HostIp 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $lanIp) {
        throw "Invalid -HostIp '$HostIp'. Provide a reachable IPv4 LAN address (not 127.x or 169.254.x)."
    }
    $lanIp = $lanIp.Trim()
} else {
    $details = Get-LanIpDetails -PythonExe $rt.Python -PythonPath $rt.PythonPath
    if (-not $details -or -not $details.ip) {
        throw 'Could not detect an active Wi-Fi or Ethernet IPv4 address with a default gateway. Connect to Wi-Fi/LAN or pass -HostIp <ip>.'
    }
    $lanIp = [string]$details.ip
    $lanAdapterLabel = "$($details.name)"
    if ($details.description) { $lanAdapterLabel += " ($($details.description))" }
}

$publicOrigin = "https://$lanIp`:$Port"
Write-Host "Detected LAN IP: $lanIp via $lanAdapterLabel"

# Stop any prior instance of THIS app cleanly before rebinding
$existingPids = Read-PidState -ProjectRoot $projectRoot
if ($existingPids) {
    $hasAlive = $false
    foreach ($f in @('backend_pid', 'frontend_pid', 'prod_pid')) {
        $p = $existingPids.$f
        if ($p -and (Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue)) { $hasAlive = $true }
    }
    if ($hasAlive) {
        Write-Host 'Stopping previous Museum Artifact Guide instance...'
        & (Join-Path $PSScriptRoot 'stop.ps1')
        Start-Sleep -Seconds 1
    }
}
foreach ($chk in @(@{Label='Backend'; Port=$BackendPort}, @{Label='Frontend'; Port=$Port})) {
    $owner = Get-PortOwner -Port $chk.Port
    if ($owner) {
        if ($owner.IsThisApp) {
            Stop-ProcessTreeSafe -TargetPid $owner.Pid
            Start-Sleep -Seconds 1
        } else {
            throw "$($chk.Label) port $($chk.Port) is in use by $($owner.Name) (PID $($owner.Pid)). Stop it or pass a different port."
        }
    }
}

# C. HTTPS certificate management in certs/
$certsDir = Join-Path $projectRoot 'certs'
if (-not (Test-Path -LiteralPath $certsDir)) {
    New-Item -ItemType Directory -Force -Path $certsDir | Out-Null
}
$certFile = Join-Path $certsDir 'lan-cert.pem'
$keyFile = Join-Path $certsDir 'lan-key.pem'
$rootCaFile = Join-Path $certsDir 'rootCA.pem'
$rootCaKey = Join-Path $certsDir 'rootCA.key'

$certInfoRaw = & $rt.Python -m backend.app.lan check-cert --cert $certFile --ip $lanIp 2>$null
$certInfo = if ($certInfoRaw) { $certInfoRaw | ConvertFrom-Json } else { @{ valid = $false; reason = 'missing' } }

if (-not $certInfo.valid -or -not (Test-Path -LiteralPath $keyFile)) {
    Write-Host "Generating HTTPS certificate for $lanIp and localhost (reason: $($certInfo.reason))..."
    $mkcertCmd = (Get-Command mkcert -ErrorAction SilentlyContinue).Source
    if (-not $mkcertCmd -and -not $NonInteractive -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        $installAns = Read-Host 'mkcert is not installed (recommended for trusted local HTTPS). Install via winget now? (y/N)'
        if ($installAns -match '^[Yy]') {
            & winget install --id FiloSottile.mkcert -e --accept-source-agreements --accept-package-agreements
            $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
            $mkcertCmd = (Get-Command mkcert -ErrorAction SilentlyContinue).Source
        }
    }

    if ($mkcertCmd) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $mkcertCmd -install 2>&1 | Out-Null
        $caRoot = (& $mkcertCmd -CAROOT 2>$null).Trim()
        $ErrorActionPreference = $prevEap
        if ($caRoot -and (Test-Path -LiteralPath (Join-Path $caRoot 'rootCA.pem'))) {
            Copy-Item -LiteralPath (Join-Path $caRoot 'rootCA.pem') -Destination $rootCaFile -Force
        }
        Invoke-NativeChecked -Exe $mkcertCmd -Arguments @('-cert-file', $certFile, '-key-file', $keyFile, $lanIp, 'localhost', '127.0.0.1', '::1') -FailMessage 'mkcert certificate generation failed'
        Write-Host "Certificate generated with mkcert -> $certFile"
    } else {
        $openssl = Get-OpenSslPath
        if (-not $openssl) {
            throw 'Neither mkcert nor openssl was found. Install mkcert (`winget install FiloSottile.mkcert`) or Git for Windows (OpenSSL) and retry.'
        }
        if (-not (Test-Path -LiteralPath $rootCaFile) -or -not (Test-Path -LiteralPath $rootCaKey)) {
            $caCfg = Join-Path $certsDir 'ca-openssl.cnf'
            @(
                '[req]',
                'distinguished_name = dn',
                'x509_extensions = v3_ca',
                'prompt = no',
                '[dn]',
                'CN = Museum Artifact Guide Local CA',
                'O = Museum Artifact Guide',
                '[v3_ca]',
                'subjectKeyIdentifier = hash',
                'authorityKeyIdentifier = keyid:always,issuer',
                'basicConstraints = critical, CA:TRUE',
                'keyUsage = critical, digitalSignature, cRLSign, keyCertSign'
            ) | Set-Content -LiteralPath $caCfg -Encoding Ascii
            Invoke-NativeChecked -Exe $openssl -Arguments @('req', '-x509', '-new', '-nodes', '-newkey', 'rsa:2048', '-sha256', '-days', '825', '-keyout', $rootCaKey, '-out', $rootCaFile, '-config', $caCfg) -FailMessage 'OpenSSL Root CA generation failed'
            Remove-Item -LiteralPath $caCfg -Force -ErrorAction SilentlyContinue
        }
        $leafCfg = Join-Path $certsDir 'leaf-openssl.cnf'
        $csrFile = Join-Path $certsDir 'lan.csr'
        @(
            '[req]',
            'distinguished_name = dn',
            'req_extensions = v3_req',
            'prompt = no',
            '[dn]',
            "CN = $lanIp",
            '[v3_req]',
            'basicConstraints = CA:FALSE',
            'keyUsage = critical, digitalSignature, keyEncipherment',
            'extendedKeyUsage = serverAuth',
            'subjectAltName = @alt_names',
            '[alt_names]',
            "IP.1 = $lanIp",
            'IP.2 = 127.0.0.1',
            'DNS.1 = localhost'
        ) | Set-Content -LiteralPath $leafCfg -Encoding Ascii
        Invoke-NativeChecked -Exe $openssl -Arguments @('genrsa', '-out', $keyFile, '2048') -FailMessage 'OpenSSL private key generation failed'
        Invoke-NativeChecked -Exe $openssl -Arguments @('req', '-new', '-key', $keyFile, '-out', $csrFile, '-config', $leafCfg) -FailMessage 'OpenSSL CSR generation failed'
        Invoke-NativeChecked -Exe $openssl -Arguments @('x509', '-req', '-in', $csrFile, '-CA', $rootCaFile, '-CAkey', $rootCaKey, '-CAcreateserial', '-out', $certFile, '-days', '397', '-sha256', '-extensions', 'v3_req', '-extfile', $leafCfg) -FailMessage 'OpenSSL certificate signing failed'
        Remove-Item -LiteralPath $leafCfg, $csrFile, (Join-Path $certsDir 'rootCA.srl') -Force -ErrorAction SilentlyContinue
        Write-Host "Self-signed CA + HTTPS certificate generated with OpenSSL -> $certFile"
    }
} else {
    Write-Host "Reusing valid HTTPS certificate for $lanIp (expires $($certInfo.not_after))."
}

# D & G. Configure .env safely for open/shared LAN and sync QR codes
$allowedOrigins = "$publicOrigin,https://localhost:$Port,https://127.0.0.1:$Port"
$staffUploads = ($settings['MYSQL_ENABLED'] -eq 'true') -and ($settings['AUTH_ENABLED'] -ne 'false')
$uploadEnabled = if ($AllowUploads -or $staffUploads) { 'true' } else { 'false' }
Set-EnvValues -EnvPath $envPath -Updates @{
    LAN_MODE = 'true'
    ALLOWED_ORIGINS = $allowedOrigins
    CORS_ORIGINS = $allowedOrigins
    UPLOAD_ENABLED = $uploadEnabled
    UPLOAD_REQUIRE_ADMIN_APPROVAL = 'true'
    ADMIN_LOCALHOST_ONLY = 'true'
    PUBLIC_BASE_URL = $publicOrigin
    UPLOAD_QR_BASE_URL = $publicOrigin
}
$env:LAN_MODE = 'true'
$env:ALLOWED_ORIGINS = $allowedOrigins
$env:CORS_ORIGINS = $allowedOrigins
$env:UPLOAD_ENABLED = $uploadEnabled
$env:UPLOAD_REQUIRE_ADMIN_APPROVAL = 'true'
$env:ADMIN_LOCALHOST_ONLY = 'true'
$env:PUBLIC_BASE_URL = $publicOrigin
$env:UPLOAD_QR_BASE_URL = $publicOrigin

$syncArgs = @('-m', 'backend.app.lan', 'sync-qr', '--base-url', $publicOrigin, '--data-dir', (Join-Path $projectRoot 'data'))
if ($settings['UPLOAD_DIR']) {
    $syncArgs += @('--upload-dir', $settings['UPLOAD_DIR'])
}
$syncRaw = & $rt.Python @syncArgs
if ($LASTEXITCODE -ne 0) { throw 'QR base-URL regeneration failed.' }
$syncRes = $syncRaw | ConvertFrom-Json
if ($syncRes.changed) {
    Write-Host "Updated $($syncRes.qr_count) QR PNG(s) and $($syncRes.pdf_count) uploaded PDF QR page(s) to $publicOrigin (backup: $($syncRes.backup_dir))."
} else {
    Write-Host "QR codes already match $publicOrigin (skipped)."
}

# E. Windows Firewall inbound rule on ONLY the public port (Private + Public)
$fwStatus = Get-LanFirewallStatus -PublicPort $Port
if (-not $fwStatus.Ok) {
    $fwCmd = "Remove-NetFirewallRule -DisplayName '$fwRuleName' -ErrorAction SilentlyContinue; New-NetFirewallRule -DisplayName '$fwRuleName' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private,Public -Description 'Museum Artifact Guide HTTPS LAN front server' | Out-Null"
    if (Test-IsAdministrator) {
        Remove-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
        New-NetFirewallRule -DisplayName $fwRuleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private,Public -Description 'Museum Artifact Guide HTTPS LAN front server' | Out-Null
        Write-Host "Configured Windows Firewall rule '$fwRuleName' (TCP $Port, Private+Public)."
    } elseif (-not $NonInteractive) {
        Write-Host "Requesting elevation to configure Windows Firewall rule '$fwRuleName' (TCP $Port, Private+Public)..."
        try {
            $null = Invoke-ElevatedPowerShell -Command $fwCmd
        } catch { }
        $fwStatus = Get-LanFirewallStatus -PublicPort $Port
        $fwCmdEsc = $fwCmd.Replace("'", "''")
        if ($fwStatus.Ok) {
            Write-Host "Configured Windows Firewall rule '$fwRuleName' (TCP $Port, Private+Public)."
        } else {
            Write-Warning "Firewall rule '$fwRuleName' could not be updated automatically. Phones on Wi-Fi may be blocked until you run this one-line Admin command:"
            Write-Host "  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -Command `"$fwCmdEsc`"'"
        }
    } else {
        $fwCmdEsc = $fwCmd.Replace("'", "''")
        Write-Warning "Not running as Administrator; firewall rule '$fwRuleName' needs update. Run this one-line Admin command:"
        Write-Host "  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -Command `"$fwCmdEsc`"'"
    }
} else {
    Write-Host "Windows Firewall rule '$fwRuleName' already configured ($($fwStatus.Detail))."
}

# F.1 Verify Ollama & model museum-guide:1.5b
$env:OLLAMA_KEEP_ALIVE = if ($env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE } else { '30m' }
$tags = $null
try { $tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3 } catch { }
if (-not $tags) {
    $ollamaCmd = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollamaCmd) { throw 'Ollama is not running and `ollama` was not found in PATH.' }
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

# F.2 Start backend (127.0.0.1 only, production-style: no --reload, 1 worker to keep LLM gate 2/8 + WAL safe)
$bOut = Join-Path $logDir 'lan-backend.log'
$bErr = Join-Path $logDir 'lan-backend-error.log'
$fOut = Join-Path $logDir 'lan-frontend.log'
$fErr = Join-Path $logDir 'lan-frontend-error.log'
foreach ($lf in @($bOut, $bErr, $fOut, $fErr)) { Rotate-LogFile -Path $lf }

$backendProc = $null
$frontendProc = $null
$keepRunning = $false
try {
    Write-Host "Starting FastAPI backend on 127.0.0.1:$BackendPort (1 worker, no --reload)..."
    $backendProc = Start-Process -FilePath $rt.Python `
        -ArgumentList @('-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', "$BackendPort", '--workers', '1') `
        -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $bOut -RedirectStandardError $bErr

    $deadline = (Get-Date).AddSeconds(180)
    $health = $null
    do {
        Start-Sleep -Milliseconds 500
        if ($backendProc.HasExited) { throw "Backend exited early (code $($backendProc.ExitCode)). Inspect $bErr" }
        try {
            $h = Invoke-RestMethod "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 2
            if ($h -and $h.llm_state -in @('warm', 'not configured', 'unavailable')) { $health = $h }
        } catch { }
    } while (-not $health -and (Get-Date) -lt $deadline)
    if (-not $health) { throw "Backend did not become healthy within 180s. Inspect $bErr" }
    if ($health.llm_state -ne 'warm') { Write-Warning "Backend started with llm_state='$($health.llm_state)'. Check Ollama and $bErr" }

    # F.3 Build frontend if dist is missing or stale
    $distIndex = Join-Path $projectRoot 'frontend\dist\index.html'
    $needsBuild = $Rebuild -or -not (Test-Path -LiteralPath $distIndex)
    if (-not $needsBuild) {
        $distTime = (Get-Item -LiteralPath $distIndex).LastWriteTimeUtc
        $srcNewest = @(
            Get-ChildItem -LiteralPath (Join-Path $projectRoot 'frontend\src') -Recurse -File -ErrorAction SilentlyContinue
            Get-Item -LiteralPath @(
                (Join-Path $projectRoot 'frontend\index.html'),
                (Join-Path $projectRoot 'frontend\vite.config.ts'),
                (Join-Path $projectRoot 'frontend\package.json'),
                (Join-Path $projectRoot 'frontend\tsconfig.json')
            ) -ErrorAction SilentlyContinue
        ) | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        if ($srcNewest -and $srcNewest.LastWriteTimeUtc -gt $distTime) {
            $needsBuild = $true
        }
    }
    if ($needsBuild) {
        Write-Host 'Building frontend production bundle (frontend/dist)...'
        Push-Location (Join-Path $projectRoot 'frontend')
        try {
            & $rt.Node './node_modules/typescript/bin/tsc' -b
            if ($LASTEXITCODE -ne 0) { throw 'Frontend typecheck failed.' }
            & $rt.Node './node_modules/vite/bin/vite.js' build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend Vite build failed.' }
        } finally { Pop-Location }
    }

    # F.4 Start HTTPS front server (Vite preview on 0.0.0.0:$Port)
    $env:VITE_HTTPS_KEY = $keyFile
    $env:VITE_HTTPS_CERT = $certFile
    $env:VITE_BACKEND_URL = "http://127.0.0.1:$BackendPort"
    if (Test-Path -LiteralPath $rootCaFile) { $env:LAN_ROOT_CA = $rootCaFile } else { Remove-Item Env:LAN_ROOT_CA -ErrorAction SilentlyContinue }
    $viteEntry = Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js'
    Write-Host "Starting HTTPS front server on 0.0.0.0:$Port..."
    $frontendProc = Start-Process -FilePath $rt.Node `
        -ArgumentList @("`"$viteEntry`"", 'preview', '--host', '0.0.0.0', '--port', "$Port", '--strictPort') `
        -WorkingDirectory (Join-Path $projectRoot 'frontend') -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $fOut -RedirectStandardError $fErr

    # F.5 Wait for front server + self-test https://<ip>:<port>/api/health and /api/match
    $selfTestPy = @"
import json, sys, time, httpx
base = sys.argv[1]
deadline = time.time() + 30.0
last_err = None
while time.time() < deadline:
    try:
        with httpx.Client(verify=False, timeout=5.0) as c:
            h = c.get(f'{base}/api/health')
            m = c.post(f'{base}/api/match', json={'payload': 'CMA-101358'})
            r = c.get(f'{base}/')
            if h.status_code == 200 and m.status_code == 200 and r.status_code == 200:
                hd = h.json()
                md = m.json()
                if md.get('artifact_id') == 'CMA-101358':
                    print(json.dumps({
                        'health': hd,
                        'match': md,
                        'x_content_type_options': r.headers.get('x-content-type-options'),
                        'csp_present': bool(r.headers.get('content-security-policy')),
                    }))
                    sys.exit(0)
    except Exception as exc:
        last_err = f'{type(exc).__name__}: {exc}'
    time.sleep(0.5)
print(last_err or 'Self-test timed out', file=sys.stderr)
sys.exit(1)
"@
    $selfTestOut = & $rt.Python -c $selfTestPy $publicOrigin
    if ($LASTEXITCODE -ne 0) {
        throw "Self-test against $publicOrigin failed. Inspect $fErr and $bErr"
    }
    $selfTest = $selfTestOut | ConvertFrom-Json

    Save-PidState -ProjectRoot $projectRoot -State @{
        mode = 'lan'
        backend_pid = $backendProc.Id
        frontend_pid = $frontendProc.Id
        backend_port = $BackendPort
        frontend_port = $Port
        host_ip = $lanIp
        origin = $publicOrigin
        started_at = (Get-Date).ToString('o')
    }

    if ($Autostart) {
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -NonInteractive" -WorkingDirectory $projectRoot
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $settingsTask = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settingsTask -Description 'Start Museum Artifact Guide LAN HTTPS server on login' -Force | Out-Null
        Write-Host "Registered autostart Scheduled Task '$taskName' (AtLogOn for $env:USERNAME)."
    }

    # Print Banner + Terminal QR + Phone Guide + Security Warning + Troubleshooting
    $prevEncoding = [Console]::OutputEncoding
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $qrAscii = (& $rt.Python -m backend.app.lan qr $publicOrigin) -join "`n"
    Write-Host ''
    Write-Host '========================================================================'
    Write-Host '  MUSEUM ARTIFACT GUIDE - LAN HTTPS SERVER'
    Write-Host '========================================================================'
    Write-Host "  Phone / LAN URL : $publicOrigin/"
    Write-Host "  Local PC URL    : https://localhost:$Port/"
    Write-Host "  Root CA Download: $publicOrigin/rootCA.pem"
    Write-Host "  Backend / Ollama: 127.0.0.1:$BackendPort / 127.0.0.1:11434 (local-only)"
    Write-Host "  Self-test       : /api/health OK (artifacts=$($selfTest.health.artifacts), llm=$($selfTest.health.llm_state)), /api/match OK"
    Write-Host ''
    Write-Host '  Scan this QR with your phone camera to open the guide:'
    Write-Host $qrAscii
    Write-Host ''
    Write-Host '  PHONE ACCESS INSTRUCTIONS:'
    Write-Host '   1. Connect phone to the same Wi-Fi network as this PC.'
    Write-Host "   2. Open $publicOrigin/ (or scan the QR above)."
    Write-Host '   3. Accept the browser certificate warning (Advanced -> Proceed),'
    Write-Host "      OR install the Root CA from $publicOrigin/rootCA.pem"
    Write-Host '      (iOS: Settings -> General -> VPN & Device Management -> Trust;'
    Write-Host '       Android: Settings -> Security -> Install CA certificate).'
    Write-Host '   4. Fallback: if the phone blocks live camera access, ScanPage''s'
    Write-Host '      Upload a QR image and Paste QR options still work.'
    Write-Host ''
    Write-Host '  SECURITY NOTICE (OPEN / SHARED WI-FI):'
    Write-Host "   - Uploads enabled=$uploadEnabled; role checks restrict guests when staff sign-in is active."
    Write-Host '   - Diagnostic endpoints remain localhost-only.'
    Write-Host '   - Rate limits (120 req/min) and bounded LLM gate (2 active / 8 queued) active.'
    Write-Host '   - Some public/corporate Wi-Fi networks enable AP/client isolation which'
    Write-Host '     blocks device-to-device traffic.'
    Write-Host ''
    Write-Host '  QUICK TROUBLESHOOTING IF PHONE CANNOT CONNECT:'
    Write-Host '   - Verify phone and PC are on the exact same Wi-Fi SSID (not Guest/Mobile data).'
    Write-Host "   - Check firewall rule '$fwRuleName' allows TCP $Port on Private+Public."
    Write-Host '   - Turn off VPN / Warp / Tailscale if it intercepts LAN traffic.'
    Write-Host '   - If DHCP changed this PC''s IP, stop and rerun .\scripts\serve_lan.ps1.'
    Write-Host '   - Run .\scripts\doctor.ps1 to audit LAN IP, cert, firewall, QR URLs & health.'
    Write-Host '========================================================================'
    Write-Host 'READY'
    [Console]::OutputEncoding = $prevEncoding

    if ($Open) { Start-Process "$publicOrigin/" | Out-Null }

    if ($Background) {
        $keepRunning = $true
        Write-Host "Running in background (logs in logs\). Stop with: .\scripts\serve_lan.ps1 -Stop"
        exit 0
    }

    Write-Host 'Press Ctrl+C to stop (or run .\scripts\serve_lan.ps1 -Stop from another terminal).'
    while ($true) {
        Start-Sleep -Seconds 2
        if ($backendProc.HasExited) { throw "Backend exited unexpectedly. Inspect $bErr" }
        if ($frontendProc.HasExited) { throw "Frontend exited unexpectedly. Inspect $fErr" }
    }
} finally {
    if (-not $keepRunning) {
        if ($frontendProc -and -not $frontendProc.HasExited) { Stop-ProcessTreeSafe -TargetPid $frontendProc.Id }
        if ($backendProc -and -not $backendProc.HasExited) { Stop-ProcessTreeSafe -TargetPid $backendProc.Id }
        Remove-PidState -ProjectRoot $projectRoot
    }
}
