<#
.SYNOPSIS
Uninstalls AI Sports Shorts Generator cleanly on Windows.

.DESCRIPTION
Removes the installed virtual environment and launcher under %LOCALAPPDATA%\AISportsShorts\app\.
User project folders are NEVER touched. Pass -PurgeAppData to also remove settings, logs,
and Windows DPAPI encrypted secret files under %LOCALAPPDATA%\AISportsShorts\.
#>
[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "AISportsShorts\app"),
    [switch]$PurgeAppData
)

$ErrorActionPreference = "Stop"

if (Test-Path $InstallRoot) {
    Write-Host "Removing application installation at '$InstallRoot'..." -ForegroundColor Cyan
    Remove-Item -Recurse -Force $InstallRoot
    Write-Host "[OK] Application runtime removed." -ForegroundColor Green
} else {
    Write-Host "No installation found at '$InstallRoot'." -ForegroundColor Yellow
}

if ($PurgeAppData) {
    $AppDataRoot = Join-Path $env:LOCALAPPDATA "AISportsShorts"
    if (Test-Path $AppDataRoot) {
        Remove-Item -Recurse -Force $AppDataRoot
        Write-Host "[OK] Removed local settings, logs, and DPAPI secret store at '$AppDataRoot'." -ForegroundColor Green
    }
} else {
    Write-Host "Preserved local settings/logs and all user project folders." -ForegroundColor Gray
}
