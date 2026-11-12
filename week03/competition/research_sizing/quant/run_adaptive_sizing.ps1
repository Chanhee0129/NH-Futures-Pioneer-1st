# Quant adaptive sizing: tests, study, candidate pre-checks (offline; no NH call, no order).
#
#   powershell -ExecutionPolicy Bypass -File week03/competition/research_sizing/quant/run_adaptive_sizing.ps1 `
#       -Python <venv python> -Data <week04/data/overseas_validation> [-Night <capture.jsonl>] [-Candidate neutral_mgc2|aggressive_mgc3]
#
# -Candidate only PRINTS the commands that would run the contest with that fixed-size candidate config.
# This script never starts the live runner, never sends an order and never edits config/default.json or
# competition_day.ps1. Per-trade adaptive sizing is NOT available to the live runner (it orders
# config.risk.max_contracts for every entry); see competition_recommendation.md.
param(
    [string]$Python = 'python',
    [string]$Data = '',
    [string]$Night = '',
    [switch]$SkipTests,
    [ValidateSet('', 'neutral_mgc2', 'aggressive_mgc3')][string]$Candidate = ''
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
Set-Location $repo
$env:NH_ENV = 'DEMO'
if ($Data) { $env:NH_OVERSEAS_DATA = $Data }

function Step($name, [scriptblock]$body) {
    Write-Host "== $name"
    & $body
    if ($LASTEXITCODE -ne 0) { throw "step failed: $name (exit $LASTEXITCODE)" }
}

if (-not $SkipTests) {
    Step 'tests: sizing, final, quant, live strategy (no orders)' {
        & $Python -m pytest -q week03/competition/research_sizing week03/competition/tests
    }
}
$study = @('-X', 'utf8', '-m', 'week03.competition.research_sizing.quant.study')
if ($Night) { $study += @('--night', $Night) }
Step 'quant sizing study (audit first; offline)' { & $Python @study }
Step 'fixed-size candidate pre-checks (offline, NH snapshot of 2026-11-12 23:25 KST)' {
    & $Python -X utf8 -m week03.competition.research_sizing.final.candidates check
}
$audit = Get-Content 'week03/competition/research_sizing/quant/results/audit.json' -Raw | ConvertFrom-Json
Write-Host "== audit overall: $($audit.overall)"
if ($audit.overall -ne 'PASS') { throw 'audit failed: sizing results are not final' }

if ($Candidate) {
    $cfg = "week03/competition/research_sizing/final/candidates/$Candidate.json"
    Write-Host ''
    Write-Host "== commands for candidate $Candidate (NOT executed; needs the user's approval first)"
    Write-Host '   1) run the preparation steps of week03/competition/scripts/competition_day.ps1 (discovery, bar clock, history, research)'
    Write-Host "   2) $Python -X utf8 -m week03.competition preflight --config $cfg --clock <today clock.json>"
    Write-Host "   3) $Python -X utf8 -u -m week03.competition demo --config $cfg --roots MGC --edge-mode EXPERIMENTAL_DEMO --history <today history> --llm-env week04/.env --demo-orders"
    Write-Host '   A readiness file signed for config/default.json is refused under another config (READINESS_NOT_PASS_OR_CONFIG_CHANGED).'
}
Write-Host '== done (no NH call, no order)'
