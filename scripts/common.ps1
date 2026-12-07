# Shared operational helpers for Museum Artifact Guide scripts.

function Get-CimSafe {
    param([string]$ClassName, [string]$Filter = '')
    try {
        if ($Filter) { return @(Get-CimInstance -ClassName $ClassName -Filter $Filter -ErrorAction Stop) }
        return @(Get-CimInstance -ClassName $ClassName -ErrorAction Stop)
    } catch { return @() }
}

function Get-AppxSafe {
    param([string]$Name)
    try { return @(Get-AppxPackage $Name -ErrorAction Stop) } catch { return @() }
}

function Initialize-LogDirectory {
    param([string]$ProjectRoot)
    $logDir = Join-Path $ProjectRoot 'logs'
    if (-not (Test-Path -LiteralPath $logDir)) {
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    }
    return $logDir
}

function Rotate-LogFile {
    param([string]$Path, [int64]$MaxBytes = 5242880)
    if (Test-Path -LiteralPath $Path) {
        $len = (Get-Item -LiteralPath $Path).Length
        if ($len -ge $MaxBytes) {
            $rot2 = "$Path.2"
            $rot1 = "$Path.1"
            if (Test-Path -LiteralPath $rot2) { Remove-Item -LiteralPath $rot2 -Force -ErrorAction SilentlyContinue }
            if (Test-Path -LiteralPath $rot1) { Move-Item -LiteralPath $rot1 -Destination $rot2 -Force -ErrorAction SilentlyContinue }
            Move-Item -LiteralPath $Path -Destination $rot1 -Force -ErrorAction SilentlyContinue
        }
    }
}

function Read-EnvMap {
    param([string]$EnvPath)
    $map = @{}
    if (-not (Test-Path -LiteralPath $EnvPath)) { return $map }
    Get-Content -LiteralPath $EnvPath -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            $map[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
        }
    }
    return $map
}

function Get-ProjectRuntime {
    param([string]$ProjectRoot)
    $python = $null
    $pythonPathExtra = $null
    $venvPy = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPy) {
        $python = $venvPy
    } else {
        # Check running workspace/Codex runtime or py launcher 3.12/3.11 + vendor
        $pyCandidates = @()
        if ($env:MUSEUM_PYTHON -and (Test-Path -LiteralPath $env:MUSEUM_PYTHON)) { $pyCandidates += $env:MUSEUM_PYTHON }
        $runningPy = Get-CimSafe 'Win32_Process' "Name='python.exe'" | Where-Object { $_.ExecutablePath -like '*OpenAI.CodexPrimaryRuntime*' } | Select-Object -First 1
        if ($runningPy -and $runningPy.ExecutablePath) { $pyCandidates += $runningPy.ExecutablePath }
        $wa = Get-AppxSafe 'OpenAI.CodexPrimaryRuntime*' | Sort-Object Version -Descending | Select-Object -First 1
        if ($wa -and $wa.InstallLocation) {
            $rtPy = Join-Path $wa.InstallLocation 'dependencies\python\python.exe'
            if (Test-Path -LiteralPath $rtPy) { $pyCandidates += $rtPy }
        }
        $runningNode = Get-CimSafe 'Win32_Process' "Name='node.exe'" | Where-Object { $_.ExecutablePath -like '*OpenAI.CodexPrimaryRuntime*' } | Select-Object -First 1
        if ($runningNode -and $runningNode.ExecutablePath) {
            $rtPy = Join-Path (Split-Path (Split-Path (Split-Path $runningNode.ExecutablePath))) 'python\python.exe'
            if (Test-Path -LiteralPath $rtPy) { $pyCandidates += $rtPy }
        }
        foreach ($ver in @('-3.12', '-3.11')) {
            try {
                $p = (& py $ver -c "import sys; print(sys.executable)" 2>$null)
                if ($p -and (Test-Path -LiteralPath $p)) { $pyCandidates += $p }
            } catch { }
        }
        $cmdPy = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($cmdPy) { $pyCandidates += $cmdPy }
        foreach ($cand in ($pyCandidates | Select-Object -Unique)) {
            if (Test-Path -LiteralPath $cand) {
                $verOut = & $cand -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
                if ($verOut -match '^(\d+)\.(\d+)$') {
                    $maj = [int]$Matches[1]; $min = [int]$Matches[2]
                    if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 11)) {
                        $python = $cand
                        $pathParts = @($ProjectRoot)
                        foreach ($sub in @('vendor', 'vendor_stt', 'vendor_web')) {
                            $candidate = Join-Path $ProjectRoot $sub
                            if (Test-Path -LiteralPath $candidate) { $pathParts += $candidate }
                        }
                        if ($env:PYTHONPATH) { $pathParts += $env:PYTHONPATH }
                        $pythonPathExtra = $pathParts -join [IO.Path]::PathSeparator
                        break
                    }
                }
            }
        }
    }

    $node = $null
    $nodeCandidates = @()
    $runningNode2 = Get-CimSafe 'Win32_Process' "Name='node.exe'" | Where-Object { $_.ExecutablePath -like '*OpenAI.CodexPrimaryRuntime*' } | Select-Object -First 1
    if ($runningNode2 -and $runningNode2.ExecutablePath) { $nodeCandidates += $runningNode2.ExecutablePath }
    if ($python -and $python -like '*OpenAI.CodexPrimaryRuntime*') {
        $rtNode = Join-Path (Split-Path (Split-Path $python)) 'node\bin\node.exe'
        if (Test-Path -LiteralPath $rtNode) { $nodeCandidates += $rtNode }
    }
    $cmdNode = (Get-Command node -ErrorAction SilentlyContinue).Source
    if ($cmdNode) { $nodeCandidates += $cmdNode }
    $waNodePkg = Get-AppxSafe 'OpenAI.CodexPrimaryRuntime*' | Sort-Object Version -Descending | Select-Object -First 1
    if ($waNodePkg -and $waNodePkg.InstallLocation) {
        $rtNode2 = Join-Path $waNodePkg.InstallLocation 'dependencies\node\bin\node.exe'
        if (Test-Path -LiteralPath $rtNode2) { $nodeCandidates += $rtNode2 }
    }
    foreach ($cand in ($nodeCandidates | Select-Object -Unique)) {
        if (Test-Path -LiteralPath $cand) {
            $nv = (& $cand -v 2>$null)
            if ($nv -match '^v(\d+)') {
                if ([int]$Matches[1] -ge 18) { $node = $cand; break }
            }
        }
    }

    return @{
        Python = $python
        PythonPath = $pythonPathExtra
        Node = $node
    }
}

