# AI Sports Shorts Generator

Windows desktop application for importing, previewing, and reviewing highlight candidates from sports videos that you own or are authorized to process. All eight phases (Phases 1–8, `v0.1.0`) are implemented: local media review, heuristic highlight analysis, automatic clip generation, smart vertical video composition, the configurable editing & effects engine, the multi-style engine with reference analysis and 4K/60-minute performance tuning, the multi-segment timeline editor and persistent batch production queue, and Phase 8 export quality validation, hardware-encoder fallback, OS-protected secrets, reliability recovery, and Windows release packaging.

## Requirements

- Windows 10 or 11
- Python 3.12 or newer
- FFmpeg and ffprobe available on `PATH` for local video inspection, highlight analysis, and clip rendering
- PySide6, installed from the project dependency list

The application does not bundle FFmpeg. Install it separately and review the applicable FFmpeg licensing terms for your use.

## Install and run

From the project folder in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
python -m sports_shorts.app.main
```

If PowerShell blocks activation, run the venv interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m sports_shorts.app.main
```

Create or open a project folder, then choose **Import Local Video**. ffprobe reads the source metadata, the app records a SHA-256 identity and metadata in `project.sqlite3`, and Qt Multimedia plays the original file from its existing location. Import does not copy, alter, or upload the source.

## Highlight analysis

Select an imported local source, choose a sport profile, sensitivity, and frame interval, then select **Analyze Highlights**. Analysis runs locally with FFmpeg. It samples low-resolution grayscale frames and, when present and decodable, measures relative audio energy. Candidates include source timestamps, a ranking score, signal evidence, and detector version details. The score is a review aid, not a probability.

The sport profiles adjust heuristic weights. Player/ball/shuttle tracking, action recognition, scoreboard reading, crowd detection, and commentary recognition are not implemented; the UI and saved run identify these limitations. Review candidates in the list or timeline, preview and loop a selected range, edit boundaries, accept or reject it, mark a missed moment, or merge and split candidates. Reanalysis creates a new saved run and leaves earlier reviewed candidates intact.

## Generate Shorts

Select **Generate Shorts** for an imported local video. The export panel starts with accepted and edited highlights checked. Use the table and **Move Up / Move Down** to set clip order. Choose **Combine selected**, **One per highlight**, or **Multiple Shorts**; configure target duration, segment limits, pre/post-roll, overlap handling, output frame rate, and an export folder. Target duration packs moments into Shorts in Multiple Shorts mode; an individual action remains intact when it exceeds the target. Exported MP4s appear in project history with duration, resolution, codecs, and an in-app preview.

Rendering uses FFmpeg H.264 video and AAC audio when the source has audio. It stages outputs beside the destination, checks the source SHA-256 after rendering, and publishes without overwriting existing files. A cancelled or failed run removes outputs it created and records the result in the project database. If an output name already exists, choose another export folder.

## Vertical composition & reframing

Inside **Generate Shorts**, select the **Framing** button to open **Vertical Composition Preview**. The default export aspect ratio is **9:16 vertical (1080×1920)**, with **16:9**, **1:1**, and **Source ratio** also available. Choose among five framing modes: **Smart tracking**, **Broadcast-aware crop**, **Center crop**, **Fit with background** (blurred or solid black), and **Manual keyframes**.

Smart tracking runs locally via FFmpeg grayscale sampling and cluster-based motion tracking (`motion-centroid-v2`) with sport-specific policies (General, Badminton, Tennis, Football, Basketball), configurable look-ahead, velocity limits, and low-confidence fallback. Broadcast-aware mode also runs a static-overlay heuristic (`static-overlay-heuristic-v1`, not OCR) to detect and protect persistent corner/banner scoreboards, or you can specify a protected region manually. Preview the crop boundary, safe-area inset overlay, protected scoreboard rectangle, and tracking confidence, click/drag to adjust manual focus, or convert an analyzed track into editable manual keyframes before rendering.

## Editing, captions & audio effects

