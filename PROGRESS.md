# Progress

## Current phase

**Phase 8 — Quality, Performance, Security & Release: complete (v0.1.0 release candidate)**

All 8 phases are implemented and verified with **111/111** automated tests passing, live multi-sport FFmpeg 9.0.2 + Intel QSV hardware-encoder & 10-point quality validation benchmarks, live Windows Qt acceptance checks, security/DPAPI/redaction tests, and a reproducible Windows wheel/installer release bundle (`dist/AISportsShorts-0.1.0-win64.zip`). Clean-machine testing without developer tools and Authenticode code signing remain documented pre-distribution verification items.

## Implemented

- Python 3.12+ package and Windows desktop entry point.
- Create/open project folders with a versioned SQLite database.
- Local video import using ffprobe with argument arrays, timeout, cancellation, actionable errors, metadata extraction, and a SHA-256 source identity.
- Persisted source metadata and references; source media stays in place and the importer does not write to it.
- YouTube URL syntax validation requiring an explicit authorization attestation. The app makes no network request and directs users to an authorized local export because no permitted URL acquisition provider is configured.
- PySide6 preview player with play/pause, seeking, and a metadata panel.
- Windows startup workaround for a Qt GPU texture conversion issue found during real playback verification. It is applied only when the user has not set the environment variable themselves.
- Structured rotating JSON-lines application log that omits media paths and URL query strings.
- Setup instructions, manual verification notes, and automated tests.
- Local highlight analysis that samples low-resolution grayscale frames and optional audio energy with FFmpeg.
- General, badminton, football, basketball, and tennis profiles with distinct heuristic weights and explicit unsupported-detector disclosures.
- Sensitivity settings, temporal grouping, pre/post-roll, source-bounded ranked candidates, evidence, and saved detector/configuration versions.
- SQLite analysis-run and candidate persistence, including a safe Phase 1 to Phase 2 schema migration.
- Candidate list and timeline, timestamp-precise preview/loop and edits, accept/reject, missed-moment entry, merge/split review, cancellable background analysis, and reruns that preserve earlier reviewed candidates.
- Synthetic signal evaluation fixture and deterministic tests for analysis ranking and persistence.
- Localized player movement calibration so sparse motion in a sports frame remains detectable by the generic frame-difference heuristic.
- Validated EDL planning for combined, per-candidate, and multiple-Short exports; user order, pre/post-roll, min/max segment bounds, target packing, and explicit overlap policies.
- Cancellable FFmpeg rendering through argument arrays, with progress, timeouts, H.264/AAC settings, source hash verification, safe staging, and no-overwrite output publication.
- Export history and source-to-output segment mapping in schema v3, with Phase 1/2 migration support.
- Generate Shorts dialog with accepted-highlight selection, ordering, export settings, project history, metadata, and in-app playback.
- Resolution-independent normalized crop coordinate system (`composition/geometry.py`) supporting 9:16 (default 1080×1920), 16:9, 1:1, and source ratios across landscape, portrait, square, and odd-sized sources without ever exceeding source bounds.
- Five composition modes: Smart tracking crop, Broadcast-aware crop, Center crop, Fit with background (blurred or solid black), and Manual keyframed crop.
- Pluggable `SubjectTracker` protocol with `MotionCentroidTracker` (`motion-centroid-v2`): pixel-weighted connected-component clustering, horizontal multi-subject grouping, off-center initialization without center bias, missing-detection hold, timestamp look-ahead, deadzone jitter suppression, hard velocity limits, and configurable low-confidence fallback (`fit_background` or `center_crop`).
- Pluggable `BroadcastRegionDetector` protocol with `StaticOverlayRegionDetector` (`static-overlay-heuristic-v1`) to detect static high-contrast corner/banner scoreboards without claiming OCR, plus manual scoreboard protection and safe fallback when a protected region exceeds the crop width.
- Explicit sport-specific framing policies (`composition/policies.py`) for General, Badminton, Tennis, Football, and Basketball.
- Separate composition transform stage integrated into Phase 3's EDL and FFmpeg renderer with O(log N) balanced piecewise-linear `crop` expressions and shared preview/render evaluation (`evaluate_transform_at`).
- Upgraded `CompositionDialog` and `CropPreviewCanvas` with live crop boundary overlay, toggleable title/caption safe-area overlay, protected scoreboard overlay, tracking confidence indicator, sport policy selector, interactive canvas click/drag focus, keyframe editing, and one-click tracking-to-manual keyframe conversion.
- Typed, validated Phase 5 editing operation schema (`editing/models.py`): `Cut`, `Transition`, `Zoom`, `SpeedChange`, `FreezeFrame`, `TextOverlay`, `CaptionTrack`, `AudioGain`, `AudioFade`, `MusicTrack`, and `ColorAdjustment`, each with unique `operation_id`, timeline bounds, `enabled` toggle, optional `source_reference`/`evidence_reference`, and one-call `reset_operation` / `default_operation`.
- Serializable `EditPlan` persistence (`editing/repository.py`) stored atomically in `<project>/edits/<source_id>.edit_plan.json` and recorded inside `render_jobs.configuration_json` without altering SQLite schema v3.
- Selective restraint presets (`build_selective_effects`) for zoom intensity and slow-motion frequency that target top-ranked peak moments only (never applied indiscriminately to every segment), plus documented low-FPS slow-motion rules (`clamp_safe`, `skip_with_warning`, `allow_frame_hold`).
- Local `.srt`/`.vtt` subtitle parser and formatter (`editing/captions.py`), plus safe-area text/caption layout (`editing/overlays.py`) with automatic vertical collision avoidance against Phase 4 protected/detected broadcast scoreboards and peer overlays, and verified-user guardrails on player/team identity labels.
- Audio validation and diagnostics (`editing/audio.py`): missing-asset and license-attestation enforcement for `MusicTrack`, commentary preservation by default, EBU R128 loudness normalization, sidechain music ducking under commentary, audio fade-in/out, and post-render FFmpeg `astats` peak clipping inspection (`AudioPeakInspector`).
- Deterministic FFmpeg filter-graph compiler (`editing/ffmpeg_graph.py`) layered cleanly over Phase 3/4 composition with `xfade`/`acrossfade` transitions, synchronized `setpts`/`atempo` speed curves, `tpad` + `anullsrc` freeze holds, staged RGBA PNG overlays shared with preview, and `44.1 kHz` post-`loudnorm` resampling + exact duration lock.
- **Effects, Titles, Captions & Audio** dialog (`ui/effects_dialog.py`) integrated into **Generate Shorts** with side-by-side **Before / After** live preview (`BeforeAfterPreviewCanvas`), per-operation enable toggles, per-operation **Reset** buttons, caption cue editor + `.srt`/`.vtt` import, and live validation/clipping diagnostics.
- **4K / 60-minute performance tuning** ([PERFORMANCE_4K_60MIN_ADDENDUM.md](specs/PERFORMANCE_4K_60MIN_ADDENDUM.md)): fast input keyframe seeking (`-ss` / `-t` before `-i`) in `FfmpegRenderer`, `compile_ffmpeg_edit_graph`, and `FfmpegFrameSampler` (including per-segment fast seeks when highlights span >30 s of a 60-minute recording); bounded O(1)-RAM streaming decode with `fast_bilinear` and `-skip_frame noref` (for long >=10 min clips) in `FfmpegSignalExtractor`; quarter-resolution background blur proxy + `-threads 0`; bounded `<=1280×720` display proxy frames in Qt preview widgets while preserving exact 4K crop geometry; and fast size/mtime integrity checks on >256 MB recordings.
- Versioned `StyleProfile` schema (`styles/models.py`) with v0 → v1 migration, validation, intensity scaling, prohibited-effect rules, capability fallback notes, and 10 bundled versioned JSON style presets (`styles/presets/*.json`): Cinematic Sports, Viral Highlights, Sports Broadcast, Storytelling, Hyper Edit, Clean Professional, Badminton Rally Highlight, Football Match Flow, Basketball Court Energy, and Tennis Baseline Clean.
- `StyleRegistry` (`styles/registry.py`) supporting built-in loading, sport/category filtering, custom save, duplicate, rename, delete, import/export JSON, and reset-to-factory-default.
- Deterministic `apply_style_to_configs` (`styles/applicator.py`) keeping Highlight Engine timestamps untouched, preserving user captions & verified identity labels, surfacing clear fallbacks for missing assets/low FPS/video-only sources, and persisting `style_metadata` (`style_id`, `version`, `schema_version`, `intensity`) in `render_jobs.configuration_json`.
- Local bounded-window `ReferenceStyleAnalyzer` (`styles/reference_analyzer.py`) requiring explicit user authorization, sampling `<=60 s` via fast seeks even on 60-minute 4K references, extracting descriptive traits only (never copying footage/logos/audio), and producing an editable proposal with honest disclosures.
- Deterministic local Auto Style recommender (`styles/recommender.py`) with transparent explanations and override support, visual thumbnail generator (`styles/thumbnails.py`), and **Style Gallery, Editor & Reference Analysis** dialog (`ui/style_gallery_dialog.py`) wired into **Generate Shorts**.
- Multi-segment timeline model, undo/redo controller, and immutable revision persistence (`production/timeline.py`): reorder, trim, split, merge, remove, replace with accepted candidate, regenerate from candidates, per-segment effects toggles (`segment_effects_enabled`), composition title editing, bounded multi-step Undo/Redo, non-destructive numbered revisions under `<project>/revisions/<source_id>/rev_NNNN.json`, and direct style switching without rerunning highlight detection.
- Single-path EDL compilation: `TimelineDocument.to_short_composition(...)` compiles directly into Phase 3's `ShortComposition` and executes through `ClipGenerationService.generate(..., preplanned_compositions=...)` + `FfmpegRenderer` with validated custom `RenderConfig.output_filenames` (no duplicate rendering pipeline).
- Unified proxy preview and honest disclosures (`production/preview.py`, `ui/production_studio_dialog.py`): shares the same EDL and Phase 4/5 framing/overlay evaluators as export, labels proxy resolution (`Preview quality (proxy <=1280×720)`), displays output aspect ratio and toggleable safe-area inset, synchronizes audio/frame playback across segments, and warns when crossfades, speed ramping, freeze holds, loudness normalization, or sidechain music ducking differ in real-time preview.
- Safe collision-resistant export naming (`production/naming.py`): configurable templates (`{project}_{sport}_{style}_{sequence}_{date}.mp4`), placeholder validation, token sanitization, Windows reserved device-name blocking (`CON`, `NUL`, etc.), strict path-traversal rejection, live resolved-path preview before rendering, and automatic `_002`/`_003` suffix allocation so existing files are never silently overwritten.
- Persistent bounded-concurrency batch render queue (`production/batch_queue.py`): atomic `<project>/batch_queue.json` persistence, resource-aware concurrency limits (`recommended_max_concurrency` / `max_concurrency_limit`), active-worker ownership guards preventing pause/resume/cancel races, job statuses (`queued`, `running`, `paused`, `completed`, `failed`, `cancelled`), actionable error details, retry with re-verified collision safety, and restart recovery that re-queues recoverable interrupted jobs while clearly flagging missing-source or corrupt-snapshot jobs.
- **Timeline & Batch Studio** (`ui/production_studio_dialog.py`) wired into both `MainWindow` and `ClipGenerationDialog`, plus Qt thread-safety locking (`_QT_PAINT_LOCK` in `editing/overlays.py`) and safe `QMediaPlayer` / `QVideoSink` teardown on Windows.
- 10-point post-export technical quality validator (`quality/validator.py`): validates container/codec readability, expected resolution & aspect ratio, duration & frame rate, audio presence & A/V sync drift, black/frozen frame scans (`blackdetect`/`freezedetect`), clipped audio peaks (`astats`), missing media/assets, subtitle/title safe areas, unintended crop loss, and file size/finalization, with an explicit editorial-quality disclaimer.
- Verified hardware encoder auto-detection with automatic CPU fallback (`clips/encoders.py`, `clips/renderer.py`): probes `h264_nvenc`, `h264_qsv`, and `h264_amf` with a live 2-frame FFmpeg smoke test before trusting them, and automatically falls back to `libx264` if unavailable or if a hardware encode fails at runtime; also sweeps stale abandoned `.sports_shorts_*` temp staging directories safely (`cleanup_stale_staging_dirs`).
- Configurable runtime resource preferences (`core/runtime_config.py`) and privacy-safe performance telemetry (`quality/metrics.py`): atomic `settings.json` for preview proxy height (`360p`–`1080p`), memory budget (`256–16384 MB`), max concurrent renders, encoder preference, and opt-in external AI flag (default `False`), plus anonymized `metrics.jsonl` omitting paths/URLs/video content.
- SQLite durability & recovery (`projects/repository.py`): `PRAGMA journal_mode = WAL` + `PRAGMA synchronous = NORMAL`, startup `PRAGMA quick_check` & `check_integrity()`, moved-folder `root_path` synchronization, missing-source detection (`find_missing_sources()`), and one-click relinking (`relink_source()`), preserving SQLite `SCHEMA_VERSION = 3`.
- OS-protected secret storage & log redaction (`core/secrets.py`, `core/logging_config.py`): Windows DPAPI (`CryptProtectData`/`CryptUnprotectData`) per-user encrypted storage (`secrets.dpapi.json`, never plaintext in project folders) and automatic redaction of API keys, Bearer tokens, passwords, and URL query strings in `JsonFormatter`.
- **Settings, Privacy & Diagnostics** UI (`ui/settings_diagnostics_dialog.py`) wired into `MainWindow`, plus missing-file detection in the source list and QA pass summaries in `ClipGenerationDialog`.
- Reproducible Windows packaging & release documentation: zero-dependency PEP-427 wheel builder (`packaging/build_wheel.py`), release bundle script (`packaging/build_windows_release.ps1`), per-user installer/uninstaller (`packaging/install_windows.ps1`, `packaging/uninstall_windows.ps1`), optional PyInstaller spec (`packaging/ai_sports_shorts.spec`), `LICENSE_AND_THIRD_PARTY.md`, `CHANGELOG.md`, and `docs/RELEASE_GUIDE.md`.

