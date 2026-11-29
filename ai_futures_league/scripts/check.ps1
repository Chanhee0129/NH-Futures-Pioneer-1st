# Full environment check (config, credentials path, local LLM, NH DEMO read-only, clock, disk, other executors).
. "$PSScriptRoot\_common.ps1"
Invoke-League check @args
exit $script:LASTCODE
