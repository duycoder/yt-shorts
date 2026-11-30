<#
.SYNOPSIS
Per-user Windows installer/updater for AI Sports Shorts Generator.

.DESCRIPTION
Creates or updates an isolated Python 3.12+ virtual environment under
%LOCALAPPDATA%\AISportsShorts\app\, installs the bundled wheel, creates a
launcher script (AISportsShorts.cmd), and verifies whether FFmpeg/ffprobe
are available on PATH. User projects and settings are preserved during updates.
#>
[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "AISportsShorts\app"),
    [string]$PythonCmd = "py",
    [string]$FindLinks = "",
    [switch]$Offline
)

$ErrorActionPreference = "Stop"
$BundleRoot = $PSScriptRoot
$WheelDir = Join-Path $BundleRoot "wheelhouse"
$Wheel = Get-ChildItem -Path $WheelDir -Filter "ai_sports_shorts_generator-*.whl" | Select-Object -First 1
if (-not $Wheel) {
    throw "Could not find ai_sports_shorts_generator wheel in '$WheelDir'."
}

Write-Host "Installing AI Sports Shorts Generator into '$InstallRoot'..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
$VenvDir = Join-Path $InstallRoot ".venv"

if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
    if ($PythonCmd -eq "py") {
        & py -3.12 -m venv $VenvDir
    } else {
        & $PythonCmd -m venv $VenvDir
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python 3.12+ virtual environment." }
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$PipArgs = @("-m", "pip", "install", "--upgrade", "--force-reinstall")
if ($Offline) { $PipArgs += "--no-index" }
if ($FindLinks) { $PipArgs += @("--find-links", $FindLinks) }
$PipArgs += @("--find-links", $WheelDir, $Wheel.FullName)

& $VenvPython @PipArgs
if ($LASTEXITCODE -ne 0) { throw "Package installation failed." }

# Write convenient Windows launcher
$LauncherPath = Join-Path $InstallRoot "AISportsShorts.cmd"
$LauncherBody = @"
@echo off
setlocal
"%~dp0.venv\Scripts\pythonw.exe" -m sports_shorts.app.main %*
"@
Set-Content -Path $LauncherPath -Value $LauncherBody -Encoding ASCII

# Verify FFmpeg & ffprobe availability (not bundled for licensing compliance)
$Ffmpeg = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
$Ffprobe = Get-Command ffprobe.exe -ErrorAction SilentlyContinue
if (-not $Ffmpeg -or -not $Ffprobe) {
    Write-Warning "FFmpeg and/or ffprobe were not found on PATH. Install FFmpeg separately and add its bin folder to PATH before importing or rendering videos."
} else {
    Write-Host "[OK] Found FFmpeg at $($Ffmpeg.Source)" -ForegroundColor Green
}

Write-Host "[PASS] Installed successfully." -ForegroundColor Green
Write-Host "  Launch:    $LauncherPath"
Write-Host "  Uninstall: powershell -ExecutionPolicy Bypass -File `"$BundleRoot\uninstall_windows.ps1`""
