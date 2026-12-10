$ErrorActionPreference = 'Stop'
$weekRoot = Split-Path -Parent $PSScriptRoot
$stateDir = Join-Path $weekRoot '.local/dec11'
$prefix = 'SemanticAlpha-Dec11-'
foreach ($name in @('Web','Observer','Service')) {
    if ($name -eq 'Service' -and (Test-Path -LiteralPath (Join-Path $stateDir 'completed.json'))) {
        $done = Get-Content -LiteralPath (Join-Path $stateDir 'completed.json') -Raw | ConvertFrom-Json
        if ($done.complete) { continue }
    }
    $task = Get-ScheduledTask -TaskName ($prefix + $name) -ErrorAction Stop
    if ($task.State -eq 'Ready') { Start-ScheduledTask -TaskName $task.TaskName }
}
$status = @{at=(Get-Date).ToString('o'); tasks=@()}
foreach ($name in @('Web','Observer','Service','Precheck','Watchdog')) {
    $task = Get-ScheduledTask -TaskName ($prefix + $name)
    $info = Get-ScheduledTaskInfo -TaskName $task.TaskName
    $status.tasks += @{name=$task.TaskName;state=[string]$task.State;lastResult=$info.LastTaskResult;nextRun=$info.NextRunTime.ToString('o')}
}
$status | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $stateDir 'scheduler_health.json') -Encoding UTF8
