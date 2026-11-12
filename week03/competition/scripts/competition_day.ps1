# Competition-day sequence for the week03 MGC/MCL strategy (NH overseas DEMO only).
#
#   .\week03\competition\scripts\competition_day.ps1                 # prepare everything, then OBSERVE (no orders)
#   .\week03\competition\scripts\competition_day.ps1 -Orders         # ... then run with NH DEMO orders
#   .\week03\competition\scripts\competition_day.ps1 -Orders -SkipPrep -Label 20261113   # reuse today's prepared files
#
# Start it by 14:20 KST: discovery, the 300 s bar-clock capture, history download, preflight and
# research take about ten minutes. The live loop then warms up and trades only 15:00-17:50 KST,
# flattens at 17:55 and stops at 18:00. Every step before the live loop is read-only.
param(
    [switch]$Orders,
    [switch]$SkipPrep,
    [string]$Label = (Get-Date -Format yyyyMMdd),
    [ValidateSet('VERIFIED_ONLY', 'EXPERIMENTAL_DEMO')][string]$EdgeMode = 'EXPERIMENTAL_DEMO',
    [string]$LlmEnv = 'week04/.env'
)
$ErrorActionPreference = 'Stop'
$env:NH_ENV = 'DEMO'
$py = 'week04/.venv/Scripts/python.exe'
$d = 'week04/data/overseas_validation'
$discovery = "$d/discovery_${Label}_mgcmcl"
$clock = "$d/clock_${Label}_mgcmcl"
$history = "$d/history_${Label}_mgcmcl"

function Step($name, [scriptblock]$body) {
    Write-Host "== $name ($(Get-Date -Format HH:mm:ss))"
    & $body
    if ($LASTEXITCODE -ne 0) { throw "$name failed with exit code $LASTEXITCODE; nothing was ordered" }
}

if (-not $SkipPrep) {
    Step 'offline check' { & $py -X utf8 -m week03.competition check }
    Step 'contract discovery' { & $py -X utf8 -m week04.overseas.catalog --out $discovery --roots MGC,MCL --months 202612,202701,202702 --min-days 7 }
    Step 'bar clock capture (300 s)' { & $py -X utf8 -m week04.overseas.stream --out $clock --duration 300 --roots MGC,MCL --discovery "$discovery/discovery.json" }
    Step 'bar clock calibration' { & $py -X utf8 -m week04.overseas.market_data calibrate --capture "$clock/capture.jsonl" --out "$clock/clock.json" --roots MGC,MCL --discovery "$discovery/discovery.json" }
    Step 'minute history' { & $py -X utf8 -m week04.overseas.market_data history --out $history --days 30 --max-pages 200 --roots MGC,MCL --discovery "$discovery/discovery.json" }
    Step 'research and edge status' { & $py -X utf8 -m week03.competition research --history $history --discovery "$discovery/discovery.json" }
}
Step 'preflight (signed readiness, zero orders)' { & $py -X utf8 -m week03.competition preflight --clock "$clock/clock.json" }

$live = @('-X', 'utf8', '-u', '-m', 'week03.competition', 'demo', '--edge-mode', $EdgeMode, '--history', $history)
if (Test-Path $LlmEnv) { $live += @('--llm-env', $LlmEnv) }
if ($Orders) { $live += '--demo-orders' }
Write-Host "== live loop: $(if ($Orders) { 'NH DEMO ORDERS, 1 contract' } else { 'OBSERVE, no orders' }), edge mode $EdgeMode"
& $py @live
$code = $LASTEXITCODE
Write-Host "== live loop exit code $code (0 completed, 2 blocked/error, 3 RECOVERY_REQUIRED)"
& $py -X utf8 -m week03.competition health --account
& $py -X utf8 -m week03.competition report
exit $code
