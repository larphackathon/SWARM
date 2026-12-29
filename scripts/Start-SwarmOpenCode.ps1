[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = (& py -c 'import sys; print(sys.executable)').Trim()
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Python was not found through py.'
}
if (-not (Get-Command claude.cmd -ErrorAction SilentlyContinue)) {
    throw 'Claude Code CLI was not found on PATH.'
}
$opencode = (Get-Command opencode.cmd -ErrorAction Stop).Source
$previousToken = $env:SWARM_CLAUDE_BRIDGE_TOKEN
$bytes = [byte[]]::new(32)
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$env:SWARM_CLAUDE_BRIDGE_TOKEN = [Convert]::ToBase64String($bytes)
$bridge = $null
try {
    $bridge = Start-Process -FilePath $python -ArgumentList @('scripts\swarm_claude_bridge.py') `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        if ($bridge.HasExited) { throw 'The Claude bridge exited. Port 8765 may be in use.' }
        try {
            $null = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/v1/models' `
                -Headers @{ Authorization = "Bearer $env:SWARM_CLAUDE_BRIDGE_TOKEN" } -TimeoutSec 1
            $ready = $true
            break
        } catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $ready) { throw 'The Claude bridge did not become ready.' }
    Push-Location $root
    try { & $opencode --standalone $root } finally { Pop-Location }
} finally {
    if ($bridge -and -not $bridge.HasExited) { Stop-Process -Id $bridge.Id }
    $env:SWARM_CLAUDE_BRIDGE_TOKEN = $previousToken
}
