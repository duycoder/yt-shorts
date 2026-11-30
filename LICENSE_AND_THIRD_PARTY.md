# Licensing & Third-Party Redistribution Notices

## Application License

AI Sports Shorts Generator (`ai-sports-shorts-generator`, version `0.1.0`) is developed as a local-first Windows desktop application for processing sports videos that the user owns or is explicitly authorized to edit.

Users remain solely responsible for verifying copyright ownership, tournament/broadcast permissions, music/audio licenses, platform community guidelines, and monetization eligibility. This application does **not** claim copyright clearance, platform-policy compliance, or monetization eligibility, and does **not** bypass DRM, authentication, or platform protections.

---

## Third-Party Components

### 1. FFmpeg & ffprobe (NOT Bundled)

- **Role:** Invoked externally as separate command-line processes (`ffmpeg`, `ffprobe` on `PATH`) for media inspection, highlight signal extraction, smart-tracking frame sampling, audio peak inspection, quality validation, and H.264/AAC MP4 rendering.
- **License:** FFmpeg is licensed under the **GNU Lesser General Public License (LGPL) version 2.1 or later**, with optional components (including `libx264` and certain filters) licensed under the **GNU General Public License (GPL) version 2 or later**.
- **Redistribution Policy:** **This package intentionally does NOT bundle FFmpeg or ffprobe binaries.** Distributing GPL-enabled FFmpeg builds (such as standard Windows builds containing `libx264`) alongside proprietary or incompatibly licensed binaries carries strict GPL source-distribution obligations. End users should install FFmpeg separately from an official distributor (for example, `winget install Gyan.FFmpeg` or official builds referenced at https://ffmpeg.org/download.html) and review the FFmpeg license terms applicable to their build (`ffmpeg -L`).
- If an organization later chooses to bundle FFmpeg in a custom installer, it must audit its FFmpeg build configuration (`ffmpeg -buildconf`) and comply in full with LGPLv2.1+ or GPLv2+/v3 source and notice obligations.

### 2. PySide6 / Qt for Python (LGPLv3 / GPLv3 / Commercial)

- **Role:** Desktop user interface, 2D preview canvases, PNG overlay rendering, and local media playback (`QtWidgets`, `QtGui`, `QtMultimedia`).
- **License:** PySide6 and Qt runtime libraries are dynamically linked and licensed under **LGPLv3** (or commercial Qt licensing where obtained). Users can replace the dynamically linked Qt/PySide6 shared libraries in the installation's `.venv` in accordance with LGPLv3 requirements.

### 3. Python Runtime & Standard Library

- **Role:** Python 3.12+ interpreter, SQLite (`sqlite3`), JSON, threading, and Windows DPAPI integration (`ctypes`).
- **License:** Python Software Foundation License Version 2 (PSF-2.0) and SQLite Public Domain dedication.