function Get-PortOwner {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { return $null }
    $procId = [int]$conn.OwningProcess
    $cim = Get-CimSafe 'Win32_Process' "ProcessId=$procId" | Select-Object -First 1
    $cmd = if ($cim) { [string]$cim.CommandLine } else { '' }
    $name = if ($cim) { [string]$cim.Name } else { 'unknown' }
    $isThisApp = ($cmd -like '*backend.app.main*') -or ($cmd -like '*museum only dataset*vite*') -or ($cmd -like '*node_modules/vite/bin/vite.js*' -and $Port -eq 5173) -or ($cmd -like '*vite.js*--port*' -and $cmd -like '*node_modules*vite*')
    return @{
        Pid = $procId
        Name = $name
        CommandLine = $cmd
        IsThisApp = $isThisApp
    }
}

function Get-PidFilePath {
    param([string]$ProjectRoot)
    $logDir = Initialize-LogDirectory -ProjectRoot $ProjectRoot
    return (Join-Path $logDir 'pids.json')
}

function Save-PidState {
    param([string]$ProjectRoot, [hashtable]$State)
    $path = Get-PidFilePath -ProjectRoot $ProjectRoot
    [System.IO.File]::WriteAllText($path, ($State | ConvertTo-Json -Depth 3), [System.Text.UTF8Encoding]::new($false))
}

function Read-PidState {
    param([string]$ProjectRoot)
    $path = Get-PidFilePath -ProjectRoot $ProjectRoot
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}

function Remove-PidState {
    param([string]$ProjectRoot)
    $path = Get-PidFilePath -ProjectRoot $ProjectRoot
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
}

function Stop-ProcessTreeSafe {
    param([int]$TargetPid)
    if ($TargetPid -le 0) { return }
    $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
    if ($proc) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & taskkill.exe /PID $TargetPid /T /F 2>&1 | Out-Null
        } finally {
            $ErrorActionPreference = $prev
        }
    }
}

function Set-EnvValues {
    param([string]$EnvPath, [hashtable]$Updates)
    $lines = if (Test-Path -LiteralPath $EnvPath) {
        @(Get-Content -LiteralPath $EnvPath -Encoding UTF8)
    } else {
        @()
    }
    $remaining = [ordered]@{}
    foreach ($k in $Updates.Keys) { $remaining[$k] = [string]$Updates[$k] }
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=' -and $remaining.Contains($Matches[1])) {
            $key = $Matches[1]
            $out.Add("$key=$($remaining[$key])")
            $remaining.Remove($key)
        } else {
            $out.Add($line)
        }
    }
    foreach ($key in $remaining.Keys) {
        $out.Add("$key=$($remaining[$key])")
    }
    $content = ($out -join "`r`n") + "`r`n"
    [System.IO.File]::WriteAllText($EnvPath, $content, [System.Text.UTF8Encoding]::new($false))
}

