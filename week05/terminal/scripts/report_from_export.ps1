<#
보고서용 결정 화면 일괄 캡처 (읽기 전용, CPI 수집기와 격리).

  # 실제 데이터: CPI ops 세션이 만든 Export에서
  powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\report_from_export.ps1 -Kind real `
      -Export D:\...\cpi_ops_A\exports\latest_export.json -Since 2026-11-18T06:59:00Z
  # SAMPLE 데이터
  powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\report_from_export.ps1 -Kind sample

What it does: verifies and copies the export into this worktree's .runtime (stage_export.py), starts a private
terminal backend on 8720 (sample: 8721) that reads ONLY that copy, serves the production web build on 3020
(sample: 3021), captures every decision with report_batch.mjs, then stops the two processes it started.
It never reads the live collector folder, never touches PID 8960, and never uses ports 8710/3005.
#>
param(
  [ValidateSet('real', 'sample')][string]$Kind = 'real',
  [string]$Export,
  [string]$Since = '',
  [string]$Out = ''
)
$ErrorActionPreference = 'Stop'
$terminal = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent (Split-Path -Parent $terminal)
$frontend = Join-Path $terminal 'frontend'
$py = Join-Path $terminal '.venv\Scripts\python.exe'
if (-not $Out) { $Out = Join-Path $terminal "screenshots\reports\$Kind" }
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$stage = Join-Path $terminal ".runtime\report_stage\$Kind`_$stamp"
New-Item -ItemType Directory -Force $stage | Out-Null
$backendPort = if ($Kind -eq 'real') { 8720 } else { 8721 }
$webPort = if ($Kind -eq 'real') { 3020 } else { 3021 }
$token = [guid]::NewGuid().ToString('N')
$started = @()

function Wait-Http($url, $seconds) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $deadline) {
    try { if ((Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3).StatusCode -eq 200) { return $true } } catch { Start-Sleep -Milliseconds 700 }
  }
  return $false
}

try {
  $env:THESIS_BACKEND_PORT = "$backendPort"
  $env:THESIS_TERMINAL_TOKEN = $token
  $env:THESIS_RUNTIME_DIR = Join-Path $stage 'rt'
  if ($Kind -eq 'real') {
    if (-not $Export) { throw '-Export is required for -Kind real' }
    & $py (Join-Path $PSScriptRoot 'stage_export.py') --export $Export --out $stage
    if ($LASTEXITCODE -ne 0) { throw 'export staging/verification failed' }
    $sm = Get-Content (Join-Path $stage 'stage_manifest.json') -Raw | ConvertFrom-Json
    $env:THESIS_LIVE_CPI_ROOT = Join-Path $stage 'live_cpi'
    $env:THESIS_SOURCE_LABEL = "$($sm.export_label)"
    $backend = Start-Process -FilePath $py -ArgumentList '-m', 'week05.terminal.backend.serve' -WorkingDirectory $repo -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $stage 'backend.out.log') -RedirectStandardError (Join-Path $stage 'backend.err.log')
  } else {
    Remove-Item Env:THESIS_LIVE_CPI_ROOT -ErrorAction SilentlyContinue
    Remove-Item Env:THESIS_SOURCE_LABEL -ErrorAction SilentlyContinue
    $backend = Start-Process -FilePath $py -ArgumentList '-m', 'week05.terminal.tests.sample_server' -WorkingDirectory $repo -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $stage 'backend.out.log') -RedirectStandardError (Join-Path $stage 'backend.err.log')
  }
  $started += $backend.Id
  if (-not (Wait-Http "http://127.0.0.1:$backendPort/api/health" 60)) { throw "backend on $backendPort did not start" }

  $env:THESIS_DIST_DIR = '.next-export'
  $env:THESIS_BACKEND_URL = "http://127.0.0.1:$backendPort"
  $env:THESIS_FRONTEND_PORT = "$webPort"
  if (-not (Test-Path (Join-Path $frontend '.next-export\BUILD_ID'))) {
    Push-Location $frontend; node node_modules/next/dist/bin/next build | Out-Host; $code = $LASTEXITCODE; Pop-Location
    if ($code -ne 0) { throw 'next build failed' }
  }
  $web = Start-Process -FilePath node -ArgumentList 'node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', "$webPort" -WorkingDirectory $frontend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $stage 'web.out.log') -RedirectStandardError (Join-Path $stage 'web.err.log')
  $started += $web.Id
  if (-not (Wait-Http "http://127.0.0.1:$webPort/api/health" 90)) { throw "web on $webPort did not start" }

  $batchArgs = @('scripts/report_batch.mjs', '--base', "http://127.0.0.1:$webPort", '--kind', $Kind, '--out', $Out)
  if ($Since) { $batchArgs += @('--since', $Since) }
  Push-Location $frontend; node @batchArgs | Out-Host; $batchCode = $LASTEXITCODE; Pop-Location
  if ($Kind -eq 'real') { Copy-Item (Join-Path $stage 'stage_manifest.json') (Join-Path $Out 'stage_manifest.json') -Force }
  "batch exit $batchCode"
} finally {
  foreach ($id in $started) { cmd /c "taskkill /PID $id /T /F >nul 2>nul" }
  "stopped: $($started -join ', ')"
}
