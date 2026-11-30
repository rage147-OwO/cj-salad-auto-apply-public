$ErrorActionPreference = 'Stop'
$pidPath = Join-Path $PSScriptRoot 'data/service.pid'
$appPath = Join-Path $PSScriptRoot 'app.py'
if (-not (Test-Path -LiteralPath $pidPath)) { Write-Output 'No service PID found.'; exit 0 }
$servicePid = [int](Get-Content -LiteralPath $pidPath -Raw)
$serviceProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $servicePid" -ErrorAction SilentlyContinue
if (-not $serviceProcess) { Remove-Item -LiteralPath $pidPath; Write-Output 'Already stopped.'; exit 0 }
if (-not $serviceProcess.CommandLine -or -not $serviceProcess.CommandLine.Contains($appPath)) { throw 'PID does not match this service. Nothing was stopped.' }
Stop-Process -Id $servicePid
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    $remaining = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    if (-not $remaining) { break }
    Start-Sleep -Milliseconds 200
}
if ($remaining) { throw 'Service listener still exists. Nothing else was stopped.' }
Remove-Item -LiteralPath $pidPath
Write-Output 'Stopped salad service.'