function Test-IsAdministrator {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($id)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-OpenSslPath {
    $cmd = Get-Command openssl -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }
    foreach ($candidate in @(
        'C:\Program Files\Git\usr\bin\openssl.exe',
        'C:\Program Files (x86)\Git\usr\bin\openssl.exe',
        'C:\Program Files\OpenSSL-Win64\bin\openssl.exe'
    )) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

function Get-LanAdapterSnapshot {
    $adapters = @{}
    foreach ($a in @(Get-NetAdapter -ErrorAction SilentlyContinue)) {
        $adapters[[int]$a.ifIndex] = $a
    }
    $routesByIf = @{}
    foreach ($r in @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)) {
        $idx = [int]$r.InterfaceIndex
        if (-not $routesByIf.ContainsKey($idx) -or [int]$r.RouteMetric -lt [int]$routesByIf[$idx].RouteMetric) {
            $routesByIf[$idx] = $r
        }
    }
    $ifaceMetrics = @{}
    foreach ($ipIf in @(Get-NetIPInterface -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
        $ifaceMetrics[[int]$ipIf.InterfaceIndex] = [int]$ipIf.InterfaceMetric
    }
    $items = @()
    foreach ($addr in @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
        if ($addr.IPAddress -like '127.*' -or $addr.IPAddress -like '169.254.*') { continue }
        $idx = [int]$addr.InterfaceIndex
        $ad = $adapters[$idx]
        $rt = $routesByIf[$idx]
        $nextHop = if ($rt) { [string]$rt.NextHop } else { '' }
        $hasGw = [bool]($rt -and $nextHop -and $nextHop -ne '0.0.0.0')
        $items += @{
            name = if ($ad) { [string]$ad.Name } else { [string]$addr.InterfaceAlias }
            description = if ($ad) { [string]$ad.InterfaceDescription } else { '' }
            status = if ($ad) { [string]$ad.Status } else { 'Up' }
            ip = [string]$addr.IPAddress
            prefix_origin = [string]$addr.PrefixOrigin
            has_default_gateway = $hasGw
            default_gateway = $nextHop
            route_metric = if ($rt) { [int]$rt.RouteMetric } else { 9999 }
            interface_metric = if ($ifaceMetrics.ContainsKey($idx)) { [int]$ifaceMetrics[$idx] } else { 0 }
        }
    }
    return ,$items
}

function Get-LanIpDetails {
    param([string]$PythonExe = '', [string]$PythonPath = '')
    $snapshot = Get-LanAdapterSnapshot
    if ($snapshot.Count -eq 0) { return $null }
    if ($PythonExe -and (Test-Path -LiteralPath $PythonExe)) {
        $prevPp = $env:PYTHONPATH
        try {
            if ($PythonPath) { $env:PYTHONPATH = $PythonPath }
            $jsonIn = ConvertTo-Json -InputObject $snapshot -Depth 4 -Compress
            $out = $jsonIn | & $PythonExe -m backend.app.lan select-ip 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $parsed = $out | ConvertFrom-Json
                if ($parsed -and $parsed.ip) { return $parsed }
            }
        } catch { }
        finally { $env:PYTHONPATH = $prevPp }
    }
    $ignored = 'vEthernet|WSL|Hyper-V|Docker|VirtualBox|VMware|TAP-|TUN|WireGuard|Tailscale|ZeroTier|Cisco|OpenVPN|Fortinet|VPN|Bluetooth|Loopback|Pseudo|Teredo|6to4|isatap|Wi-Fi Direct'
    $picked = $snapshot | Where-Object {
        $_.status -eq 'Up' -and $_.has_default_gateway -and $_.prefix_origin -ne 'WellKnown' -and ("$($_.name) $($_.description)" -notmatch $ignored)
    } | Sort-Object {
        $lbl = "$($_.name) $($_.description)"
        if ($lbl -match 'wi-?fi|wlan|wireless|802\.11') { 0 } elseif ($lbl -match 'ethernet|gbe|gigabit') { 1 } else { 2 }
    }, { $_.route_metric + $_.interface_metric } | Select-Object -First 1
    return $picked
}

function Get-LanIpAddress {
    $details = Get-LanIpDetails
    if ($details -and $details.ip) { return [string]$details.ip }
    $ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
        $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown'
    } | Select-Object -First 1 -ExpandProperty IPAddress
    if (-not $ip) { return '<computer-LAN-address>' }
    return $ip
}
