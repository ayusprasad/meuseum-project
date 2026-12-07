param([switch]$StopOllama)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'common.ps1')

$stopped = @()
$pidState = Read-PidState -ProjectRoot $projectRoot
if ($pidState) {
    foreach ($field in @('backend_pid', 'frontend_pid', 'prod_pid')) {
        $p = $pidState.$field
        if ($p -and [int]$p -gt 0) {
            $proc = Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue
            if ($proc) {
                $ownedPorts = @(Get-NetTCPConnection -OwningProcess ([int]$p) -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort)
                $expectedPort = if ($field -eq 'frontend_pid') { $pidState.frontend_port } else { $pidState.backend_port }
                if ($expectedPort -and $ownedPorts -contains $expectedPort) {
                    Stop-ProcessTreeSafe -TargetPid ([int]$p)
                    $stopped += "$field ($p)"
                }
            }
        }
    }
    Remove-PidState -ProjectRoot $projectRoot
}

# Also catch any lingering backend/frontend processes belonging strictly to THIS workspace
$escapedRoot = [Regex]::Escape($projectRoot)
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='node.exe'" -ErrorAction SilentlyContinue
foreach ($p in $procs) {
    $cmd = [string]$p.CommandLine
    $isBackend = ($cmd -like '*uvicorn*backend.app.main*')
    $isFrontend = ($cmd -like '*vite.js*' -and ($p.ExecutablePath -ne $null))
    if ($isBackend -or $isFrontend) {
        # Confirm it is using this project's ports or directory
        $ports = Get-NetTCPConnection -OwningProcess $p.ProcessId -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort
        $trackedPort = $pidState -and (($ports -contains $pidState.backend_port) -or ($ports -contains $pidState.frontend_port))
        if ($trackedPort -or ($cmd -match $escapedRoot)) {
            Stop-ProcessTreeSafe -TargetPid ([int]$p.ProcessId)
            $stopped += "$($p.Name) ($($p.ProcessId))"
        }
    }
}

if ($StopOllama) {
    Get-Process ollama* -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        $stopped += "$($_.ProcessName) ($($_.Id))"
    }
}

if ($stopped.Count -eq 0) {
    Write-Host 'No running Museum Artifact Guide backend/frontend processes found.'
} else {
    Write-Host "Stopped: $($stopped -join ', ')"
}
