# Starts a dedicated portable Ollama for Event-to-Alpha on 127.0.0.1:11437 (does not touch 11434/11435/11436).
# Runtime dir: set "ollama_runtime_dir" in event_to_alpha/configs/local.json (git-ignored).
$ErrorActionPreference = "Stop"
$E2A = Split-Path $PSScriptRoot -Parent
$local = Get-Content (Join-Path $E2A "configs\local.json") -Raw | ConvertFrom-Json
$rt = $local.ollama_runtime_dir
try { Invoke-RestMethod http://127.0.0.1:11437/api/version -TimeoutSec 3 | Out-Null; Write-Host "already running on 11437"; exit 0 } catch {}
$log = Join-Path $E2A "data_local\ollama"; New-Item -ItemType Directory -Force $log | Out-Null
$env:OLLAMA_HOST = "127.0.0.1:11437"; $env:OLLAMA_MODELS = "$rt\models"; $env:OLLAMA_NUM_PARALLEL = "2"
$env:OLLAMA_MAX_LOADED_MODELS = "1"; $env:OLLAMA_FLASH_ATTENTION = "1"; $env:OLLAMA_KV_CACHE_TYPE = "q8_0"; $env:OLLAMA_KEEP_ALIVE = "2h"
$p = Start-Process -FilePath "$rt\ollama-v0.40.13\ollama.exe" -ArgumentList "serve" -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput "$log\stdout.log" -RedirectStandardError "$log\stderr.log"
"$($p.Id)" | Set-Content "$log\server.pid"
for ($i = 0; $i -lt 30; $i++) { Start-Sleep 1; try { Invoke-RestMethod http://127.0.0.1:11437/api/version -TimeoutSec 2 | Out-Null; break } catch {} }
Write-Host "LLM server pid $($p.Id) on 11437"
