param([int]$BackendPort = 8000, [int]$FrontendPort = 5173)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$fails = 0
$warns = 0
function Report {
    param([string]$Status, [string]$Name, [string]$Detail, [string]$Fix = '')
    if ($Status -eq 'FAIL') { $script:fails++ }
    elseif ($Status -eq 'WARN') { $script:warns++ }
    $line = "[$Status] $($Name): $Detail"
    if ($Fix -and $Status -ne 'PASS') { $line += " | Fix: $Fix" }
    Write-Host $line
}

$rt = Get-ProjectRuntime -ProjectRoot $projectRoot
if ($rt.Python) {
    $pyVer = (& $rt.Python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')")
    Report 'PASS' 'python' "Python $pyVer ($($rt.Python))"
} else {
    Report 'FAIL' 'python' 'Python >= 3.11 not found' 'Install Python 3.12 and run: py -3.12 -m venv .venv'
}
if ($rt.Node) {
    $nv = (& $rt.Node -v)
    Report 'PASS' 'node' "Node $nv"
} else {
    Report 'FAIL' 'node' 'Node.js >= 18 not found' 'Install Node.js LTS from https://nodejs.org'
}
if (Test-Path -LiteralPath 'frontend\node_modules\vite\bin\vite.js') {
    Report 'PASS' 'frontend_deps' 'frontend/node_modules installed'
} else {
    Report 'FAIL' 'frontend_deps' 'frontend/node_modules missing' 'Set-Location frontend; npm install'
}

# Host checks: execution policy, power plan, battery, disk, RAM, ports
$userPol = Get-ExecutionPolicy -Scope CurrentUser -ErrorAction SilentlyContinue
if ($userPol -in @('Restricted', 'Undefined')) {
    Report 'WARN' 'execution_policy' "CurrentUser policy is $userPol" 'Set-ExecutionPolicy -Scope CurrentUser RemoteSigned'
} else {
    Report 'PASS' 'execution_policy' "CurrentUser policy is $userPol"
}

$powerOut = (& powercfg /getactivescheme 2>$null) -join ' '
if ($powerOut -match 'High performance|Ultimate Performance') {
    Report 'PASS' 'power_plan' 'High performance active'
} else {
    Report 'WARN' 'power_plan' "Active scheme is not High performance ($($powerOut.Trim()))" 'powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a3c635c'
}

$battery = Get-CimSafe 'Win32_Battery' | Select-Object -First 1
if ($battery -and $battery.BatteryStatus -eq 1) {
    Report 'WARN' 'ac_power' "Running on battery ($($battery.EstimatedChargeRemaining)%)" 'Plug in AC power adapter'
} else {
    Report 'PASS' 'ac_power' 'AC power connected or desktop'
}

$driveLetter = (Get-Item -LiteralPath $projectRoot).PSDrive.Name
$freeBytes = try { [System.IO.DriveInfo]::new("$driveLetter`:\").AvailableFreeSpace } catch { $null }
if ($null -ne $freeBytes) {
    $gb = [math]::Round($freeBytes / 1GB, 2)
    if ($freeBytes -lt 500MB) { Report 'FAIL' 'disk_space' "$gb GB free (<500 MB)" 'Free at least 500 MB on drive' }
    elseif ($freeBytes -lt 2GB) { Report 'WARN' 'disk_space' "$gb GB free (<2 GB)" 'Free disk space for logs and caches' }
    else { Report 'PASS' 'disk_space' "$gb GB free" }
} else {
    Report 'WARN' 'disk_space' 'Free space could not be measured'
}

$os = Get-CimSafe 'Win32_OperatingSystem' | Select-Object -First 1
if ($os) {
    $mb = [math]::Round($os.FreePhysicalMemory / 1024, 0)
    if ($os.FreePhysicalMemory -lt 1500000) { Report 'WARN' 'free_ram' "$mb MB free (<1500 MB)" 'Close heavy background apps for local LLM inference' }
    else { Report 'PASS' 'free_ram' "$mb MB free" }
}

foreach ($port in @($BackendPort, $FrontendPort)) {
    $owner = Get-PortOwner -Port $port
    if ($owner) {
        if ($owner.IsThisApp) { Report 'PASS' "port_$port" "Listening by this app ($($owner.Name), PID $($owner.Pid))" }
        else { Report 'WARN' "port_$port" "In use by $($owner.Name) (PID $($owner.Pid))" "Stop PID $($owner.Pid) or use -Port / -BackendPort" }
    } else {
        Report 'PASS' "port_$port" 'Available'
    }
}

if ($rt.Python) {
    if ($rt.PythonPath) { $env:PYTHONPATH = $rt.PythonPath }
    $env:DOCTOR_BACKEND_PORT = [string]$BackendPort
    $jsonOut = & $rt.Python (Join-Path $PSScriptRoot 'doctor_check.py')
    if ($LASTEXITCODE -ne 0) {
        Report 'FAIL' 'python_checks' 'doctor_check.py failed to execute' 'Check Python dependencies and data/museum.db'
    } else {
        $items = $jsonOut | ConvertFrom-Json
        foreach ($item in $items) {
            Report $item.status $item.name $item.detail $item.fix
        }
    }
}

Write-Host "`nSummary: $fails FAIL, $warns WARN"
if ($fails -gt 0) { exit 1 }
exit 0
