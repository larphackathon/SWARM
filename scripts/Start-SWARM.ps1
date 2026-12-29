<#
.SYNOPSIS
Start SWARM on this PC and open it in your browser. Do not open this file: double-click "Start SWARM" in the folder above.
.DESCRIPTION
Windows blocks a downloaded script that is opened directly. "Start SWARM.cmd" runs it with permission.
Listens on 127.0.0.1 only. The browser opens with a one-time link that unlocks
the page. Keep this window open while you use SWARM and press Ctrl+C to stop.
Does not start Muse, Ollama or FreeLLMAPI.
#>
param(
    [int]$Port = 8780,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
# Asks each candidate for its version. The Windows Store placeholder also answers to "python",
# and what it writes to the error stream must not end this script.
function Find-Python {
    foreach ($name in (Join-Path $env:LOCALAPPDATA "Python\bin\python.exe"), "py", "python") {
        if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { continue }
        $ErrorActionPreference = "Continue"
        try { $found = & $name -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null } catch { $found = $null }
        if ($LASTEXITCODE -eq 0 -and $found) { return "$found".Trim() }
    }
}
$Python = Find-Python
if (-not $Python) {
    Write-Host "SWARM needs Python 3.11 or newer, and it was not found on this PC." -ForegroundColor Red
    Write-Host "1. Install it from https://www.python.org/downloads/"
    Write-Host "2. Start SWARM again."
    exit 1
}
$UiScript = Join-Path $RepoRoot "scripts\auto_swarm_ui.py"

foreach ($needed in $Python, $UiScript) {
    if (-not (Test-Path $needed)) {
        Write-Host "SWARM cannot start because this file is missing: $needed" -ForegroundColor Red
        exit 1
    }
}

# One SWARM for each folder, because two would write the same records.
$key = $RepoRoot.ToLowerInvariant() -replace "[^a-z0-9]", "_"
$mutex = New-Object System.Threading.Mutex($false, ("Local\SWARM_" + $key.Substring([Math]::Max(0, $key.Length - 200))))
try { $mine = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $mine = $true }
if (-not $mine) {
    Write-Host "SWARM is already open from this folder. Use its browser tab, or the link in its window." -ForegroundColor Yellow
    exit 3
}

# An update that was cut off, for example by a power failure: the files before it go back.
$Update = Join-Path $RepoRoot ".agent-runtime\update"
if (Test-Path -LiteralPath "$Update\unfinished") {
    Get-ChildItem -LiteralPath "$Update\before" -Force | Copy-Item -Destination $RepoRoot -Recurse -Force
    Remove-Item -LiteralPath "$Update\unfinished"
    Write-Host "An update was cut off, so the version before it is back." -ForegroundColor Yellow
}

# Another program, or a SWARM in another folder, may use the port. Then take the next free one.
if (-not $PSBoundParameters.ContainsKey("Port")) {
    foreach ($try in $Port..($Port + 9)) {
        $probe = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $try)
        $probe.ExclusiveAddressUse = $true
        try { $probe.Start(); $probe.Stop() } catch { continue }
        if ($try -ne $Port) { Write-Host "Port $Port is in use, perhaps by another SWARM. This one uses port $try." -ForegroundColor Yellow }
        $Port = $try
        break
    }
}

$env:PYTHONUNBUFFERED = "1"
$env:PYTHONIOENCODING = "utf-8"
$arguments = @($UiScript, "$Port")
if (-not $NoBrowser) { $arguments += "--open" }

Push-Location $RepoRoot
# SWARM ends with 75 after an update, and then the new version starts in this window.
$env:SWARM_RESTART = "1"
try { do { & $Python @arguments; $code = $LASTEXITCODE } while ($code -eq 75) } finally { Pop-Location; $mutex.ReleaseMutex() }
exit $code