## Verification

- Phase 1 previously passed its 18-test suite and real import/playback checks with FFmpeg and ffprobe 9.0.2.
- Windows UI smoke test — app launched; project created, closed, reopened, and its source list persisted.
- Imported synthetic MP4 files containing audio/video and video only. ffprobe values displayed correctly (640 × 360, 25 fps, H.264; AAC audio on the A/V sample and no audio on the video-only sample).
- Preview test displayed moving color bars on both samples after applying the Windows rendering setting. Playback advanced and seeking moved to the requested time; playback from the seek position rendered frames.
- Corrupt MP4 produced an actionable ffprobe error and no source was added.
- A filename with spaces and non-ASCII characters imported successfully.
- Malformed and unsupported Vimeo URLs were rejected. The app reports that URL validation is offline and does not download media.
- Recomputed SHA-256 values for all three imported test sources matched the values stored in SQLite.
- Phase 2 `python -m compileall -q src tests` — passed after the acceptance fixes.
- Phase 2 `python -m unittest discover -s tests -v` — passed, 38 tests.
- Phase 2 offscreen Qt initialization smoke check — passed.
- Temporary FFmpeg 9.0.2 integration check — generated A/V and video-only MP4s, confirmed 16 timestamped frames per source, 16 A/V energy windows, persisted exploratory candidates, and unchanged SHA-256 source identities.
- Authorized sports clip `Badminton Legend Liew Daren power backhand likely TauFik Hidayat & Lee Zii Jia.mp4` — imported and analyzed with the Badminton / Exploratory / 0.5 s configuration; 4 ranked candidates were persisted. Preview rendered badminton frames, candidate selection sought to 02:37.500, and the edited 00:13–00:20 loop wrapped to its start during playback.
- Candidate boundary edits and accept/reject decisions survived reopening `manual_media\phase2_acceptance_project`. The latest run contains a 00:12.500–00:19.000 accepted candidate and a 02:37.500–02:42.000 rejected candidate.
- Interactive cancellation — cancelled a live real-clip analysis at the sampling stage; the UI reported that no partial run or candidate was saved. The existing accepted/rejected review remained available after reopening the project.
- Source integrity — the supplied MP4 SHA-256 remained `6A736914CF32A845A38AFEE650852C2FB8F18252297DBBE57BD2A4890B3DC5D3` after import, analysis, cancellation, and review.
- Phase 3 `python -m compileall -q src tests` — passed.
- Phase 3 `python -m unittest discover -s tests -v` — passed, 52 tests, including planner modes, overlap rules, duration limits, migration/history, cancellation cleanup, and overwrite protection.
- Real render on the user-provided badminton MP4 — exported the accepted 00:12.500–00:19.000 range to `manual_media\phase2_acceptance_project\exports\short_001.mp4`; ffprobe reported 6,506.5 ms, 640 × 360, H.264, AAC. Video and audio both start at 0; their durations differ by 6.5 ms. The source SHA-256 still matches the imported value.
- Export history — the job and source-to-output mapping were committed with status `completed`.
- Qt UI smoke check — the MainWindow exposes **Generate Shorts**; the dialog loaded the accepted candidate and saved export, enabled playback, and QMediaPlayer reached `PlayingState` with no playback error. FFplay also displayed the rendered rally.
- Phase 4 `python -m compileall -q src tests` — passed.
- Phase 4 `python -m unittest discover -s tests -v` — passed, 69 tests (52 Phase 1–3 tests + 17 Phase 4 tests covering geometry bounds on landscape/portrait/square/odd inputs, off-center tracking, smoothing/velocity limits, look-ahead, missing detections, frame-edge subjects, multi-subject sport policies, static scoreboard detection, balanced FFmpeg expression parity, offscreen UI dialog controls, and `CropPreviewCanvas` visual regression).
- Phase 4 real FFmpeg 9.0.2 & live Windows Qt acceptance verification — rendered landscape (1280×720), portrait (720×1280), square (720×720), static fallback, and the authorized badminton rally (00:12.500–00:17.500) to 1080×1920 H.264/AAC MP4s across Manual, Smart Track, Broadcast-Aware, Center Crop, and Fit Background (blur & solid) modes; verified exact pixel-level preview-vs-render parity (MAD `0.02–3.04 / 255` across Manual and Smart Track timestamps), verified `117` yellow corner-scoreboard pixels remained visible inside both auto-detected Broadcast-Aware and Manual-protected 1080×1920 renders, confirmed live Windows `CompositionDialog` decoded real badminton frames (`640×360`) into `CropPreviewCanvas` and completed live `TrackingPreviewWorker` (`10` points, `83.16%` confidence), confirmed `ClipGenerationDialog` played the exported 1080×1920 badminton Short cleanly in `QMediaPlayer` with zero errors and unchanged source SHA-256, and fixed a Windows `QMediaPlayer` file-handle lock on dialog close by clearing `setSource(QUrl())`.
- Phase 5 `python -m compileall -q src tests` — passed.
- Phase 5 + Phases 1–4 full regression suite `python -m unittest discover -s tests -v` — passed, **78 tests** (52 Phase 1–3 tests + 17 Phase 4 tests + 9 Phase 5 unit/UI/Before-After visual preview tests covering all 11 operations, JSON round-trip & reset, `.srt`/`.vtt` parsing, safe-area & scoreboard collision avoidance, selective presets, low-FPS slow-motion policies, out-of-bounds/unverified-label/missing-asset rejection, audio clipping detection, and combined FFmpeg filter-graph compilation).
- Phase 5 real FFmpeg 9.0.2 & live Windows Qt acceptance verification — verified exact `0.0 ms` A/V sync delta on `400 ms` crossfade (`3600.0 ms` video / `3600.0 ms` audio) and `0.0 ms` A/V sync delta on `0.5x` slow motion + `400 ms` freeze frame (`4400.0 ms` video / `4400.0 ms` audio); rendered a full Phase 3+4+5 vertical Short (`1080×1920`, H.264/AAC) on the authorized badminton clip combining Smart Track, Cut trim, Pulse Zoom, Ease-in/out SpeedChange, Vibrant Court color adjustment, Slide-up Headline, imported `.srt` Captions, Loudness Normalization, Audio Fades, and Sidechain-Ducked Licensed Music (`video=5005.0 ms`, `audio=5016.0 ms`, `11.0 ms` diff, `peak=-5.13 dBFS`, `clipped=False`); verified live `EffectsDialog` Before/After preview, `EditPlan` persistence, `QMediaPlayer` playback, clean file-handle release, SQLite schema v3 preservation, and unchanged source SHA-256.
- Phase 6 `python -m compileall -q src tests` — passed (exit `0`).
- Phase 6 + Phases 1–5 full regression suite `python -m unittest discover -s tests -v` — passed (exit `0`), **87 tests** (`52` Phase 1–3 + `17` Phase 4 + `9` Phase 5 + `9` Phase 6 tests covering versioned preset pack loading, v0→v1 migration, CRUD/import/export/reset, deterministic application & fallback warnings, highlight immutability, SQLite style-version persistence, reference authorization & 60-min window bounds, Auto Style recommendations, Style Gallery UI, and 4K/60-min fast-seek & display-proxy tuning).
- Phase 6 real FFmpeg 9.0.2, 4K benchmark & live Windows Qt acceptance verification (exit `0`) — `ReferenceStyleAnalyzer` analyzed the 5-minute authorized badminton clip in `2.67 s` (`60.0 s` bounded sample, `85%` confidence); Auto Style recommended **Badminton Rally Highlight** (`score=86.0`) with explicit reasons; switched and rendered two distinct styles (**Badminton Rally Highlight** `v1.0.0` and **Viral Highlights** `v1.0.0`) to `1080×1920` without altering highlight timestamps and saved style versions in SQLite; rendered a late-timestamp (`00:15–00:18`) Smart-Tracked + styled `1080×1920` Short from a real **4K (`3840×2160`)** clip in **`2.44 s`** via fast input seeking; verified live Windows Qt `StyleGalleryDialog` & `ClipGenerationDialog` style switching, SQLite schema v3 integrity, and unchanged source SHA-256.
- Phase 7 `python -m compileall -q src tests` — passed (exit `0`).
- Phase 7 + Phases 1–6 full regression suite `python -m unittest discover -s tests -v` — passed (exit `0`), **101 tests** (`87` Phase 1–6 tests + `14` Phase 7 tests in `tests/test_production.py` and `tests/test_production_ui.py` covering export naming sanitization/traversal/collisions, multi-segment timeline edits, undo/redo, non-destructive revisions, per-segment effects propagation, style switching without highlight rerun, preview limitation disclosures, queue state transitions, pause/resume race protection, cancellation, failure/retry, collision protection, restart recovery, and offscreen `ProductionStudioDialog` UI flows).
- Phase 7 real FFmpeg 9.0.2 & live Windows Qt acceptance verification (`verify_phase7_acceptance.py`, exit `0`) — edited a multi-segment badminton timeline (trim, split, reorder, per-segment effects toggle, merge, replace, undo/redo) with 2 immutable revisions; switched styles (**Badminton Rally Highlight** `v1.0.0` and **Viral Highlights** `v1.0.0`) without modifying highlight timestamps; batch-rendered both to `1080×1920` H.264/AAC MP4s (`8274 ms` each) via custom sanitized templates (`Phase_7_Badminton_Cup_badminton_badminton_rally_reference_001_20261128.mp4` and `..._viral_highlights_002_20261128.mp4`); verified collision guard refused to overwrite a pre-existing file and retried cleanly to `_002.mp4` (`5.2 s` total); verified simulated app-restart recovery re-queued and rendered a valid interrupted job while flagging a missing-source job as non-recoverable; verified live Windows Qt `ProductionStudioDialog` preview, clean `QMediaPlayer` / `QVideoSink` teardown, SQLite `SCHEMA_VERSION == 3`, and unchanged source SHA-256.
- Phase 8 `python -m compileall -q src tests` — passed (exit `0`).
- Phase 8 + Phases 1–7 full final regression suite `python -m unittest discover -s tests -v` — passed (exit `0`), **111 tests** (`101` Phase 1–7 tests + `10` Phase 8 tests in `tests/test_quality_security_release.py` and `tests/test_release_ui.py` covering 10-point export quality validation, hardware-to-CPU encoder fallback, stale staging cleanup, anonymized metrics, SQLite WAL/corrupt-DB/moved-folder/relink recovery, Windows DPAPI secret storage, log secret & query-string redaction, zero-`shell=True` audit, and `SettingsDiagnosticsDialog` UI).
- Phase 8 real FFmpeg 9.0.2 multi-sport E2E, QA & benchmark verification (`verify_phase8_acceptance.py`, exit `0`) — live hardware encoder probe verified `['h264_qsv', 'libx264']` in `1047 ms`; Sport 1 (**Badminton**, 5m07s real clip) full E2E completed (`import=0.08 s`, `analyze=1.41 s`, `render+10-point QA=3.25 s`, `encoder=h264_qsv`, `av_sync=1.5 ms`, `peak=-6.12 dBFS`, `black=0.0 s`); Sport 2 (**Basketball**, 1080p synthetic clip) full E2E completed (`render+QA=3.06 s`, `1080×1920`, `av_sync=4.7 ms`); live `blackdetect` caught a synthetic all-black MP4 (`black=2.97 s`); verified anonymized `metrics.jsonl` leaked zero private paths; verified live Windows Qt `SettingsDiagnosticsDialog`, SQLite v3 integrity, and unchanged source SHA-256.
- Phase 8 Windows release build & isolated package verification (`packaging/build_windows_release.ps1` + `verify_package_smoke.py`, exit `0`) — built `dist/AISportsShorts-0.1.0-win64/` and `dist/AISportsShorts-0.1.0-win64.zip` with UTF-8 no-BOM `SHA256SUMS.txt` (8 verified entries, zero FFmpeg binaries bundled), extracted and launched the installed wheel in an isolated Python `-I` process verifying all 10 bundled presets and `MainWindow` launch, and confirmed `uninstall_windows.ps1` cleanly removed the runtime while preserving user project folders.

