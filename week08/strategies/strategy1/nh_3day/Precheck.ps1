$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$prefix = 'WEEK08-SUBMISSION-S1-'
$checks = @()
foreach ($name in @('Service','Web','Watchdog','Day-09','FinalExit-10')) {
    $task = Get-ScheduledTask -TaskName ($prefix+$name)
    $checks += [pscustomobject]@{name=$name;state=[string]$task.State;enabled=$task.Settings.Enabled;wake=$task.Settings.WakeToRun;start=$task.Triggers.StartBoundary}
}
$ready = ($checks | Where-Object { $_.name -in @('Service','Web') -and $_.state -ne 'Running' }).Count -eq 0
$state = @{at=[DateTimeOffset]::Now.ToString('o');ready=$ready;tasks=$checks;timezone=(Get-TimeZone).Id}
$path = Join-Path $root 'runtime/scheduler_health.json'
$temp = $path+'.precheck.tmp'
[System.IO.File]::WriteAllText($temp,($state | ConvertTo-Json -Depth 6),[System.Text.UTF8Encoding]::new($false))
Move-Item -LiteralPath $temp -Destination $path -Force
& 'D:/python310/python.exe' -X utf8 -B (Join-Path $root 'launch.py') system-precheck
exit $LASTEXITCODE
