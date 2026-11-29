# Live Market Virtual Trading for today's 15:00-18:00 KST session (NH DEMO market data, virtual fills, NO orders).
param([string]$Date = (Get-Date -Format "yyyy-MM-dd"))
. "$PSScriptRoot\_common.ps1"
Invoke-League live --date $Date
exit $script:LASTCODE