Inside **Generate Shorts**, select **Effects & captions** to configure Phase 5 operations with a live **Before / After** preview and per-operation **Reset** controls:

- **Timing & motion:** restrained zoom and slow-motion presets (applied to peak moments only, never every clip), cut trim refinements, synchronized crossfades, punch-in/out/pulse zoom, speed ramping with documented low-FPS handling, and freeze-frame emphasis holds.
- **Titles & captions:** top headline, lower third, callout, and verified player/team label templates (requiring user verification so identities are never fabricated), `.srt`/`.vtt` local transcript import, interactive cue editing/repositioning, safe-area clamping, and automatic collision avoidance with protected broadcast graphics.
- **Audio & color:** commentary preserved by default, gain and `-16 LUFS` loudness normalization, audio fade-in/out, optional user-licensed music/SFX with rights attestation and automatic ducking under commentary, reversible color presets, and FFmpeg `astats` peak clipping checks.

## Multi-style engine & reference analysis

Inside **Generate Shorts**, select **Style preset** to open **Style Gallery, Editor & Reference Analysis**:

- **Built-in versioned style pack:** 10 JSON presets (Cinematic Sports, Viral Highlights, Sports Broadcast, Storytelling, Hyper Edit, Clean Professional, plus Badminton, Football, Basketball, and Tennis sport variants) with sport/category filters, visual preview thumbnails, and a `0%–150%` style intensity control.
- **Custom style management:** edit parameters, save custom styles to the project folder, duplicate, rename, delete, import/export JSON, or reset built-in overrides to factory defaults. Applying or switching styles never modifies accepted highlight timestamps and stores the style ID/version with each export job.
- **Auto Style & Reference Analysis:** Auto Style scores available styles locally from sport, source metadata, highlight pacing, and target platform with clear explanations and override support. Reference Video Analysis inspects a bounded sample (`<= 60 s`) of an authorized local reference clip to propose editable descriptive parameters without copying footage, logos, or audio.
- **Long-form 4K tuning:** fast FFmpeg input keyframe seeking (`-ss`/`-t` before `-i`), streaming O(1)-RAM highlight decoding, quarter-res background blur proxy, and bounded `<= 1280×720` Qt preview display frames keep 60-minute 4K workflows responsive.

## Timeline editor, preview & batch production

Select **Timeline & Batch Studio…** from the main window or inside **Generate Shorts**:

- **Multi-segment timeline & revisions:** reorder, trim, split, merge, remove, regenerate, and replace segments with other accepted highlights, toggle effects per segment, rename compositions, step through multi-level **Undo / Redo**, and save/load immutable numbered revisions (`<project>/revisions/`) without altering prior versions.
- **Unified proxy preview:** uses the same `ShortComposition` EDL and framing/overlay evaluators as final export, labels proxy resolution (`<= 1280×720`), shows output aspect ratio and toggleable safe areas, synchronizes audio/frame playback across segments, and clearly warns when FFmpeg-only effects (crossfades, speed ramps, freeze holds, loudness normalization, sidechain ducking) are approximated during live playback.
- **Instant style switching:** change style presets directly in the studio without rerunning highlight analysis or altering accepted highlight timestamps.
- **Safe export naming & persistent batch queue:** configure templates such as `{project}_{sport}_{style}_{sequence}_{date}.mp4` with automatic sanitization, traversal/reserved-name blocking, live resolved-path preview, and collision-free `_002` suffixing so existing files are never silently overwritten. Queue multiple compositions with CPU-bounded concurrency, pause/resume/cancel/retry controls, atomic persistence (`batch_queue.json`), and automatic restart recovery.

## Quality validation, security & Windows packaging

