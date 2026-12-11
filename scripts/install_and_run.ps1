param([int]$HostPort = 8000, [string]$ProjectName = 'museum_guide')
$ErrorActionPreference = 'Stop'
$bundle = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $bundle
$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) { $candidate = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'; if (Test-Path $candidate) { $docker = Get-Item $candidate } }
if (-not $docker) { throw 'Install Docker Desktop: winget install -e --id Docker.DockerDesktop; restart Windows and open Docker Desktop.' }
$dockerExe = $docker.Source
if (-not $dockerExe) { $dockerExe = $docker.FullName }
$info = & $dockerExe info --format '{{.OSType}} {{.Architecture}} {{.MemTotal}}' 2>$null
if ($LASTEXITCODE -ne 0 -or -not $info) { throw 'Open Docker Desktop and wait for Linux containers to start.' }
$parts = $info -split ' '
if ($parts[0] -ne 'linux' -or $parts[1] -notin @('x86_64','amd64')) { throw 'This bundle requires a Linux/amd64 Docker engine.' }
if ([int64]$parts[2] -lt 6GB) { throw 'Give Docker at least 6 GB: put [wsl2] then memory=8GB and swap=4GB in %USERPROFILE%\.wslconfig, run wsl --shutdown, and restart Docker Desktop.' }
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
function New-HexSecret { $bytes = New-Object byte[] 32; $rng.GetBytes($bytes); return [BitConverter]::ToString($bytes).Replace('-','').ToLowerInvariant() }
foreach ($line in Get-Content SHA256SUMS.txt) {
  if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw 'Invalid checksum list.' }
  $path = Join-Path $bundle ($Matches[2].Replace('/','\'))
  if (-not (Test-Path -LiteralPath $path)) { throw "Bundle file missing: $($Matches[2])" }
  if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Matches[1]) { throw "Checksum failed: $($Matches[2])" }
}
if (-not (Test-Path .env.docker)) {
  $lines = Get-Content .env.docker.example | Where-Object { $_ -notmatch '^\s*#' }
  $lines = $lines | ForEach-Object { if ($_ -match '^HOST_PORT=') { "HOST_PORT=$HostPort" } elseif ($_ -match '^(MYSQL_ROOT_PASSWORD|MYSQL_PASSWORD|MYSQL_READONLY_PASSWORD|MYSQL_SESSION_SALT)=') { ($_.Split('=')[0] + '=' + (New-HexSecret)) } else { $_ } }
  [System.IO.File]::WriteAllLines((Join-Path $bundle '.env.docker'), [string[]]$lines)
}
if (-not (& $dockerExe image inspect museum-guide-app:local 2>$null)) {
  & $dockerExe load --input images.tar | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'Docker image load failed.' }
}
& $dockerExe compose --env-file .env.docker -p $ProjectName up -d --pull never
if ($LASTEXITCODE -ne 0) { throw 'The stack did not start. Check docker compose logs.' }
$ready = $false
for ($i=0; $i -lt 120; $i++) {
  Start-Sleep -Seconds 5
  $appId = & $dockerExe compose --env-file .env.docker -p $ProjectName ps -q app
  if ($appId) { $health = & $dockerExe inspect --format '{{.State.Health.Status}}' $appId; if ($health -eq 'healthy') { $ready = $true; break } }
}
if (-not $ready) { throw 'App did not become healthy within 10 minutes. Check docker compose logs app.' }
& $dockerExe compose --env-file .env.docker -p $ProjectName --profile init run --rm readonly_init | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Dashboard read-only account setup failed.' }
$setup = '{"username":"manager","password":"' + (New-HexSecret) + '"}'
$bootstrapCommand = "import sys,json,httpx; r=httpx.post('http://127.0.0.1:8000/api/auth/bootstrap',json=json.load(sys.stdin),timeout=15); sys.exit(0 if r.status_code==200 else 1)"
$setup | & $dockerExe compose --env-file .env.docker -p $ProjectName exec -T app python -c $bootstrapCommand 2>$null
if ($LASTEXITCODE -eq 0) {
  $password = ($setup | ConvertFrom-Json).password
  $password | & $dockerExe compose --env-file .env.docker -p $ProjectName exec -T app sh -c 'umask 077; cat > /state/manager-password.txt'
  Write-Host "Manager username: manager`nManager password (save this now): $password"
}
$portLine = Get-Content .env.docker | Where-Object { $_ -match '^HOST_PORT=' } | Select-Object -First 1
$url = 'http://localhost:' + ($portLine -split '=')[1] + '/'
Start-Process $url
Write-Host "Museum Guide: $url"
