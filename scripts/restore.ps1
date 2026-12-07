[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$BackupZip,
  [switch]$SkipDoctor
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

$root = Split-Path -Parent $PSScriptRoot
$zipFull = if ([System.IO.Path]::IsPathRooted($BackupZip)) { $BackupZip } else { Join-Path $root $BackupZip }
if (-not (Test-Path -LiteralPath $zipFull)) {
  throw "Backup archive not found: $zipFull"
}

$pidsFile = Join-Path $root "logs\pids.json"
if (Test-Path -LiteralPath $pidsFile) {
  try {
    $pids = Get-Content -LiteralPath $pidsFile -Raw | ConvertFrom-Json
    foreach ($k in @("backend_pid", "frontend_pid")) {
      $p = $pids.$k
      if ($p -and (Get-Process -Id $p -ErrorAction SilentlyContinue)) {
        throw "App is currently running ($k=$p). Run scripts/stop.ps1 before restoring data/."
      }
    }
  } catch {
    if ($_.Exception.Message -like "*App is currently running*") { throw }
  }
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$dataDir = Join-Path $root "data"
$stageDir = Join-Path $root "data.restore-$stamp"
$prevDir = Join-Path $root "data.pre-restore-$stamp"

if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

try {
  Expand-Archive -LiteralPath $zipFull -DestinationPath $stageDir -Force
  if (-not (Test-Path -LiteralPath (Join-Path $stageDir "museum.db")) -or -not (Test-Path -LiteralPath (Join-Path $stageDir "vectors"))) {
    throw "Invalid backup archive: missing museum.db or vectors/ directory."
  }

  # Preserve existing runtime caches, traces, and model directories not in archive
  if (Test-Path -LiteralPath $dataDir) {
    Get-ChildItem -LiteralPath $dataDir | ForEach-Object {
      $dst = Join-Path $stageDir $_.Name
      if (-not (Test-Path -LiteralPath $dst)) {
        Copy-Item -LiteralPath $_.FullName -Destination $dst -Recurse -Force
      }
    }
    Move-Item -LiteralPath $dataDir -Destination $prevDir
  }
  Move-Item -LiteralPath $stageDir -Destination $dataDir
  # Backups normalize custom UPLOAD_DIR contents to uploads/ in the archive.
  $rt = Get-ProjectRuntime -ProjectRoot $root
  if (-not $rt.Python) { throw 'Python runtime not found.' }
  if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }
  & $rt.Python (Join-Path $PSScriptRoot 'backup_data.py') (Join-Path $dataDir 'uploads') --restore-uploads
  if ($LASTEXITCODE -ne 0) { throw 'Could not restore the configured upload directory.' }
  Write-Host "Restored data/ from $zipFull (previous data saved to $prevDir)."
} catch {
  if ((-not (Test-Path -LiteralPath $dataDir)) -and (Test-Path -LiteralPath $prevDir)) {
    Move-Item -LiteralPath $prevDir -Destination $dataDir
  }
  if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
  throw
}

if (-not $SkipDoctor) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "doctor.ps1")
  if ($LASTEXITCODE -ne 0) {
    throw "Restored data failed scripts/doctor.ps1 verification (exit=$LASTEXITCODE)."
  }
}
