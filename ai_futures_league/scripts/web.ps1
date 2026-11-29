# Website: http://127.0.0.1:8793
param([int]$Port = 8793)
. "$PSScriptRoot\_common.ps1"
Invoke-League web --port $Port
