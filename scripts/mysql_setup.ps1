param()
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

try {
    git check-ignore --quiet .env
    if ($LASTEXITCODE -ne 0) { throw 'The project .env file is not ignored by Git.' }

    $service = Get-Service -Name 'MySQL80' -ErrorAction SilentlyContinue
    if (-not $service -or $service.Status -ne 'Running') { throw 'MySQL80 service is not running.' }
    $listeners = @(Get-NetTCPConnection -LocalPort 3306 -State Listen -ErrorAction SilentlyContinue)
    if ($listeners.Count -eq 0) { throw 'MySQL has no listener on localhost port 3306.' }
    $public = @($listeners | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') })
    if ($public.Count -gt 0) { throw 'MySQL is listening on a non-local address; bind it to localhost before setup.' }

    if (-not $env:MYSQL_ROOT_PASSWORD) {
        $secure = Read-Host -Prompt 'Local MySQL root password (hidden)' -AsSecureString
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $env:MYSQL_ROOT_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    }

    $python = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
    & $python (Join-Path $PSScriptRoot 'mysql_setup.py')
    if ($LASTEXITCODE -ne 0) { throw 'The setup helper reported failure.' }
    Write-Host 'OK: MySQL Q&A logging database and local app account are ready.'
} catch {
    Write-Host 'FAIL: MySQL setup did not complete. Check the service, localhost-only listener, PyMySQL install, and root login.'
    exit 1
} finally {
    Remove-Item Env:MYSQL_ROOT_PASSWORD -ErrorAction SilentlyContinue
    $secure = $null
    $ptr = $null
}
