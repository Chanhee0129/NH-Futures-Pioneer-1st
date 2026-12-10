$ErrorActionPreference = 'Stop'
$state = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'private/deployment.json') -Raw | ConvertFrom-Json
$log = Join-Path $PSScriptRoot 'private/sync.log'
# Rotate only this publisher's log; never touch trading logs or task definitions.
if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 2MB) {
    Move-Item -LiteralPath $log -Destination (Join-Path $PSScriptRoot 'private/sync.previous.log') -Force
}
$pythonFile = Join-Path $PSScriptRoot 'private/sync_python.txt'
$pythonPath = if (Test-Path -LiteralPath $pythonFile) { (Get-Content -LiteralPath $pythonFile -Raw).Trim() } else { (Get-Command python.exe).Source }
& $pythonPath -X utf8 -B (Join-Path $PSScriptRoot 'publish.py') --project $state.project *>> $log
exit $LASTEXITCODE
