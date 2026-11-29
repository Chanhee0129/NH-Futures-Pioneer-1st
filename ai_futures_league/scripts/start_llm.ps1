# Starts the dedicated local Qwen3-8B server (portable Ollama) on 127.0.0.1:11436 if it is not running.
. "$PSScriptRoot\_common.ps1"
$local = Get-Content (Join-Path $AFL "configs\local.json") -Raw | ConvertFrom-Json
$rt = $local.ollama_runtime_dir
if (-not $rt -or -not (Test-Path $rt)) { throw "set ollama_runtime_dir in ai_futures_league\configs\local.json" }
try { Invoke-RestMethod http://127.0.0.1:11436/api/version -TimeoutSec 3 | Out-Null; Write-Host "LLM server already running on 11436"; exit 0 } catch {}
$log = Join-Path $AFL "runtime\ollama"; New-Item -ItemType Directory -Force $log | Out-Null
$env:OLLAMA_HOST = "127.0.0.1:11436"; $env:OLLAMA_MODELS = "$rt\models"; $env:OLLAMA_NUM_PARALLEL = "3"
$env:OLLAMA_MAX_LOADED_MODELS = "1"; $env:OLLAMA_FLASH_ATTENTION = "1"; $env:OLLAMA_KV_CACHE_TYPE = "q8_0"; $env:OLLAMA_KEEP_ALIVE = "4h"
$p = Start-Process -FilePath "$rt\ollama-v0.40.13\ollama.exe" -ArgumentList "serve" -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput "$log\stdout.log" -RedirectStandardError "$log\stderr.log"
"$($p.Id)" | Set-Content "$log\server.pid"
for ($i = 0; $i -lt 20; $i++) { Start-Sleep 1; try { Invoke-RestMethod http://127.0.0.1:11436/api/version -TimeoutSec 2 | Out-Null; break } catch {} }
Write-Host "LLM server pid $($p.Id) on 11436 (log: $log)"