The first test run found SQLite connection handles remained open after transaction contexts. Connections are now explicitly closed; persistence and temporary-directory cleanup tests pass on Windows.

## Phase 2 acceptance status

- [x] Local-only analysis service; tests verify the source bytes remain unchanged.
- [x] Candidate timestamps, evidence, scores, sport configuration, and detector limitations are validated by tests.
- [x] Empty audio, video-only, short clips, no-candidate results, sensitivity, and timestamp bounds are covered.
- [x] Cancelled runs save no partial results; reruns preserve earlier accepted candidates.
- [x] Review changes are persisted and atomic; Phase 1 project databases migrate without changing other files.
- [x] Synthetic evaluation fixture produces its documented expected ranges.
- [x] Qt offscreen UI initialization smoke check passes.
- [x] Persisted candidate edit, accept, reject, merge, split, and loop-boundary UI smoke checks pass.
- [x] Real FFmpeg extraction and persistence on generated A/V and video-only clips: 16 timestamped frames each; A/V also yielded 16 audio windows; both produced exploratory candidates with unchanged source hashes.
- [x] Authorized badminton clip analysis and interactive preview/seek with source timestamp mapping.
- [x] Candidate boundary edit, loop playback, accept/reject review, and persistence after project reopen.
- [x] Interactive analysis cancellation on the authorized clip; no partial run or candidate was saved.
- [x] Supplied source hash unchanged after the full acceptance workflow.

