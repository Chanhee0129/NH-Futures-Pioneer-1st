param(
    [Parameter(Mandatory=$true)][ValidateSet('Start','Stop','Status')][string]$Action,
    [Parameter(Mandatory=$true)][string]$RuntimeRoot
)
$ErrorActionPreference = 'Stop'
$localRoot = (Resolve-Path -LiteralPath $RuntimeRoot).Path
$localExe = Join-Path $localRoot 'ollama-v0.40.13\ollama.exe'
$stateFile = Join-Path $localRoot 'managed-server.json'

function Get-ManagedProcess {
    if (-not (Test-Path -LiteralPath $stateFile)) { return $null }
    $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
    $process = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    if ($null -eq $process) { return $null }
    if ($process.Path -ne $localExe -or $process.StartTime.ToUniversalTime().Ticks -ne $state.startTicks) {
        throw 'Recorded process identity changed; refusing to control it.'
    }
    return $process
}

if ($Action -eq 'Stop') {
    $process = Get-ManagedProcess
    if ($null -ne $process) {
        # Unload only this model, then stop only the recorded process.
        Invoke-RestMethod -Uri 'http://127.0.0.1:11435/api/generate' -Method Post -ContentType 'application/json' -Body '{"model":"qwen3:8b-q4_K_M","keep_alive":0}' -TimeoutSec 20 | Out-Null
        Stop-Process -Id $process.Id
        Write-Output 'Managed local server stopped.'
    } else { Write-Output 'No managed server is running.' }
    exit
}
if ($Action -eq 'Status') {
    Invoke-RestMethod -Uri 'http://127.0.0.1:11435/api/tags' -TimeoutSec 5 | ConvertTo-Json -Depth 8
    exit
}
if ($null -ne (Get-ManagedProcess)) { throw 'Managed server already running.' }
if (-not (Test-Path -LiteralPath $localExe)) { throw 'Pinned portable Ollama executable missing.' }
$probe = New-Object System.Net.Sockets.TcpClient
try {
    $task = $probe.ConnectAsync('127.0.0.1', 11435)
    try { $null = $task.Wait(1000) } catch {}
    if ($probe.Connected) { throw 'Port 11435 already occupied; no process will be replaced.' }
} finally { $probe.Dispose() }
$env:OLLAMA_HOST = '127.0.0.1:11435'
$env:OLLAMA_MODELS = Join-Path $localRoot 'models'
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_CONTEXT_LENGTH = '8192'
$env:OLLAMA_KEEP_ALIVE = '2m'
$process = Start-Process -FilePath $localExe -ArgumentList 'serve' -WorkingDirectory $localRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $localRoot 'server.stdout.log') -RedirectStandardError (Join-Path $localRoot 'server.stderr.log')
@{pid=$process.Id; startTicks=$process.StartTime.ToUniversalTime().Ticks} | ConvertTo-Json | Set-Content -LiteralPath $stateFile
Write-Output "Local server started on 127.0.0.1:11435 (PID $($process.Id)). Cloud disabled."
