[CmdletBinding()]
param(
  [string]$OutDir = "backups",
  [switch]$IncludeModels
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

$root = Split-Path -Parent $PSScriptRoot
$dataDir = Join-Path $root "data"
if (-not (Test-Path -LiteralPath $dataDir)) {
  throw "data/ directory does not exist at $dataDir"
}

$destDir = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $root $OutDir }
New-Item -ItemType Directory -Path $destDir -Force | Out-Null

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$stageDir = Join-Path $destDir "stage-$stamp"
$zipPath = Join-Path $destDir "museum-data-$stamp.zip"
$rt = Get-ProjectRuntime -ProjectRoot $root
$py = $rt.Python
if (-not $py) { throw "Python runtime not found." }
if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }

New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
try {
  $backupArgs = @((Join-Path $PSScriptRoot 'backup_data.py'), $stageDir)
  if ($IncludeModels) { $backupArgs += '--include-models' }
  & $py @backupArgs
  if ($LASTEXITCODE -ne 0) { throw 'Consistent data backup failed' }

  if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
  Compress-Archive -Path (Join-Path $stageDir "*") -DestinationPath $zipPath -CompressionLevel Optimal
  Write-Host "Backup created: $zipPath"
} finally {
  if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
}