## Phase 3 acceptance status

- [x] EDL validation and combined, per-candidate, and multiple-Short planning.
- [x] Accepted/edited candidate selection and explicit user ordering in the export dialog.
- [x] Configurable duration limits, pre/post-roll, output count, output frame rate, and overlap handling.
- [x] Accurate FFmpeg trim/re-encode, H.264/AAC output, progress reporting, timeout, and cancellation.
- [x] Staged MP4 publication with no-overwrite behavior and cleanup of incomplete/cancelled outputs.
- [x] Source hash remains unchanged during the real render; export settings and segment mapping persist in project history.
- [x] Export history displays duration/resolution and the output can enter QMediaPlayer playback without error.
- [x] Fifty-two automated tests pass, including Phase 3 UI settings, planner, renderer, history, migration, cancellation, corrupt bounds, long paths, and overwrite cases.
- [x] Authorized badminton acceptance render completed and was verified with ffprobe.

## Phase 4 acceptance status

- [x] Landscape video renders to 1080×1920 (verified with real FFmpeg and ffprobe).
- [x] Smart crop follows supported tracked subjects from off-center starts across the frame.
- [x] Tracking motion is smoothed with deadzone suppression, look-ahead, and hard velocity limits.
- [x] Low-confidence fallback works for static/diffuse/wide-split footage (configurable fit-with-background or center crop).
- [x] User can choose smart tracking, broadcast-aware, center crop, fit with background, or manual keyframed crop.
- [x] Scoreboard regions can be protected both manually and via automatic static-overlay heuristic detection.
- [x] Preview crop matches rendered crop via shared piecewise-linear evaluation, verified in unit tests, visual regression tests, and real FFmpeg pixel checks.
- [x] No crop coordinates exceed source bounds across landscape, portrait, square, odd-sized, and frame-edge cases.
- [x] Unit, UI, and visual regression tests cover portrait, landscape, square, multiple subjects, missing detections, and frame-edge subjects.

