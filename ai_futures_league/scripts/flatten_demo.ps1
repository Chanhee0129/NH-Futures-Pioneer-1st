# Recovery: close NH DEMO positions in league contracts (user-confirmed). Needs today's approval + window,
# otherwise close manually in the NH app. Positions in other symbols are never touched.
. "$PSScriptRoot\_common.ps1"
Write-Host "Type exactly:  FLATTEN DEMO POSITION"
$typed = Read-Host "Confirmation"
Invoke-League flatten-demo --confirm "$typed"
