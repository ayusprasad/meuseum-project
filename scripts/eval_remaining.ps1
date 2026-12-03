param([switch]$Resume)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$python=Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path $python)) {
    $python='C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1201-1055-0_26.1201.1055.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
    if (-not (Test-Path $python)) { throw 'Create a project virtual environment first.' }
    $env:PYTHONPATH=(Join-Path $root 'vendor')+[IO.Path]::PathSeparator+$root
}
$env:PYTHONIOENCODING='utf-8'
& $python scripts/eval.py --split heldout --resume
if ($LASTEXITCODE -ne 0) { throw 'Held-out evaluation failed; checkpoint is preserved.' }
& $python scripts/eval.py --split calibration --resume
if ($LASTEXITCODE -ne 0) { throw 'Calibration evaluation failed; checkpoint is preserved.' }
