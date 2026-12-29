[CmdletBinding()]
param(
    [string]$ServerPath = (Join-Path $env:LOCALAPPDATA 'OperaIntelligence\engines\llama.cpp@b11612-80b5c5c2\llama-server.exe'),
    [string]$ModelPath = (Join-Path $HOME 'models\Qwen3.5-9B\Qwen_Qwen3.5-9B-Q4_K_M.gguf')
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $ServerPath -PathType Leaf)) { throw "Server not found: $ServerPath" }
if (-not (Test-Path -LiteralPath $ModelPath -PathType Leaf)) { throw "Model not found: $ModelPath" }

$client = [System.Net.Sockets.TcpClient]::new()
try {
    $connection = $client.ConnectAsync('127.0.0.1', 8081)
    $listening = $connection.Wait(1000) -and $client.Connected
} catch {
    $listening = $false
} finally {
    $client.Dispose()
}
if ($listening) { throw 'Port 8081 is already in use. Check /v1/models before starting another server.' }

& $ServerPath --model $ModelPath --host 127.0.0.1 --port 8081 --alias Qwen3.5-9B --ctx-size 16384 --parallel 1 --fit on
exit $LASTEXITCODE
