# -*- mode: python ; coding: utf-8 -*-
"""Optional reproducible PyInstaller spec for AI Sports Shorts Generator (Windows one-dir build).

FFmpeg and ffprobe binaries are intentionally NOT bundled. See LICENSE_AND_THIRD_PARTY.md.
"""

from pathlib import Path

repo_root = Path(SPECPATH).resolve().parent

a = Analysis(
    [str(repo_root / "src" / "sports_shorts" / "app" / "main.py")],
    pathex=[str(repo_root / "src")],
    binaries=[],
    datas=[
        (str(repo_root / "src" / "sports_shorts" / "styles" / "presets" / "*.json"), "sports_shorts/styles/presets"),
    ],
    hiddenimports=[
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AISportsShorts",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="AISportsShorts",
)
