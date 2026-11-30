<#
.SYNOPSIS
Reproducible Windows release builder for AI Sports Shorts Generator.

.DESCRIPTION
Builds a clean Python wheel and assembles a self-contained Windows release folder
(dist\AISportsShorts-<version>-win64\) containing the wheel, install/uninstall scripts,
documentation, license/FFmpeg redistribution notices, and SHA256SUMS.txt.

FFmpeg binaries are intentionally NOT bundled to avoid LGPL/GPL redistribution conflicts.

Optional flags:
  -StandaloneExe     Also run PyInstaller using packaging\ai_sports_shorts.spec if installed.
  -SignThumbprint    Sign generated executable(s) via signtool.exe using an installed cert thumbprint.
#>
[CmdletBinding()]
param(
    [string]$PythonExe = ".\.venv\Scripts\python.exe",
    [switch]$StandaloneExe,
    [string]$SignThumbprint = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot

try {
    if (-not (Test-Path $PythonExe)) {
        throw "Python interpreter not found at '$PythonExe'. Create .venv or pass -PythonExe."
    }

    $Version = (& $PythonExe -c "import sys; sys.path.insert(0, 'src'); import sports_shorts; print(sports_shorts.__version__)").Trim()
    if (-not $Version) {
        throw "Could not read sports_shorts.__version__."
    }

    Write-Host "=== Building AI Sports Shorts Generator v$Version (Windows) ===" -ForegroundColor Cyan

    # 1. Compile check
    & $PythonExe -m compileall -q src tests
    if ($LASTEXITCODE -ne 0) { throw "Bytecode compilation failed." }

    # 2. Prepare clean dist bundle folder
    $DistRoot = Join-Path $RepoRoot "dist"
    $BundleName = "AISportsShorts-$Version-win64"
    $BundleDir = Join-Path $DistRoot $BundleName
    $WheelDir = Join-Path $BundleDir "wheelhouse"
    if (Test-Path $BundleDir) { Remove-Item -Recurse -Force $BundleDir }
    New-Item -ItemType Directory -Force -Path $WheelDir | Out-Null

    # 3. Build PEP 427 wheel deterministically using zero-dependency stdlib builder
    & $PythonExe (Join-Path $RepoRoot "packaging\build_wheel.py") $WheelDir
    if ($LASTEXITCODE -ne 0) {
        throw "Wheel build failed."
    }

    # Verify presets JSON files are inside the built wheel
    $WheelFile = Get-ChildItem -Path $WheelDir -Filter "ai_sports_shorts_generator-*.whl" | Select-Object -First 1
    if (-not $WheelFile) { throw "Expected wheel file was not created in $WheelDir." }
    & $PythonExe -c "import zipfile, sys; z = zipfile.ZipFile(sys.argv[1]); presets = [n for n in z.namelist() if n.endswith('.json') and 'styles/presets/' in n]; assert len(presets) >= 10, f'Missing presets in wheel: {presets}'; print(f'[OK] Wheel verified with {len(presets)} bundled style presets.')" $WheelFile.FullName
    if ($LASTEXITCODE -ne 0) { throw "Wheel preset verification failed." }

    # 4. Copy release scripts and documentation (never bundle FFmpeg binaries)
    Copy-Item (Join-Path $RepoRoot "packaging\install_windows.ps1") (Join-Path $BundleDir "install_windows.ps1")
    Copy-Item (Join-Path $RepoRoot "packaging\uninstall_windows.ps1") (Join-Path $BundleDir "uninstall_windows.ps1")
    Copy-Item (Join-Path $RepoRoot "README.md") (Join-Path $BundleDir "README.md")
    Copy-Item (Join-Path $RepoRoot "CHANGELOG.md") (Join-Path $BundleDir "CHANGELOG.md")
    Copy-Item (Join-Path $RepoRoot "LICENSE_AND_THIRD_PARTY.md") (Join-Path $BundleDir "LICENSE_AND_THIRD_PARTY.md")
    Copy-Item (Join-Path $RepoRoot "requirements.txt") (Join-Path $BundleDir "requirements.txt")
    New-Item -ItemType Directory -Force -Path (Join-Path $BundleDir "docs") | Out-Null
    Copy-Item (Join-Path $RepoRoot "docs\RELEASE_GUIDE.md") (Join-Path $BundleDir "docs\RELEASE_GUIDE.md")

    # 5. Optional PyInstaller standalone exe build
    if ($StandaloneExe) {
        $PyInstaller = Join-Path (Split-Path $PythonExe -Parent) "pyinstaller.exe"
        if (-not (Test-Path $PyInstaller)) {
            throw "PyInstaller not found at '$PyInstaller'. Install PyInstaller explicitly before using -StandaloneExe."
        }
        & $PyInstaller --noconfirm --clean --distpath (Join-Path $BundleDir "standalone") (Join-Path $RepoRoot "packaging\ai_sports_shorts.spec")
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

        $ExePath = Join-Path $BundleDir "standalone\AISportsShorts\AISportsShorts.exe"
        if ($SignThumbprint -and (Test-Path $ExePath)) {
            $SignTool = Get-Command signtool.exe -ErrorAction SilentlyContinue
            if (-not $SignTool) {
                throw "signtool.exe not found on PATH; cannot sign executable."
            }
            & $SignTool.Source sign /sha1 $SignThumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $ExePath
            if ($LASTEXITCODE -ne 0) { throw "Code signing failed." }
            Write-Host "[OK] Signed $ExePath" -ForegroundColor Green
        } elseif (Test-Path $ExePath) {
            Write-Warning "Built UNSIGNED executable ($ExePath). Windows SmartScreen will display an unknown publisher warning until signed with a valid code-signing certificate."
        }
    } else {
        Write-Host "[INFO] Built reproducible wheel + Windows installer bundle (unsigned; see docs\RELEASE_GUIDE.md for signing & SmartScreen notes)." -ForegroundColor Yellow
    }

    # 6. Write SHA256SUMS.txt manifest (UTF-8 without BOM for standard sha256sum compatibility)
    $ManifestLines = @(Get-ChildItem -Path $BundleDir -Recurse -File | Sort-Object FullName | ForEach-Object {
        $Hash = (Get-FileHash -Algorithm SHA256 -Path $_.FullName).Hash.ToLowerInvariant()
        $Rel = $_.FullName.Substring($BundleDir.Length + 1).Replace("\", "/")
        "$Hash  $Rel"
    })
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines((Join-Path $BundleDir "SHA256SUMS.txt"), [string[]]$ManifestLines, $Utf8NoBom)

    # 7. Create portable zip archive (works cleanly in both interactive and headless CI terminals)
    $ZipPath = Join-Path $DistRoot "$BundleName.zip"
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
    & $PythonExe -c "import shutil, sys; shutil.make_archive(sys.argv[1], 'zip', root_dir=sys.argv[2], base_dir=sys.argv[3])" (Join-Path $DistRoot $BundleName) $DistRoot $BundleName
    if ($LASTEXITCODE -ne 0) { throw "Zip archive creation failed." }

    Write-Host "[PASS] Release bundle ready:" -ForegroundColor Green
    Write-Host "  Folder: $BundleDir"
    Write-Host "  Zip:    $ZipPath"
}
finally {
    Pop-Location
}
