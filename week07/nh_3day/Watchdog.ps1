$ErrorActionPreference = 'Stop'
$prefix = 'E2A-GLOBAL2-20261207-'
$modulePath = $PSScriptRoot
$summaryPath = Join-Path $modulePath 'runtime\REPORT_SUMMARY.json'
if ((Get-Date) -ge (Get-Date '2026-12-10T08:50:00+09:00') -and (Test-Path -LiteralPath $summaryPath)) {
    $summary = Get-Content -LiteralPath $summaryPath -Raw | ConvertFrom-Json
    if ($summary.status -eq 'COMPLETE') { exit 0 }
}
foreach ($suffix in 'Web','Service') {
    $task = Get-ScheduledTask -TaskName ($prefix + $suffix)
    if ([string]$task.State -ne 'Running') { Start-ScheduledTask -TaskName $task.TaskName }
}
