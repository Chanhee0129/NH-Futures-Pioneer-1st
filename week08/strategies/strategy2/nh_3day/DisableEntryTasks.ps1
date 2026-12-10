# Disable only this experiment's dated entry wakeups; keep service/exits/web for reconciliation.
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'StopNewEntries.ps1')
7,8,9 | ForEach-Object { Disable-ScheduledTask -TaskName ('WEEK08-SUBMISSION-S2-Day-{0:D2}' -f $_) -ErrorAction SilentlyContinue | Out-Null }
& (Join-Path $PSScriptRoot 'TaskStatus.ps1')
