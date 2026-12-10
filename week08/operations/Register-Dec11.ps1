param([Parameter(Mandatory=$true)][string]$PythonPath)
$ErrorActionPreference = 'Stop'
$weekRoot = Split-Path -Parent $PSScriptRoot
$stateDir = Join-Path $weekRoot '.local/dec11'
$armed = Get-Content -LiteralPath (Join-Path $stateDir 'armed.json') -Raw | ConvertFrom-Json
$checks = Get-Content -LiteralPath (Join-Path $stateDir 'precheck.json') -Raw | ConvertFrom-Json
$tests = Get-Content -LiteralPath (Join-Path $stateDir 'safety_tests.json') -Raw | ConvertFrom-Json
if (!$armed.armed -or !$checks.pass -or !$tests.pass) { throw 'Verified DEMO activation required' }
if (!(Test-Path -LiteralPath $PythonPath)) { throw 'Python executable missing' }
$prefix = 'SemanticAlpha-Dec11-'
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$logon = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$morning = New-ScheduledTaskTrigger -Once -At ([datetime]'2026-12-11T08:10:00')
$exitDay = New-ScheduledTaskTrigger -Once -At ([datetime]'2026-12-14T08:10:00')
foreach ($pair in @(@('Service','worker'),@('Web','web'),@('Observer','observe'))) {
    $action = New-ScheduledTaskAction -Execute $PythonPath -Argument ('-X utf8 -B "' + (Join-Path $PSScriptRoot 'launch.py') + '" ' + $pair[1]) -WorkingDirectory $weekRoot
    Register-ScheduledTask -TaskName ($prefix+$pair[0]) -Action $action -Trigger @($logon,$morning,$exitDay) -Settings $settings -Principal $principal -Description 'Date-bounded NH DEMO only; local credentials; immutable strategy and idempotent owner' -Force | Out-Null
}
$preAction = New-ScheduledTaskAction -Execute $PythonPath -Argument ('-X utf8 -B "' + (Join-Path $PSScriptRoot 'launch.py') + '" precheck') -WorkingDirectory $weekRoot
$preTriggers = @((New-ScheduledTaskTrigger -Once -At ([datetime]'2026-12-11T08:20:00')),(New-ScheduledTaskTrigger -Once -At ([datetime]'2026-12-14T08:20:00')))
Register-ScheduledTask -TaskName ($prefix+'Precheck') -Action $preAction -Trigger $preTriggers -Settings $settings -Principal $principal -Force | Out-Null
$watch = New-ScheduledTaskAction -Execute $PythonPath -Argument ('-X utf8 -B "'+(Join-Path $PSScriptRoot 'launch.py')+'" watchdog') -WorkingDirectory $weekRoot
$watchTrigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 8)
Register-ScheduledTask -TaskName ($prefix+'Watchdog') -Action $watch -Trigger @($watchTrigger,$logon) -Settings $settings -Principal $principal -Force | Out-Null
@{registered=$true;at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stateDir 'scheduled.json') -Encoding UTF8
foreach ($name in @('Web','Observer','Service')) { Start-ScheduledTask -TaskName ($prefix+$name) }
Start-ScheduledTask -TaskName ($prefix+'Watchdog')
Get-ScheduledTask -TaskName ($prefix+'*') | Select-Object TaskName,State
