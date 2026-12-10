& (Get-Command python.exe -ErrorAction Stop).Source -X utf8 -B (Join-Path $PSScriptRoot 'launch.py') stop-new
