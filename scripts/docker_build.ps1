param([string]$Version = 'local', [int]$HostPort = 8000, [switch]$ExportExistingImages)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) { $candidate = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'; if (Test-Path $candidate) { $docker = Get-Item $candidate } }
if (-not $docker) { throw 'Docker CLI is unavailable. Open Docker Desktop on the PC, then run this script from a normal PowerShell terminal.' }
$dockerExe = $docker.Source
if (-not $dockerExe) { $dockerExe = $docker.FullName }
$info = & $dockerExe info --format '{{.OSType}} {{.Architecture}} {{.MemTotal}}' 2>$null
if ($LASTEXITCODE -ne 0 -or -not $info) { throw 'Docker Desktop is not running. Start it and switch to Linux containers.' }
$script:DockerExitCode = 0
function Invoke-DockerCommand {
  param([string[]]$Arguments)
  $previousErrorActionPreference = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    & $dockerExe @Arguments
    $script:DockerExitCode = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $previousErrorActionPreference
  }
}
$parts = $info -split ' '
if ($parts[0] -ne 'linux' -or $parts[1] -notin @('x86_64','amd64')) { throw 'This bundle requires Docker Linux/amd64.' }
$memory = [int64]$parts[2]
if ($memory -lt 6GB -and -not $ExportExistingImages) { Write-Warning 'Docker memory is below 6 GB. Set %USERPROFILE%\.wslconfig to [wsl2] memory=8GB swap=4GB, then run wsl --shutdown and restart Docker Desktop.' }
if ((Get-PSDrive C).Free -lt 30GB) { throw 'Less than 30 GB free on C:. Free disk space before building.' }
if ($ExportExistingImages) {
  Write-Host 'Exporting existing Docker images; skipping build and local container startup.'
  foreach ($image in @('museum-guide-app:local', 'museum-guide-ollama:local', 'mysql:8.4.7', 'caddy:2.10.2', 'alpine:3.22')) {
    Invoke-DockerCommand -Arguments @('image', 'inspect', $image) *> $null
    if ($script:DockerExitCode -ne 0) { throw "Required image is missing: $image. Run the normal build first." }
  }
} else {
  $py = if (Test-Path '.venv\Scripts\python.exe') { '.\.venv\Scripts\python.exe' } else { 'py' }
  & $py scripts/docker_prepare.py
  if ($LASTEXITCODE -ne 0) { throw 'Content snapshot failed.' }
  New-Item -ItemType Directory -Force docker/ollama_models | Out-Null
  & $py scripts/export_ollama_model.py
  if ($LASTEXITCODE -ne 0) { throw 'Ollama model export failed.' }
  if (-not (Test-Path '.env.docker')) {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    function New-HexSecret { $bytes = New-Object byte[] 32; $rng.GetBytes($bytes); return [BitConverter]::ToString($bytes).Replace('-','').ToLowerInvariant() }
    $lines = Get-Content .env.docker.example | Where-Object { $_ -notmatch '^\s*#' }
    $lines = $lines | ForEach-Object { if ($_ -match '^HOST_PORT=') { "HOST_PORT=$HostPort" } elseif ($_ -match '^(MYSQL_ROOT_PASSWORD|MYSQL_PASSWORD|MYSQL_READONLY_PASSWORD|MYSQL_SESSION_SALT)=') { ($_.Split('=')[0] + '=' + (New-HexSecret)) } else { $_ } }
    [System.IO.File]::WriteAllLines((Join-Path $root '.env.docker'), [string[]]$lines)
  }
  $logDir = Join-Path $root 'logs'; New-Item -ItemType Directory -Force $logDir | Out-Null
  $log = Join-Path $logDir 'docker_build.log'
  $env:GIT_COMMIT = (git rev-parse HEAD).Trim()
  $env:BUILD_DATE = (Get-Date).ToUniversalTime().ToString('o')
  Invoke-DockerCommand -Arguments @('compose', '--env-file', '.env.docker', '--progress', 'plain', 'build') *> $log
  if ($script:DockerExitCode -ne 0) { Get-Content $log -Tail 40; throw 'Docker image build failed.' }
  Invoke-DockerCommand -Arguments @('pull', 'mysql:8.4.7') | Out-Null
  if ($script:DockerExitCode -ne 0) { throw 'MySQL image pull failed.' }
  Invoke-DockerCommand -Arguments @('pull', 'caddy:2.10.2') | Out-Null
  if ($script:DockerExitCode -ne 0) { throw 'HTTPS proxy image pull failed.' }
  Invoke-DockerCommand -Arguments @('pull', 'alpine:3.22') | Out-Null
  if ($script:DockerExitCode -ne 0) { throw 'Backup helper image pull failed.' }
  Invoke-DockerCommand -Arguments @('compose', '--env-file', '.env.docker', 'up', '-d', '--pull', 'never')
  if ($script:DockerExitCode -ne 0) { throw 'Docker stack did not start.' }
  Invoke-DockerCommand -Arguments @('compose', '--env-file', '.env.docker', '--profile', 'init', 'run', '--rm', 'readonly_init')
  if ($script:DockerExitCode -ne 0) { throw 'Read-only dashboard account provisioning failed.' }
}
$bundleName = 'MuseumGuide_Docker_' + $Version
$bundle = Join-Path $root ('dist\' + $bundleName)
if (Test-Path $bundle) { throw "Bundle already exists; choose a new -Version: $bundle" }
New-Item -ItemType Directory -Force $bundle | Out-Null
Invoke-DockerCommand -Arguments @('save', '--output', (Join-Path $bundle 'images.tar'), 'museum-guide-app:local', 'museum-guide-ollama:local', 'mysql:8.4.7', 'caddy:2.10.2', 'alpine:3.22')
if ($script:DockerExitCode -ne 0) { throw 'Docker save failed.' }
Copy-Item compose.yaml,.env.docker.example,.dockerignore,.gitattributes -Destination $bundle
Copy-Item compose.https.yaml,compose.gpu.yaml -Destination $bundle
New-Item -ItemType Directory -Force (Join-Path $bundle 'docker') | Out-Null
Copy-Item docker/app.Dockerfile,docker/ollama.Dockerfile,docker/app-entrypoint.sh,docker/readonly-init.sh,docker/verify-content.py,docker/Caddyfile -Destination (Join-Path $bundle 'docker')
New-Item -ItemType Directory -Force (Join-Path $bundle 'scripts') | Out-Null
Copy-Item scripts/install_and_run.ps1 -Destination (Join-Path $bundle 'scripts')
Copy-Item docker/build-content/BUILD_MANIFEST.json -Destination $bundle
@('INSTALL_AND_RUN','STOP','BACKUP','RESTORE','RESET') | ForEach-Object { Copy-Item ("docker\bundle\$_.bat") -Destination $bundle }
Copy-Item docker/bundle/README_FIRST.txt -Destination $bundle
$hashLines = Get-ChildItem $bundle -File -Recurse | Where-Object Name -ne 'SHA256SUMS.txt' | ForEach-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() + '  ' + $_.FullName.Substring($bundle.Length + 1).Replace('\','/') }
[System.IO.File]::WriteAllLines((Join-Path $bundle 'SHA256SUMS.txt'), [string[]]$hashLines)
$desktop = 'C:\Users\ayush\Desktop\MuseumGuide_Docker_Bundle'
if (Test-Path $desktop) { throw "Desktop bundle already exists; move it aside before copying: $desktop" }
Copy-Item $bundle -Destination $desktop -Recurse
[System.IO.File]::WriteAllText((Join-Path $root 'dist\LAST_BUILD.txt'), $desktop)
Write-Host "`n========================================`nBUNDLE: $desktop`n========================================"