## Phase 5 acceptance status

- [x] Each of the 11 editing operations can be enabled/disabled, parameterized, and reset to defaults.
- [x] Edit operations serialize cleanly to versioned project JSON (`<project>/edits/<source_id>.edit_plan.json`) and render job history without breaking SQLite schema v3.
- [x] Before/After preview and FFmpeg render share identical zoom, color, safe-area, and PNG overlay rendering parameters.
- [x] Audio remains synchronized after crossfades (`0.0 ms` diff), speed changes + freeze holds (`0.0 ms` diff), and full combined loudness/ducked renders (`11.0 ms` diff).
- [x] Slow motion handles low source frame rates with documented `clamp_safe`, `skip_with_warning`, and `allow_frame_hold` policies.
- [x] Captions can be imported from `.srt`/`.vtt`, edited, and repositioned.
- [x] Title and caption overlays clamp strictly inside configurable safe areas and automatically shift out of collision with protected/detected broadcast graphics.
- [x] Audio peak clipping (`astats`) and missing or un-attested media assets are detected and reported.
- [x] Planner/renderer rejects invalid, overlapping timing, unverified player-identity, or out-of-bounds operations.
- [x] Automated and real-FFmpeg tests cover every operation, representative combinations, and non-regression across Phases 1–4.

## Phase 6 acceptance status

