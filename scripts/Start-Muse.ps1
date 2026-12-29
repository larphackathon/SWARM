[CmdletBinding()]
param(
    [string]$ServerPath = '%LOCALAPPDATA%\OperaIntelligence\engines\llama.cpp@b11612-80b5c5c2\llama-server.exe',
    [string]$ModelPath = '%USERPROFILE%\models\Muse-Glimmer-30B\Muse-Glimmer-30B-KQuant-17GB-Q4_K_M.gguf',
    [ValidateRange(1024, 4096)][int]$ContextSize = 2048,
    [ValidateRange(1, 20)][int]$GpuLayers = 12,
    [ValidateRange(1024, 65535)][int]$Port = 8082
)

$ErrorActionPreference = 'Stop'
$ServerPath = [Environment]::ExpandEnvironmentVariables($ServerPath)
$ModelPath = [Environment]::ExpandEnvironmentVariables($ModelPath)
$expectedSha256 = '4cc57c0f51040a226e5a72cc47b7613f7772950e460a665f7083de89f183f60e'
$minimumBuild = 10353
$minimumRamMiB = 14336
$minimumGpuMiB = 6144

if (-not (Test-Path -LiteralPath $ServerPath -PathType Leaf)) {
    throw 'The configured llama-server.exe was not found. No runtime was installed.'
}
if (-not (Test-Path -LiteralPath $ModelPath -PathType Leaf)) {
    throw 'The complete Muse GGUF is not present. Wait for the manual download to finish.'
}
if ((Get-Item -LiteralPath $ModelPath).Length -lt 16000000000) {
    throw 'The Muse GGUF is smaller than the published 16.8 GB artifact.'
}

$actualSha256 = (Get-FileHash -LiteralPath $ModelPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualSha256 -ne $expectedSha256) {
    throw 'Muse SHA-256 does not match the publisher artifact. Refusing to launch.'
}

$versionOutput = (& cmd.exe /d /c "`"$ServerPath`" --version 2>&1" | Out-String)
if ($LASTEXITCODE -ne 0 -or $versionOutput -notmatch 'build\s+(\d+)') {
    throw 'Could not verify the llama.cpp build number. Refusing to launch.'
}
$build = [int]$Matches[1]
if ($build -lt $minimumBuild) {
    throw "llama.cpp build $build is older than required build $minimumBuild. Refusing to launch."
}

$devices = (& cmd.exe /d /c "`"$ServerPath`" --list-devices 2>&1" | Out-String)
if ($LASTEXITCODE -ne 0 -or $devices -notmatch 'Vulkan\d+: NVIDIA GeForce RTX 5060 Laptop GPU') {
    throw 'The expected NVIDIA Vulkan device is unavailable in this runtime. Refusing to launch.'
}

if (-not ('SwarmMuseMemoryStatus' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class SwarmMuseMemoryStatus
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]
    public sealed class MEMORYSTATUSEX
    {
        public uint dwLength;
        public uint dwMemoryLoad;
        public ulong ullTotalPhys;
        public ulong ullAvailPhys;
        public ulong ullTotalPageFile;
        public ulong ullAvailPageFile;
        public ulong ullTotalVirtual;
        public ulong ullAvailVirtual;
        public ulong ullAvailExtendedVirtual;

        public MEMORYSTATUSEX()
        {
            dwLength = (uint)Marshal.SizeOf(typeof(MEMORYSTATUSEX));
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool GlobalMemoryStatusEx([In, Out] MEMORYSTATUSEX status);
}
'@
}
$memory = [SwarmMuseMemoryStatus+MEMORYSTATUSEX]::new()
if (-not [SwarmMuseMemoryStatus]::GlobalMemoryStatusEx($memory)) {
    throw 'Available system RAM could not be measured. Refusing to launch.'
}
$availableRamMiB = [math]::Floor([double]$memory.ullAvailPhys / 1MB)
if ($availableRamMiB -lt $minimumRamMiB) {
    throw "Only $availableRamMiB MiB RAM is available; at least $minimumRamMiB MiB is required. Refusing to launch."
}

$nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if (-not $nvidiaSmi) { throw 'nvidia-smi is unavailable; GPU headroom cannot be checked.' }
$gpuText = (& $nvidiaSmi.Source --query-gpu=memory.free --format=csv,noheader,nounits 2>$null | Select-Object -First 1)
$gpuFreeMiB = 0
if (-not [int]::TryParse(([string]$gpuText).Trim(), [ref]$gpuFreeMiB) -or $gpuFreeMiB -lt $minimumGpuMiB) {
    throw "GPU free memory is unknown or below $minimumGpuMiB MiB. Refusing to launch."
}

$listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -gt 0) { throw "Port $Port is already listening. Refusing to launch." }

Write-Host "Muse preflight passed: llama.cpp build $build, Vulkan RTX 5060, RAM ${availableRamMiB} MiB, GPU ${gpuFreeMiB} MiB, verified SHA-256."
Write-Host "Starting on 127.0.0.1:$Port with context $ContextSize, one slot, and $GpuLayers Vulkan-offloaded layers. Press Ctrl+C for graceful shutdown."
& $ServerPath --model $ModelPath --host 127.0.0.1 --port $Port `
    --alias Muse-Glimmer-30B-KQuant-17GB-Q4_K_M --ctx-size $ContextSize `
    --parallel 1 --device Vulkan0 --gpu-layers $GpuLayers --fit off --jinja
exit $LASTEXITCODE


