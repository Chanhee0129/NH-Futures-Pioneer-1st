# Writes today's NH DEMO execution approval. YOU must type the confirmation phrase yourself.
param([string]$Date = (Get-Date -Format "yyyy-MM-dd"), [string]$Agent = "M-A", [int]$MaxContracts = 1,
      [double]$DailyLoss = 100, [string]$Window = "15:00-18:00", [string]$NoNewEntry = "17:45", [string]$Flatten = "17:55")
. "$PSScriptRoot\_common.ps1"
$phrase = "I APPROVE NH DEMO ORDERS FOR $Date AGENT $Agent"
Write-Host "Approval scope: date $Date | agent $Agent | max $MaxContracts contract | daily loss $DailyLoss USD | window $Window | no new entry $NoNewEntry | flatten $Flatten"
Write-Host "Type exactly:  $phrase"
$typed = Read-Host "Confirmation"
Invoke-League approve-demo --date $Date --agent $Agent --max-contracts $MaxContracts --daily-loss $DailyLoss `
  --window $Window --no-new-entry $NoNewEntry --flatten $Flatten --confirm "$typed"
