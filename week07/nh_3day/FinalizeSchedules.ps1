$ErrorActionPreference = 'Stop'
if ((Get-Date) -lt (Get-Date '2026-12-10T08:50:00+09:00')) { throw 'Finalization date has not arrived' }
$summary = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'runtime/REPORT_SUMMARY.json') -Raw | ConvertFrom-Json
if ($summary.status -ne 'COMPLETE' -or $summary.open_owned_positions -ne 0 -or $summary.unresolved_orders -ne 0) { throw 'Unresolved experiment; recovery scheduling preserved' }
foreach ($suffix in 'Day-07','Day-08','Day-09','FinalExit-10','Service','Watchdog','IndependenceProof') {
    Disable-ScheduledTask -TaskName ('E2A-GLOBAL2-20261207-' + $suffix) | Out-Null
}
Set-Content -LiteralPath (Join-Path $PSScriptRoot 'runtime/SCHEDULES_FINALIZED.txt') -Value (Get-Date).ToString('o') -Encoding utf8
& (Join-Path $PSScriptRoot 'TaskStatus.ps1')
