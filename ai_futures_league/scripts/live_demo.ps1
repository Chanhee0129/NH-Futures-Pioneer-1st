# Live session + NH DEMO mirror of the pre-registered agent. Orders are sent ONLY if today's approval exists
# (approve_demo.ps1) and every server-side check passes. Without approval it refuses to start in --demo mode.
param([string]$Date = (Get-Date -Format "yyyy-MM-dd"))
. "$PSScriptRoot\_common.ps1"
Invoke-League live --date $Date --demo
exit $script:LASTCODE
