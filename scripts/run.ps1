param([Parameter(Mandatory=$true)][ValidateSet('ingest','backend','frontend')][string]$Action)
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
if ($Action -eq 'frontend') {
    if (-not (Test-Path 'frontend/node_modules/vite/bin/vite.js')) { throw 'Run npm install inside frontend first.' }
    $node = (Get-Command node -ErrorAction SilentlyContinue).Source
    if (-not $node) { throw 'Install Node.js before running the frontend.' }
    Set-Location frontend
    & $node node_modules/vite/bin/vite.js --host 0.0.0.0
    exit $LASTEXITCODE
}
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path $python)) {
    $nodeCommand = Get-Command node -ErrorAction SilentlyContinue
    $runtime = if ($nodeCommand) { Join-Path (Split-Path (Split-Path (Split-Path $nodeCommand.Source -Parent) -Parent) -Parent) 'python\python.exe' } else { '' }
    if (-not (Test-Path $runtime) -or -not (Test-Path 'vendor')) { throw 'Create .venv and install requirements.txt first.' }
    $python = $runtime
    $env:PYTHONPATH = (Join-Path $projectRoot 'vendor') + [IO.Path]::PathSeparator + $projectRoot
}
if ($Action -eq 'ingest') { & $python -m ingest }
else { & $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 }
exit $LASTEXITCODE