- [x] Built-in style presets (10 profiles) load from versioned JSON files (`src/sports_shorts/styles/presets/*.json`) with v0→v1 migration support.
- [x] Style settings are completely independent from Phase 2 highlight detection.
- [x] Users can create, edit, duplicate, rename, delete, import, export, and reset style profiles.
- [x] Reference video analysis requires authorization, uses 4K/60-min-safe bounded sampling (`<=60 s`), produces descriptive editable parameters without copying footage/logos/music, and requires user review.
- [x] Unsupported effects and missing/unlicensed assets trigger clear fallback disclosures without crashing.
- [x] Auto Style recommends styles locally with plain-English explanations and full user override.
- [x] Applying or switching styles never modifies accepted highlight timestamps.
- [x] Style ID, version, schema version, and intensity are stored with every render in SQLite `render_jobs.configuration_json`.
- [x] Tests validate schema, migration, missing assets, unsupported features, deterministic application, 4K/60-min tuning, and zero regressions across Phases 1–5.

## Phase 7 acceptance status

- [x] User can reorder, trim, split, merge, remove, regenerate, and replace timeline segments and toggle per-segment effects.
- [x] Multi-step Undo/Redo works across supported timeline edits, and revisions save immutably without destroying prior versions.
- [x] Style can be changed directly in the studio without rerunning highlight detection or mutating accepted highlights.
- [x] Preview and final render share the exact `ShortComposition` EDL and Phase 4/5 evaluators, label reduced proxy quality, show aspect ratio & safe areas, and disclose preview limitations honestly.
- [x] Batch queue persists atomically across restarts, limits concurrency based on available CPU resources, shows live progress/status, and exposes actionable error details on failure.
- [x] Queue recovers recoverable interrupted jobs on restart and clearly flags missing-source or corrupt-snapshot jobs as non-recoverable.
- [x] Export naming templates sanitize tokens, reject path traversal and Windows reserved names, show the resolved output path before rendering, and prevent silent overwrites via collision-safe numbering and hard-link publication.
- [x] Automated tests (101/101 passing) and live FFmpeg + Windows Qt acceptance cover queue state transitions, pause/resume, cancellation, retry, restart recovery, collision protection, edit history, and zero regressions across Phases 1–6.

