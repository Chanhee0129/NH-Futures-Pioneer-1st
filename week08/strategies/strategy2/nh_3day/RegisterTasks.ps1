param([switch]$EnableGlobalDemo)
$ErrorActionPreference = 'Stop'
if (!$EnableGlobalDemo) { throw 'Explicit -EnableGlobalDemo required; never run alongside the existing per-product worker' }
$modulePath = [IO.Path]::GetFullPath($PSScriptRoot)
$pythonPath = (Get-Command pythonw.exe -ErrorAction Stop).Source
$launchPath = Join-Path $modulePath 'launch.py'
if (!(Test-Path -LiteralPath $pythonPath) -or !(Test-Path -LiteralPath $launchPath)) { throw 'Missing executable or launcher' }
if ((Get-TimeZone).Id -ne 'Korea Standard Time') { throw 'Expected Korea Standard Time; no system timezone change performed' }
# Refuse registration while the existing account worker owns the shared lock.
$pythonConsole = Join-Path (Split-Path -Parent $pythonPath) 'python.exe'
Push-Location (Split-Path -Parent $modulePath)
try {
    & $pythonConsole -X utf8 -B -m nh_3day.registration_check
    if ($LASTEXITCODE -ne 0) { throw 'Global worker registration precheck failed' }
} finally { Pop-Location }
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$prefix = 'WEEK08-SUBMISSION-S2-'
function Install-Task([string]$suffix,[string]$command,$triggers) {
    $taskName = $prefix + $suffix
    $action = New-ScheduledTaskAction -Execute $pythonPath -Argument ('-X utf8 -B "' + $launchPath + '" ' + $command) -WorkingDirectory (Split-Path -Parent $modulePath)
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing -and ($existing.Actions.Arguments -notlike ('*' + $launchPath + '*'))) { throw ('Name collision: ' + $taskName) }
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Isolated dated NH overseas DEMO. No real orders. No catchup entries. See frozen protocol.' -Force | Out-Null
}
$start = (Get-Date).AddSeconds(35)
$boot = New-ScheduledTaskTrigger -AtLogOn -User $identity
$initial = New-ScheduledTaskTrigger -Once -At $start
Install-Task 'Web' 'web' @($initial,$boot)
Install-Task 'Service' 'worker' @($initial,$boot)
foreach ($d in 7,8,9) {
    $time = Get-Date -Year 2026 -Month 12 -Day $d -Hour 8 -Minute 15 -Second 0
    if ($time -gt (Get-Date)) {
        $trigger = New-ScheduledTaskTrigger -Once -At $time
        $trigger.EndBoundary = ('2026-12-{0:D2}T08:36:00+09:00' -f $d)
        Install-Task ('Day-{0:D2}' -f $d) 'worker' @($trigger)
    }
}
$final = New-ScheduledTaskTrigger -Once -At (Get-Date -Year 2026 -Month 12 -Day 10 -Hour 8 -Minute 15 -Second 0)
$final.EndBoundary = '2026-12-11T00:00:00+09:00'
Install-Task 'FinalExit-10' 'worker' @($final)
$watch = New-ScheduledTaskTrigger -Once -At $start.AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 5)
$watch.EndBoundary = '2026-12-11T23:59:59+09:00'
Install-Task 'Watchdog' 'worker' @($watch)
$watchAction = New-ScheduledTaskAction -Execute 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $modulePath 'Watchdog.ps1') + '"') -WorkingDirectory (Split-Path -Parent $modulePath)
Set-ScheduledTask -TaskName ($prefix + 'Watchdog') -Action $watchAction | Out-Null
$proof = New-ScheduledTaskTrigger -Once -At $start.AddSeconds(35)
$proof.EndBoundary = (Get-Date).AddHours(2).ToString('yyyy-MM-ddTHH:mm:sszzz')
Install-Task 'IndependenceProof' 'test-heartbeat' @($proof)
& (Join-Path $modulePath 'TaskStatus.ps1')
