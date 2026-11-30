$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$pythonPath = Join-Path $taskRoot '.venv/Scripts/python.exe'
$appPath = Join-Path $taskRoot 'app.py'
$dataPath = Join-Path $taskRoot 'data'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Run setup.ps1 first.' }
New-Item -ItemType Directory -Path $dataPath -Force | Out-Null
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $existing = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener[0].OwningProcess)"
    if ($existing.CommandLine -and $existing.CommandLine.Contains($appPath)) {
        Write-Output 'Already running: http://127.0.0.1:8765'
        exit 0
    }
    throw 'Port 8765 is used by another process.'
}
$serviceProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-X', 'utf8', ('"' + $appPath + '"')) -WorkingDirectory $taskRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $dataPath 'service.stdout.log') -RedirectStandardError (Join-Path $dataPath 'service.stderr.log')
$serviceProcess.Id | Out-File -LiteralPath (Join-Path $dataPath 'service.pid') -Encoding ascii
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    Start-Sleep -Milliseconds 300
    try {
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/state' -TimeoutSec 2
        if ($response.StatusCode -eq 200) {
            $runningListener = Get-NetTCPConnection -LocalPort 8765 -State Listen
            $runningOwner = Get-CimInstance Win32_Process -Filter "ProcessId = $($runningListener[0].OwningProcess)"
            if (-not $runningOwner.CommandLine.Contains($appPath)) { throw 'Unexpected listener owner.' }
            $runningListener[0].OwningProcess | Out-File -LiteralPath (Join-Path $dataPath 'service.pid') -Encoding ascii
            Write-Output 'Local: http://127.0.0.1:8765'
            exit 0
        }
    } catch { }
    if ($serviceProcess.HasExited) { throw 'Service exited. Check data/service.stderr.log.' }
}
throw 'Service did not respond. Check data/service.stderr.log.'
