# Shared helpers for AI Futures League scripts (Windows PowerShell 5.1+).
$ErrorActionPreference = "Stop"
$AFL = Split-Path -Parent $PSScriptRoot          # ...\ai_futures_league
$REPO = Split-Path -Parent $AFL                  # repository root
$PY = Join-Path $AFL ".venv\Scripts\python.exe"
if (-not (Test-Path $PY)) { throw "venv missing: run  python -m venv ai_futures_league\.venv; ai_futures_league\.venv\Scripts\python.exe -m pip install -r ai_futures_league\requirements.txt" }
function Invoke-League { param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
  Push-Location $REPO
  try { & $PY -X utf8 -u -m ai_futures_league.league_manager @Rest; $script:LASTCODE = $LASTEXITCODE } finally { Pop-Location }
}
