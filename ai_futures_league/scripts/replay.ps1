# Historical replay generation(s). Without -Day it runs the configured replay days in order.
param([string]$Day)
. "$PSScriptRoot\_common.ps1"
if ($Day) { Invoke-League replay --day $Day } else { Invoke-League replay }
