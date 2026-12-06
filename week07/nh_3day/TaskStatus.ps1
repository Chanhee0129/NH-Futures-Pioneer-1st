$ErrorActionPreference = 'Stop'
$rows = @(Get-ScheduledTask -TaskName 'E2A-GLOBAL2-20261207-*' -ErrorAction SilentlyContinue | ForEach-Object {
    $info = Get-ScheduledTaskInfo -InputObject $_
    [pscustomobject]@{name=$_.TaskName;enabled=$_.Settings.Enabled;state=[string]$_.State;next_run_kst=$(if ($info.NextRunTime) {$info.NextRunTime.ToString('o')} else {$null});last_run_kst=$(if ($info.LastRunTime) {$info.LastRunTime.ToString('o')} else {$null});last_result=$info.LastTaskResult;execute=$_.Actions.Execute;arguments=$_.Actions.Arguments;working_directory=$_.Actions.WorkingDirectory;logon_type=[string]$_.Principal.LogonType;triggers=@($_.Triggers | Select-Object StartBoundary,EndBoundary,Enabled)}
})
$report = @{checked_at_kst=(Get-Date).ToString('o');timezone=(Get-TimeZone).Id;tasks=$rows;requires_windows_logon=$true;codex_or_user_browser_required=$false}
$dest = Join-Path $PSScriptRoot 'artifacts\SCHEDULE_VERIFICATION.json'
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $dest -Encoding utf8
$rows | Select-Object name,enabled,state,next_run_kst,last_result | Format-Table -AutoSize
