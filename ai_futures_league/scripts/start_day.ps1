# One command for the 2026-11-30 session:
#   .\ai_futures_league\scripts\start_day.ps1            -> LLM server + check + website + Live Market Virtual Trading
#   .\ai_futures_league\scripts\start_day.ps1 -Demo      -> same, plus NH DEMO mirror (needs approve_demo.ps1 first)
param([switch]$Demo)
. "$PSScriptRoot\_common.ps1"
& "$PSScriptRoot\start_llm.ps1"
Invoke-League check
if ($script:LASTCODE -ne 0) { Write-Warning "check reported NOT_READY - see ai_futures_league\reports\env_check_latest.json"; if ($Demo) { exit 1 } }
$webUp = $false
try { Invoke-RestMethod http://127.0.0.1:8793/api/meta -TimeoutSec 3 | Out-Null; $webUp = $true } catch {}
if ($webUp) { Write-Host "Website already running: http://127.0.0.1:8793" }
else {
  $web = Start-Process -FilePath $PY -ArgumentList "-X","utf8","-m","ai_futures_league.league_manager","web","--port","8793" `
    -WorkingDirectory $REPO -WindowStyle Minimized -PassThru
  Write-Host "Website: http://127.0.0.1:8793  (pid $($web.Id))"
}
$date = Get-Date -Format "yyyy-MM-dd"
if ($Demo) { Invoke-League live --date $date --demo } else { Invoke-League live --date $date }
exit $script:LASTCODE
