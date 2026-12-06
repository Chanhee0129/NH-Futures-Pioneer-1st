# Disable only this experiment's dated entry wakeups; keep service/exits/web for reconciliation.
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'StopNewEntries.ps1')
7,8,9 | ForEach-Object { Disable-ScheduledTask -TaskName ('E2A-GLOBAL2-20261207-Day-{0:D2}' -f $_) -ErrorAction SilentlyContinue | Out-Null }
& (Join-Path $PSScriptRoot 'TaskStatus.ps1')
