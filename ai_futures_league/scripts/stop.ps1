# Emergency: block all NEW entries (virtual and DEMO). Open positions stay under their stops; closes still allowed.
. "$PSScriptRoot\_common.ps1"
Invoke-League stop --reason "manual stop.ps1"