- **10-point export validation:** every exported MP4 is checked for container/codec readability, expected resolution & aspect ratio, duration & FPS, audio presence & A/V sync drift, black/frozen frames, clipped audio peaks, missing assets, subtitle/title safe areas, unintended crop loss, and file finalization. Validation verifies technical media health and cannot guarantee editorial quality.
- **Hardware encoders & Settings/Diagnostics:** open **Settings & Diagnostics** from the main window to configure preview proxy resolution (`360p`–`1080p`), memory budget, concurrency cap, and video encoder preference (auto-verified `h264_nvenc`/`h264_qsv`/`h264_amf` with automatic `libx264` CPU fallback), verify SQLite database integrity, inspect anonymized performance metrics, relink moved/missing source files, or manage optional Windows DPAPI-encrypted API keys (external AI is OFF by default).
- **Reproducible Windows release build:** run `powershell -ExecutionPolicy Bypass -File .\packaging\build_windows_release.ps1` to produce `dist\AISportsShorts-0.1.0-win64.zip` with `SHA256SUMS.txt`, installer/uninstaller scripts, and docs (FFmpeg is intentionally not bundled).
- **Release documentation:** see [docs/RELEASE_GUIDE.md](docs/RELEASE_GUIDE.md), [CHANGELOG.md](CHANGELOG.md), and [LICENSE_AND_THIRD_PARTY.md](LICENSE_AND_THIRD_PARTY.md).

## URL handling

The URL field validates YouTube watch, Shorts, and `youtu.be` URL formats after you confirm authorization. Validation makes no network request. This build has no permitted URL acquisition provider, so it does not download or preview URL content; provide a local authorized export instead. It does not bypass DRM, authentication, or platform protections.

## Tests

The test suite includes mocked media signals and ffprobe output, so automated tests can run without FFmpeg:

```powershell
python -m unittest discover -s tests -v
```

The tests verify signal ranking, timestamp bounds, video-only and empty-audio handling, short clips, no-candidate results, overlap and duration planning, render cancellation, overwrite protection, export history migration, source immutability, and the documented synthetic evaluation fixture. A real-media render requires FFmpeg and ffprobe on `PATH` and should be checked with a legally usable video.

## Current scope and limitations

- Implemented: all Phases 1–8 (`v0.1.0`), including project create/open with SQLite WAL durability and integrity checks, missing-source relinking, local-file metadata inspection & original-file SHA-256, preview playback/seeking, offline YouTube URL validation, local heuristic highlight analysis, candidate review, cancellable MP4 clip generation with hardware-encoder fallback and 10-point quality validation, smart vertical composition/reframing with scoreboard protection, configurable editing/captions/audio effects with Before/After preview, multi-style gallery/editor with reference analysis and Auto Style, 4K/60-minute performance tuning, multi-segment timeline editing with undo/redo and immutable revisions, persistent batch production queue with restart recovery, OS-protected DPAPI secret storage, log secret redaction, anonymized local metrics, and reproducible Windows packaging scripts.
- URL acquisition is intentionally unavailable until a permitted provider is selected and reviewed.
- Highlight ranking, composition tracking, and reference style analysis use local visual/audio heuristics rather than trained sport-action recognition models, font-identification models, or OCR. Captions are user-entered or imported from local `.srt`/`.vtt` files. Checked-in fixtures verify deterministic behavior, not real-world sports accuracy.
- Live timeline preview runs at proxy resolution (`<= 1280×720` default, configurable) and discloses FFmpeg-only effects (crossfades, speed ramps, freeze holds, loudness normalization, and sidechain music ducking) that are rendered accurately at export.
- Codec support depends on the FFmpeg/ffprobe build and Qt Multimedia backend installed on the Windows machine.
- On Windows, the app disables Qt hardware texture conversion by default because it prevented video presentation on the verified machine. A preconfigured `QT_DISABLE_HW_TEXTURES_CONVERSION` value takes precedence; disabling conversion can affect rendering performance on other hardware.
- Unsigned release builds may trigger Windows SmartScreen warnings until signed with a code-signing certificate; see [docs/RELEASE_GUIDE.md](docs/RELEASE_GUIDE.md).

See [specs/README.md](specs/README.md) and the eight phase specifications for the complete product plan.