## Phase 8 acceptance status

- [x] Export validation (`ExportQualityValidator`) catches malformed, empty, wrong-resolution, missing-audio, clipped-audio, black/frozen-frame, missing-asset, unsafe-overlay, and bad-crop outputs with actionable warnings and an honest editorial disclaimer.
- [x] Rendering handles cancellation, hardware-to-CPU fallback, and temporary/stale staging-file cleanup.
- [x] Performance is measured on representative sample media across multiple sports (Badminton 5m clip, Basketball 1080p clip, 4K late-seek clip) and logged without private content.
- [x] Preview proxy resolution, memory budget, concurrency cap, and encoder preference are configurable (`RuntimeSettingsStore` + `SettingsDiagnosticsDialog`).
- [x] Project recovery (WAL durability, `PRAGMA quick_check`, corrupt DB detection, moved project folders, and missing-source relinking) passes automated and live tests while keeping SQLite `SCHEMA_VERSION == 3`.
- [x] Secrets use Windows DPAPI (`OsSecretStore`, never plaintext on disk) and logs scrub API keys, bearer tokens, passwords, and URL query strings.
- [x] External AI processing is strictly opt-in (OFF by default) and explicitly disclosed in UI and release documentation.
- [x] Reproducible Windows wheel/installer package builds cleanly, passes `SHA256SUMS.txt` verification, installs/launches in an isolated Python environment, and uninstalls without touching user projects. *(Note: testing on a separate clean Windows machine without developer tools and Authenticode code signing with a commercial certificate remain external manual release steps documented in `docs/RELEASE_GUIDE.md`.)*
- [x] License and FFmpeg LGPL/GPL redistribution obligations (`LICENSE_AND_THIRD_PARTY.md`), changelog (`CHANGELOG.md`), and user/troubleshooting documentation (`docs/RELEASE_GUIDE.md`, `README.md`) are complete.
- [x] Final regression suite passes (**141/141 tests**, exit `0`), including V1.2 Milestone 2 Automatic Badminton Rally Segmentation & Best Rallies Ranking (`tests/test_badminton_rally.py`), V1.2 Multi-Sport Semantic Highlights Increment 1 (`tests/test_semantic_highlights.py`), V1.1 Core Contracts (`tests/test_v11_core_contracts.py`), Vietnamese localization & stick-man guide (`tests/test_i18n_vietnamese.py`), same-folder auto-increment + in-app clip deletion (`tests/test_clips.py`, `tests/test_clip_dialog.py`), and Windows long-filter-graph externalization.

## V1.1 Core Contracts increment (implemented & tested)

- [x] Canonical rational `MediaTime`, `FrameRateType` (`CFR`/`VFR`/`UNKNOWN`), `OutputProfile`, `PiecewiseTimeMapping`, `MediaCapabilityState`, and `RenderJobManifest` (`src/sports_shorts/core/contracts.py`).
- [x] Extended `ffprobe` parsing for stream `time_base`, `start_time`, VFR/CFR classification, Display Matrix / tag rotation, HDR/10-bit metadata, and distinct `probeable` / `previewable` / `renderable` capability warnings (`media/models.py`, `media/probe.py`, `projects/repository.py`, `ui/main_window.py`).
- [x] `ClipSegment` (`segment_id`, canonical `MediaTime`), `OutputProfile` snapshots (with video-only fallback), piecewise timeline maps (linear/speed/freeze/transition), and `ExportQualityValidator` binding against the job's immutable `OutputProfile` (`clips/models.py`, `clips/planner.py`, `clips/service.py`, `quality/validator.py`).
- [x] Immutable queue-time `RenderJobManifest`, explicit `BatchJobStatus.INTERRUPTED` crash recovery (no unverified mid-render resume claims), stale staging cleanup on restart, and unique `attempt_id` per run/retry (`production/batch_queue.py`, `ui/production_studio_dialog.py`, `core/i18n.py`).

## V1.2 Multi-Sport Semantic Highlights — Increment 1: Foundation & Scalability Gate (`specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md`)

- **Section 9.1 (Foundation & Scalability Gate) — Implemented & Tested:**
  - [x] Active V1.1 specifications reconciled across all 10 affected files in `spec2/v1.1/` without altering original `specs/AI_Sports_Shorts_Generator_Specs.zip`; baseline regression suite verified before edits (128/128 passing).
  - [x] `SportRegistry`, `RegisteredSportProfile`, `HighlightModeDescriptor`, `DetectorCapability` (`RuntimeReadiness` separate from `EvaluationState`), and data-only `OptionDescriptor` / `OptionDependencyRule` (`src/sports_shorts/highlights/semantic_models.py`, `src/sports_shorts/highlights/registry.py`).
  - [x] Badminton registered first with `badminton.general` (`HEURISTIC`), `badminton.smash`, `badminton.rally`, `badminton.defense` (`UNAVAILABLE` for automatic detection, manual workflow ready), and `badminton.manual` (`MANUAL_ONLY`); existing heuristic general analysis and manual workflows preserved.
  - [x] Clearly labelled **test-only** `test_volleyball` profile (`create_test_volleyball_profile()`, never registered in `default_sport_registry()`) verified in `tests/test_semantic_highlights.py` to populate different modes, subject types (`all`/`player`/`team`), and conditional option controls in `MainWindow` and compile into Phase 3 EDL without shared UI or renderer changes.
  - [x] Persisted V1.2 semantic records (`Participant`, `ParticipantAssociation`, `TemporalEventSegment`, `EventEvidence`, `SemanticEvent`, `HighlightRequest`, `CandidateSemanticLink`, `SemanticCacheEntry`, `GenerationUiState`) stored atomically in `<project>/semantic_highlights.json` with `.bak` rollback copy while keeping SQLite `SCHEMA_VERSION == 3` and older V1/V1.1 projects untouched (`src/sports_shorts/highlights/semantic_repository.py`).
  - [x] Deterministic semantic selection, strict named-player filtering, separate uncertain-identity review list, replay deduplication (`duplicate_group_id`), mode-aware boundaries (Smash setup/outcome, full Rally preservation, Defense evidence + incoming attack), and honest shortage reporting (`src/sports_shorts/highlights/semantic_selector.py`).
  - [x] Dynamic bilingual (EN/VI) `MainWindow` controls, `ParticipantsAndTaggingDialog`, running-request snapshot isolation, unrecognized future ID unsupported-state guard, and Mode & Subject display + immutable manifest propagation in Batch Production Studio (`ui/main_window.py`, `ui/participants_dialog.py`, `production/timeline.py`, `production/batch_queue.py`, `ui/production_studio_dialog.py`, `core/i18n.py`).
