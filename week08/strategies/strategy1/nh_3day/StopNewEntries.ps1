& (Get-Command python.exe).Source -X utf8 -B (Join-Path $PSScriptRoot 'launch.py') stop-new
Write-Output 'New entries blocked locally. Owned pending entries will be cancelled/reconciled by the worker. Scheduled exits remain active.'
