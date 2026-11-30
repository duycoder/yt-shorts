# Release Guide — AI Sports Shorts Generator (v0.1.0)

## 1. Supported Platforms & Requirements

- **Operating System:** Windows 10 (64-bit) or Windows 11 (64-bit)
- **Python:** Python 3.12 or newer (for wheel/installer distribution; not required at runtime if built with `-StandaloneExe`)
- **Required External Toolchain:** FFmpeg and `ffprobe` installed locally and available on `PATH` (tested with FFmpeg/ffprobe `9.0.2`)
- **Python GUI Runtime:** PySide6 `>=6.7,<7` (tested with `6.12.0`)
- **File System:** Local NTFS drive recommended for export destinations (required for atomic no-overwrite hard-link publishing)

---

## 2. Installation, Updating & Uninstalling

### Option A — Windows Release Bundle (Recommended)
1. Extract `AISportsShorts-0.1.0-win64.zip`.
2. Verify integrity if desired against `SHA256SUMS.txt`.
3. Install FFmpeg if not already on `PATH` (e.g., `winget install Gyan.FFmpeg`) and restart PowerShell.
4. Run the per-user installer from the extracted folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_windows.ps1
   ```
5. Launch the app via `%LOCALAPPDATA%\AISportsShorts\app\AISportsShorts.cmd`.

### Option B — Developer / Editable Install from Source
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m sports_shorts.app.main
```

### Updating
Re-run `install_windows.ps1` from a newer release folder. Your existing project folders (`project.sqlite3`, edits, styles, revisions, batch queues) and `%LOCALAPPDATA%\AISportsShorts\settings.json` are preserved. Older SQLite schemas (v1/v2) migrate atomically to v3 on open.