- **Section 9.2 (Automatic Badminton Semantic Detectors):**
  - [x] **Milestone 2 — Automatic Badminton Rally Segmentation (`badminton.rally.segmentation`, `badminton-rally-seg-v1`) & Separate Best Rallies Ranking (`badminton-rally-rank-v1`):** implemented in `src/sports_shorts/highlights/badminton_rally.py`, wired into `SportRegistry` (`READY` / `IMPLEMENTED_NOT_YET_EVALUATED` = `EXPERIMENTAL`), `HighlightAnalysisService`, `AnalysisWorker`, and `MainWindow` (EN/VI, chronological default with live Chronological/Ranked toggle). Verified on **141/141** automated tests (`tests/test_badminton_rally.py`), on the 5m07s fixed-camera workspace clip (`9` rallies in `2.45 s`), and end-to-end on the user's imported 85m20s 1080p BWF match (`D:\MMO\youtubes\Midterdee-Short\short1\hl1.mp4`: `81` rallies detected in `77.94 s`, `4` replays excluded, `5/5` accepted rallies previewed, rendered `1080×1920` `137.03 s` H.264/AAC highlight `badminton_best_rallies_001.mp4` passing 10-point QA with `0` warnings / `0` errors and clean `QMediaPlayer` playback). *(Note: `badminton.player.identity_tracking` remains `UNAVAILABLE` and formal held-out multi-match annotation benchmark accuracy per §9.4 has not been run yet.)*
  - [ ] Milestone 3: Real automatic Badminton smash recognition (`badminton.action.smash`) evaluated on held-out footage (truthfully marked `UNAVAILABLE`).
  - [ ] Milestone 4: Real automatic Badminton defense recognition (`badminton.action.defense`) evaluated on held-out footage (truthfully marked `UNAVAILABLE`).

## Phase 1 manual QA checklist

- [x] Launch the app from a clean setup.
- [x] Create a project, restart the app, and reopen the project.
- [x] Import an MP4 containing video and audio.
- [x] Import a video-only file.
- [x] Import a corrupt file and verify the actionable error.
- [x] Import a filename with spaces and non-ASCII characters.
- [x] Preview playback and seek through the source.
- [x] Validate malformed and unsupported URLs; confirm no network acquisition occurs.
- [x] Compare the SHA-256 values stored at import with the source files after import.

## Known limitations

- URL acquisition is unavailable until a permitted provider is configured; validation alone does not fetch media.
- Preview codec support depends on the Qt Multimedia backend and installed codecs.
- On Windows, `QT_DISABLE_HW_TEXTURES_CONVERSION=1` is set by default if the user has not configured it. This restored video presentation on the tested GPU; disabling that conversion may affect performance on other hardware.
- The installed FFmpeg tools are outside the normal sandbox path, so the real-media service acceptance run used the authorized local app/toolchain environment.
- Highlight signals and composition tracking use local frame/motion heuristics rather than trained object detectors or OCR. Static scoreboard detection identifies persistent high-contrast corner/banner overlays and asks the user to verify the boundary in preview. Synthetic fixtures verify deterministic behavior, not real-world sports detection accuracy.

- Captions are user-entered or imported from local `.srt`/`.vtt` transcript files; automatic speech-to-text transcription is not bundled locally in Phase 5, and player/team labels require explicit user verification rather than automatic identity claims.

- Reference video style analysis extracts descriptive heuristics (pacing, cut cadence, color statistics, static overlay bands, audio loudness) and does not identify exact fonts or clone copyrighted visuals/audio.
- Live timeline preview operates at proxy resolution (`<= 1280×720`) and cuts cleanly across segment boundaries; FFmpeg-only effects (crossfades, speed ramping / slow-motion tempo curves, freeze-frame holds, EBU R128 loudness normalization, and sidechain-ducked background music) are disclosed in the preview banner and rendered accurately at export.
- Windows release bundle (`dist/AISportsShorts-0.1.0-win64.zip`) is currently **unsigned** (no Authenticode certificate configured in this dev environment) and has been verified in an isolated Python runtime on this Windows machine rather than on a separate fresh Windows VM without Python/dev tools.

## Next step

V1.2 Milestone 2 (Automatic Badminton Rally Segmentation & Best Rallies Ranking) is implemented and verified end-to-end on the user's 85-minute imported badminton match. Next milestones: user-assisted player identity tracking (`badminton.player.identity_tracking`) + held-out annotated benchmark evaluation, followed by Milestone 3 (Smash recognition) and Milestone 4 (Defense recognition).
