<#
THESIS TERMINAL - local start (Windows PowerShell 5.1+)
  powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\start_terminal.ps1
Starts the read-only backend (127.0.0.1:8710) and the web UI (127.0.0.1:3005).
It never starts, stops or touches the trading engine and never logs in to NH.
#>
param([switch]$Stop, [int]$BackendPort = 8710, [int]$FrontendPort = 3005)
$ErrorActionPreference = 'Stop'
$terminal = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent (Split-Path -Parent $terminal)
$runtime = Join-Path $terminal '.runtime'
$pidFile = Join-Path $runtime 'terminal.pids'
New-Item -ItemType Directory -Force $runtime | Out-Null

if ($Stop) {
  if (Test-Path $pidFile) {
    Get-Content $pidFile | ForEach-Object {
      # only the processes this script started; /T also ends their own children (node workers)
      if ($_ -match '^\d+$') { cmd /c "taskkill /PID $_ /T /F >nul 2>nul" }
    }
    Remove-Item $pidFile -Force
    Write-Host 'THESIS TERMINAL stopped (trading engine untouched).'
  } else { Write-Host 'Nothing to stop.' }
  exit 0
}

$py = Join-Path $terminal '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
  python -m venv (Join-Path $terminal '.venv')
  & $py -m pip install -q -r (Join-Path $terminal 'requirements.txt')
}
$frontend = Join-Path $terminal 'frontend'
if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
  Push-Location $frontend; npm ci; Pop-Location
}

$env:THESIS_BACKEND_PORT = "$BackendPort"
$env:THESIS_FRONTEND_PORT = "$FrontendPort"
$env:THESIS_BACKEND_URL = "http://127.0.0.1:$BackendPort"
$backend = Start-Process -FilePath $py -ArgumentList '-m', 'week05.terminal.backend.serve' -WorkingDirectory $repo `
  -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtime 'backend.out.log') -RedirectStandardError (Join-Path $runtime 'backend.err.log')
$web = Start-Process -FilePath 'node' -ArgumentList 'node_modules/next/dist/bin/next', 'dev', '-H', '127.0.0.1', '-p', "$FrontendPort" -WorkingDirectory $frontend `
  -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtime 'frontend.out.log') -RedirectStandardError (Join-Path $runtime 'frontend.err.log')
Set-Content -Path $pidFile -Value @($backend.Id, $web.Id) -Encoding ascii

function Wait-Url($url, $seconds) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $deadline) {
    try { if ((Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3).StatusCode -eq 200) { return $true } } catch { Start-Sleep -Milliseconds 500 }
  }
  return $false
}
$okBackend = Wait-Url "http://127.0.0.1:$BackendPort/api/health" 40
$okWeb = Wait-Url "http://127.0.0.1:$FrontendPort/api/status" 90
Write-Host ("Backend  http://127.0.0.1:{0}  {1}" -f $BackendPort, $(if ($okBackend) { 'OK' } else { 'NOT READY - see .runtime\backend.err.log' }))
Write-Host ("Terminal http://127.0.0.1:{0}  {1}" -f $FrontendPort, $(if ($okWeb) { 'OK' } else { 'NOT READY - see .runtime\frontend.err.log' }))
Write-Host 'Stop with: start_terminal.ps1 -Stop'
if (-not ($okBackend -and $okWeb)) { exit 1 }