### Uninstalling
Run:
```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall_windows.ps1
```
This removes `%LOCALAPPDATA%\AISportsShorts\app\` while preserving your project folders, settings, and logs. Pass `-PurgeAppData` to also delete `%LOCALAPPDATA%\AISportsShorts\` (settings, logs, and encrypted DPAPI secrets).

---

## 3. Code Signing & Unsigned Build Warnings

- Running `packaging\build_windows_release.ps1` without `-SignThumbprint` produces an **unsigned** package.
- On Windows 10/11, running unsigned PowerShell scripts or unsigned PyInstaller `.exe` binaries may trigger **Windows Defender SmartScreen** ("Windows protected your PC / Unknown publisher") or PowerShell execution-policy prompts.
- To produce a signed standalone executable for public distribution, install PyInstaller in a clean build environment, install an Authenticode code-signing certificate, and run:
  ```powershell
  .\packaging\build_windows_release.ps1 -StandaloneExe -SignThumbprint <CERT_SHA1_THUMBPRINT>
  ```

---

## 4. FFmpeg Setup & Licensing Notes

- **FFmpeg is not bundled** with this application. See [LICENSE_AND_THIRD_PARTY.md](../LICENSE_AND_THIRD_PARTY.md) for full LGPLv2.1+ / GPLv2+ redistribution obligations.
- Verify FFmpeg & `ffprobe` are visible before launching:
  ```powershell
  ffmpeg -version
  ffprobe -version
  ```
- Hardware encoding (`h264_nvenc`, `h264_qsv`, `h264_amf`) is probed live before use and automatically falls back to CPU `libx264` if unavailable or if a hardware encode errors at runtime.

---

## 5. Supported Input Formats & Output Profile

- **Inputs:** Any local video readable by your installed `ffprobe`/FFmpeg and Qt Multimedia backend — typically `.mp4`, `.mov`, `.mkv`, `.webm`, `.m4v`, `.avi`, `.wmv`, `.mpg`, `.mpeg` (H.264/AVC, HEVC/H.265, VP9, AV1 video; AAC, Opus, MP3, PCM audio, or video-only).
- **Outputs:** H.264 (`yuv420p`) video + AAC (`160 kbps`, when audio is present) in `.mp4` with `+faststart`, defaulting to `1080×1920` (9:16 vertical) with `16:9`, `1:1`, and source-ratio options.
- **4K / 60-Minute Footage:** Fast input keyframe seeking (`-ss`/`-t` before `-i`), streaming O(1)-RAM highlight extraction, quarter-res background blur proxy, and configurable Qt preview proxy resolution (`360p`–`1080p`, default `720p`) keep long high-resolution matches responsive.

---

## 6. Known Limitations by Sport & Detector

All detectors in v0.1.0 are **local visual and audio heuristics** — not trained deep-learning sport-action models, ball trackers, or OCR engines:

| Sport / Subsystem | What IS Implemented | Known Limitations (Not Implemented) |
|---|---|---|
| **Highlight Analysis** (General, Badminton, Football, Basketball, Tennis) | Low-res (`128×72`) frame-difference motion, motion acceleration, scene changes, relative audio energy peaks, sport-tuned heuristic weights | No shuttlecock/ball tracking, player pose/action recognition, goal/point/score detection, OCR, crowd classification, or speech/commentary recognition. Scores are ranking aids for human review, not probabilities. |
| **Smart Composition & Tracking** | Cluster-based motion tracking (`motion-centroid-v2`) with sport framing policies, look-ahead, deadzone, velocity limits, low-confidence fallback | Tracks dominant motion rather than a specific jersey/player or tiny fast ball/shuttle; use Manual Keyframes or Fit with Background when wide court context matters. |
| **Broadcast Scoreboard Protection** | Static high-contrast corner/banner heuristic (`static-overlay-heuristic-v1`) + manual protected region box | Does not perform OCR or identify animated/moving graphics; always confirm the protected box in Composition Preview. |
| **Titles & Captions** | User-entered text, local `.srt`/`.vtt` import, safe-area clamping, scoreboard collision avoidance | No bundled speech-to-text transcription; player/team identity labels require explicit user verification (`verified_by_user=True`). |
| **Reference Style Analysis** | Bounded (`<=60 s`) sampling of cut cadence, color stats, overlay bands, audio loudness | Does not identify exact font families or clone copyrighted visuals, logos, or audio. |
| **Live Timeline Preview** | Proxy-resolution (`<=720p` default) unified EDL preview with audio/frame sync and overlay plates | Crossfades, speed ramps, freeze-frame holds, EBU R128 loudness normalization, and sidechain music ducking are rendered accurately at FFmpeg export and disclosed in the preview banner. |
| **Export Quality Validation** | 10-point technical validation (container, codec, resolution, duration/FPS, A/V sync, black/freeze scan, audio peak clipping, assets, safe areas, crop bounds) | Verifies technical media health only; automated checks cannot guarantee editorial or creative quality. |

---

## 7. Privacy, Security & External AI Processing

- **Local-First Default:** Phases 1–8 execute 100% locally. Source videos, transcripts, and extracted frames are **never** uploaded to external services unless you explicitly opt in under **Settings & Diagnostics → Privacy & Secrets** (off by default).
- **Secrets Protection:** Optional API keys are encrypted per-user with **Windows DPAPI** (`CryptProtectData`) under `%LOCALAPPDATA%\AISportsShorts\secrets.dpapi.json` — never stored in plaintext or inside project folders.
- **Log Redaction:** Application logs (`%LOCALAPPDATA%\AISportsShorts\logs\application.jsonl`) automatically scrub API keys, bearer tokens, passwords, and URL query strings, and omit private source media paths.
- **Anonymized Telemetry:** Local performance metrics (`metrics.jsonl`) record timings, resolutions, encoder name, and RSS memory only — zero file paths, titles, captions, or video content.
- **No Shell Injection:** All FFmpeg/`ffprobe` invocations use `subprocess` argument arrays (`shell=False`).

---

## 8. Authorized Content & Copyright Reminder

Process only videos, reference clips, and background music that you own or have explicit legal authorization to use. URL validation runs offline with no network requests and no built-in URL downloader. This application does **not** bypass DRM, authentication, or platform protections and makes **no** claim of copyright clearance, platform-policy compliance, or monetization eligibility.

---

## 9. Troubleshooting

| Symptom | Cause & Action |
|---|---|
| **Black video preview on Windows while time advances** | On some Windows GPUs, Qt's hardware texture conversion fails to present video frames. The app sets `QT_DISABLE_HW_TEXTURES_CONVERSION=1` automatically on Windows unless you override it in your environment. |
| **`FFmpeg / ffprobe was not found`** | Install FFmpeg, add its `bin` folder to your Windows `PATH`, and restart the application. Verify in **Settings & Diagnostics → Diagnostics & Recovery**. |
| **`The output folder does not support safe no-overwrite publishing`** | Choose a local NTFS folder (network shares or FAT32/exFAT volumes may not support `os.link` atomic no-overwrite publishing). |
| **Moved or renamed source videos show `MISSING FILE`** | Open **Settings & Diagnostics → Diagnostics & Recovery**, select the missing source, and click **Relink Selected Missing Source…**. |
| **Hardware encoder fails or stalls** | Open **Settings & Diagnostics → Performance & Encoders** and switch **Video encoder** to **CPU only (`libx264`)**. Hardware failures also fall back to CPU automatically during export. |
| **Project database refuses to open** | `ProjectRepository.open` runs `PRAGMA quick_check` on open. Restore `project.sqlite3` from backup if disk corruption occurred; WAL journaling protects against normal abrupt shutdowns. |
