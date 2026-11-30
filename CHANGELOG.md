# Changelog

All notable changes to **AI Sports Shorts Generator** are documented in this file.

## [0.1.0] — 2026-11-28

First complete local-first Windows desktop release covering Phases 1 through 8.

### Added
- **Phase 1 — Foundation & Ingestion:** Project folder creation/reopening with SQLite persistence (`project.sqlite3`), safe `ffprobe` inspection with timeouts and cancellation, SHA-256 source identity without altering source files, offline YouTube URL syntax validation requiring explicit authorization attestation, Qt Multimedia local playback/seeking, and structured JSON-lines logging.
- **Phase 2 — Highlight Detection:** Local low-resolution visual motion + audio energy highlight analysis via FFmpeg; General, Badminton, Football, Basketball, and Tennis heuristic weight profiles with explicit unsupported-detector disclosures; candidate review list and timeline with loop playback, boundary editing, missed-moment entry, merge/split, and non-destructive reruns.
- **Phase 3 — Automatic Clip Generation:** Validated EDL planning for Combined, One-per-Highlight, and Multiple-Shorts modes with pre/post-roll, segment duration bounds, and explicit overlap policies; cancellable FFmpeg H.264/AAC rendering with staged atomic hard-link publication (no silent overwrites) and export history persistence (SQLite schema v3).
- **Phase 4 — Smart Video Composition:** Resolution-independent normalized crop geometry (`9:16` 1080×1920 default, `16:9`, `1:1`, source ratio); 5 framing modes (Smart Tracking, Broadcast-Aware, Center Crop, Fit with Background blur/solid, Manual Keyframes); `motion-centroid-v2` cluster tracker with sport policies, deadzone, look-ahead, velocity limits, and low-confidence fallback; `static-overlay-heuristic-v1` broadcast scoreboard protection; balanced $O(\log N)$ FFmpeg crop expressions with pixel-verified preview-render parity.
- **Phase 5 — Editing & Effects Engine:** 11 typed, validated, toggleable, resettable editing operations (Cut, Transition, Zoom, SpeedChange, FreezeFrame, TextOverlay, CaptionTrack, AudioGain, AudioFade, MusicTrack, ColorAdjustment); `.srt`/`.vtt` caption import; safe-area & scoreboard collision avoidance; synchronized `xfade`/`acrossfade`, `setpts`/`atempo`, `tpad`/`anullsrc`, and `loudnorm` + sidechain ducking; live Before/After preview; FFmpeg `astats` audio peak checks.
- **Phase 6 — Multi-Style Engine & 4K/60-Minute Performance Tuning:** 10 versioned JSON style presets (`styles/presets/*.json`, v0→v1 migration), custom style CRUD/import/export/reset, bounded-window (`<=60 s`) authorized Reference Style Analysis, local Auto Style recommender, Style Gallery UI, and comprehensive 4K/60-minute performance optimizations (fast `-ss`/`-t` input seeks, streaming O(1)-RAM highlight decode, quarter-res background blur proxy, bounded `<=1280×720` Qt preview frames, fast large-file integrity checks).
- **Phase 7 — Preview, Timeline Editing & Batch Production:** Multi-segment timeline editor (reorder, trim, split, merge, remove, replace, regenerate, per-segment effects toggle, title editing), bounded Undo/Redo, immutable numbered revisions, unified proxy preview with honest limitation disclosures, safe collision-resistant export naming templates, and persistent bounded-concurrency batch render queue with crash/restart recovery.
- **Phase 8 — Quality, Performance, Security & Release:**
  - 10-point post-export `ExportQualityValidator` (container/codec, resolution/aspect ratio, duration/FPS, audio presence & A/V sync drift, black/frozen frame scan, audio peak clipping, missing assets, overlay safe areas, unintended crop loss, file size/finalization).
  - Live hardware encoder auto-detection (`h264_nvenc`, `h264_qsv`, `h264_amf`) with verified runtime probe and automatic `libx264` CPU fallback.
  - Configurable runtime resource limits (preview proxy resolution, memory budget, concurrent renders, encoder preference, opt-in external AI flag) and anonymized local performance metrics (`metrics.jsonl`).
  - SQLite WAL crash durability, `PRAGMA quick_check` / `foreign_key_check` integrity checks, moved-folder `root_path` synchronization, and missing-source relinking in the new **Settings, Privacy & Diagnostics** dialog.
  - OS-protected Windows DPAPI secret storage (`OsSecretStore`) and automatic log secret/query-string redaction (`redact_sensitive_text`).
  - Reproducible Windows wheel/installer packaging scripts, PyInstaller spec, licensing/FFmpeg notices, and full release documentation.
