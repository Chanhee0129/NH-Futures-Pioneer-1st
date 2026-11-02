param(
    [ValidateSet('Start','Status','Stop','Register','Unregister')][string]$Action = 'Status',
    [string]$DataRoot = 'D:\PycharmProjects\nhrestapipionner\data\llm_risk\oil_month_20261102',
    [string]$Python = 'D:\python310\python.exe'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$scriptFile = $PSCommandPath
$config = Join-Path $repo 'week03\config\collection.yaml'
$endLine = Select-String -LiteralPath $config -Pattern '^end_at:'
$endText = $endLine.Line.Substring(7).Trim().Trim("'").Trim('"')
$taskName = 'EIST-Oil-ReadOnly-20261102'
$DataRoot = [IO.Path]::GetFullPath($DataRoot)
New-Item -ItemType Directory -Path $DataRoot -Force | Out-Null
$pidFile = Join-Path $DataRoot 'process.json'

function Owned-Process {
    if (!(Test-Path -LiteralPath $pidFile)) { return $null }
    $saved = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
    $candidate = Get-Process -Id $saved.pid -ErrorAction SilentlyContinue
    if ($candidate -and $candidate.Path -eq $saved.executable -and
        $candidate.StartTime.ToUniversalTime().Ticks.ToString() -eq $saved.start_ticks) {
        return $candidate
    }
    return $null
}

if ($Action -eq 'Status') {
    $process = Owned-Process
    [pscustomobject]@{process_running=[bool]$process; pid=$(if($process){$process.Id}else{$null}); data_root=$DataRoot} | ConvertTo-Json
    Push-Location $repo
    try { & $Python -m week03.src.data.collection status --root $DataRoot }
    finally { Pop-Location }
    return
}
if ($Action -eq 'Stop') {
    # Persistent stop also prevents the watchdog from restarting collection.
    Set-Content -LiteralPath (Join-Path $DataRoot 'STOP') -Value 'user requested collection stop' -Encoding utf8
    Write-Output 'STOP_REQUESTED; wait for in-flight read requests to finish.'
    return
}
if ($Action -eq 'Unregister') {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        if (!($task.Actions.Arguments -like "*$scriptFile*")) { throw 'Task ownership mismatch' }
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    return
}
if ($Action -eq 'Register') {
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing -and !($existing.Actions.Arguments -like "*$scriptFile*")) { throw 'Task ownership mismatch' }
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $scriptFile + '" -Action Start -DataRoot "' + $DataRoot + '" -Python "' + $Python + '"'
    $job = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $repo
    $triggers = @(
        (New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)),
        (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 31))
    )
    foreach ($trigger in $triggers) {
        $trigger.EndBoundary = ([DateTimeOffset]::Parse($endText)).ToString('yyyy-MM-ddTHH:mm:sszzz')
    }
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $job -Trigger $triggers -Settings $settings -Principal $principal -Description 'Read-only MCL and Gamma collection; no orders or LLM; worker ends 2026-12-02 KST.' -Force | Select-Object TaskName,State
    return
}
if (Test-Path -LiteralPath (Join-Path $DataRoot 'STOP')) { Write-Output 'STOP_FILE_PRESENT'; return }
if ([DateTimeOffset]::UtcNow -ge [DateTimeOffset]::Parse($endText)) { Write-Output 'COLLECTION_PERIOD_ENDED'; return }
$process = Owned-Process
if ($process) { Write-Output "ALREADY_RUNNING pid=$($process.Id)"; return }
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'
$argsText = '-m week03.src.data.collection run --config "' + $config + '" --root "' + $DataRoot + '"'
$process = Start-Process -FilePath $Python -ArgumentList $argsText -WorkingDirectory $repo -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $DataRoot "stdout_$stamp.log") -RedirectStandardError (Join-Path $DataRoot "stderr_$stamp.log")
[pscustomobject]@{pid=$process.Id; executable=$Python; start_ticks=$process.StartTime.ToUniversalTime().Ticks.ToString(); config=$config} | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding utf8
Write-Output "STARTED_READ_ONLY pid=$($process.Id) data_root=$DataRoot"
