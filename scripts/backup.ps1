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

New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
try {
  $dbSrc = Join-Path $dataDir "museum.db"
  $dbDst = Join-Path $stageDir "museum.db"
  if (Test-Path -LiteralPath $dbSrc) {
    & $py -c "import sqlite3, sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $dbSrc $dbDst
    if ($LASTEXITCODE -ne 0) { throw "SQLite online backup failed" }
  }

  $items = @("vectors", "images", "qrs", "qr_overrides.json", "scorer_calibration.json", "web_quota.json", "Modelfile", "eval_dataset.jsonl", "web_eval_dataset.jsonl")
  if ($IncludeModels) {
    $items += @("models", "tokenizers", "ov_model")
  }
  foreach ($item in $items) {
    $src = Join-Path $dataDir $item
    if (Test-Path -LiteralPath $src) {
      Copy-Item -LiteralPath $src -Destination (Join-Path $stageDir $item) -Recurse -Force
    }
  }

  if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
  Compress-Archive -Path (Join-Path $stageDir "*") -DestinationPath $zipPath -CompressionLevel Optimal
  Write-Host "Backup created: $zipPath"
} finally {
  if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
}
