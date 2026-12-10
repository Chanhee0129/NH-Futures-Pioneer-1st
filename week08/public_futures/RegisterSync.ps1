$ErrorActionPreference = 'Stop'
$taskName = 'FuturesAlphaGraph-PublicPages-Sync'
$root = [IO.Path]::GetFullPath($PSScriptRoot)
$script = Join-Path $root 'publish.py'
$python = (Get-Command python.exe).Source
$python | Set-Content -LiteralPath (Join-Path $root 'private/sync_python.txt') -Encoding utf8
$evidence = Join-Path $root 'private/deployment.json'
if (!(Test-Path -LiteralPath $evidence)) { throw 'Deploy and externally verify the public site before enabling synchronization.' }
$state = Get-Content -LiteralPath $evidence -Raw | ConvertFrom-Json
if ($state.url -notmatch '^https://semantic-alpha(-research)?\.pages\.dev$') { throw 'Unexpected deployment URL.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$runner = Join-Path $root 'RunSync.ps1'
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing -and $existing.Actions.Arguments -notlike ('*' + $runner + '*')) { throw 'Task name belongs to another program.' }
$action = New-ScheduledTaskAction -Execute 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -File "' + $runner + '"') -WorkingDirectory $root
$periodic = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 2)
$login = New-ScheduledTaskTrigger -AtLogOn -User $identity
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($periodic,$login) -Settings $settings -Principal $principal -Description 'Read operational files; export sanitized allowlisted data; sync allowlisted records to the fixed Team D1 account. No broker calls or orders.' -Force | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State,Actions,Triggers | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $root 'private/scheduler_verification.json') -Encoding utf8
Write-Output ('Registered ' + $taskName + ': every 2 minutes and at login; unchanged data is skipped.')
