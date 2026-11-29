# Run all tests and record reports/test_results.json
. "$PSScriptRoot\_common.ps1"
Push-Location $REPO; try { & $PY -X utf8 -m ai_futures_league.ops.test_report } finally { Pop-Location }
