# Phase 1 — Foundation & Video Ingestion

## Objective

Create a runnable Windows desktop application that can create a project, accept an authorized local video file or permitted video URL, inspect media metadata, and preview the source. This phase establishes the application skeleton and media abstraction; it does not yet perform AI highlight detection.

## User stories

- As a user, I can open the app and create or open a local project.
- I can select a local video file.
- I can paste a YouTube URL only when I own or am authorized to process that content.
- I can see whether the source is supported and why an import failed.
- I can inspect duration, resolution, frame rate, codec, audio streams, and file size.
- I can preview and seek through the source video.
- My original source file is never modified.

## Scope

### Included

1. Python 3.12+ project setup.
2. PySide6 main window and navigation shell.
3. Source import workflow:
   - Local file picker.
   - URL input and validation.
   - Source status and clear error messages.
4. FFmpeg and ffprobe discovery and version checks.
5. Media metadata extraction.
6. Basic video preview and seek controls.
7. Local project directory and SQLite metadata store.
8. Structured logging and user-facing error reporting.
9. A source adapter interface for future authorized URL providers.

### Not included

- AI highlight detection.
- Automatic clip cutting or effects.
- Reference-style extraction.
- Uploading video to cloud services.
- Bypassing YouTube restrictions, DRM, login walls, or download protections.

## UX requirements

Main screen should contain:
- Project name and project location.
- `Import Local Video` action.
- URL field and `Analyze URL` / `Import URL` action.
- Source validation state.
- Video preview.
- Metadata panel.
- Import progress and cancel action where safe.
- Clear message when a URL is unsupported, no permitted URL adapter is available, or the user's rights attestation is missing.

Do not make URL import appear guaranteed. If the app cannot obtain the video through a permitted, implemented adapter, explain that the user must provide an authorized local file.

## Technical design

Suggested modules:

```text
src/
  app/
    main.py
    main_window.py
  core/
    config.py
    logging_config.py
    errors.py
  media/
    models.py
    probe.py
    source_adapters/
      base.py
      local_file.py
      authorized_url.py
  projects/
    project_service.py
    repository.py
  ui/
    views/
    widgets/
  storage/
    database.py
tests/
scripts/
```

Define a `MediaSource` model aligned with `CORE_CONTRACTS.md` §2 with:
- `source_id`
- `source_type` (`local_file` or `authorized_url`)
- `display_name`
- `local_path` when available
- `source_uri` only when needed
- `authorization_status` (records user rights attestation and adapter availability—never presented as independently verified ownership)
- `import_status`
- `source_fingerprint` (streaming hash or equivalent identity)
- `created_at` (UTC)
- `schema_version`

Define a `MediaMetadata` model aligned with `CORE_CONTRACTS.md` §3 with:
- duration (canonical `MediaTime` plus derived display value)
- width and height
- frame rate as a rational numerator/denominator (`frame_rate_num`, `frame_rate_den`) and CFR/VFR indicator (`cfr`, `vfr`, `unknown`)
- stream time base and start-time/offset metadata when present
- video codec
- audio codec and stream presence
- pixel format (and bit depth/HDR/color metadata when present)
- rotation/orientation metadata when present
- bitrate when available
- file size
- container format

Use `ffprobe` through a safe subprocess invocation with argument arrays, explicit timeout, and bounded captured output. Never build shell command strings from user input. Validate file paths and handle unusual filenames.

## V1.1 clarifications and required contracts

### Local-first ingestion and URL authorization
- Local-file import is the required and dependable Phase 1 path.
- URL input is a validation/adapter entry point, not a guarantee that arbitrary websites can be downloaded.
- A user's confirmation that they own or are authorized to process a video is recorded as a **user attestation**. Do not present it as independently verified ownership or legal clearance.
- Implement only explicitly supported provider adapters with a permitted acquisition method. Do not build a generic downloader or bypass login, DRM, access controls, or platform protections.
- Whether a permitted URL provider adapter is included in the MVP is `Decision required` (decide before Phase 1 completion). If no permitted adapter is configured, URL acquisition must remain clearly disabled/unavailable and guide the user to import an authorized local file.

### Media compatibility and preview backend
- Create and maintain a tested **media compatibility matrix** (`Decision required` before Phase 1 exit for the initial supported codec/container/pixel-format list). Record container, video/audio codecs, pixel format/bit depth when available, CFR/VFR, rotation metadata, HDR/color metadata when present, and known preview/render limitations. `ffprobe` recognition alone does not prove successful playback or rendering.
- Select and document an actual preview playback backend (`Decision required` during Phase 1 after checking compatibility with the chosen PySide6/FFmpeg stack). Keep probing, preview decoding/playback, and rendering capabilities distinct: a file may be `probeable` without being `previewable` or `renderable`.

### Source identity and safe handling
- Store a stable source identity/fingerprint. A streaming hash may be used; do not block the UI while hashing large files.
- Treat video files, containers, subtitles, metadata, and URLs as untrusted input data. Never execute embedded scripts or commands.
- Validate URL schemes and local paths. Use subprocess argument arrays, explicit timeouts, and bounded output capture.

## Acceptance criteria

- [ ] App launches on supported Windows environment.
- [ ] User can create a project.
- [ ] User can import a supported local video.
- [ ] `ffprobe` metadata is displayed correctly for valid test files.
- [ ] Unsupported/corrupt files produce actionable errors.
- [ ] Preview playback and seeking work for supported media.
- [ ] URL validation rejects malformed and unsupported URLs.
- [ ] URL processing does not bypass access restrictions or platform protections.
- [ ] Source file hash or equivalent identity is recorded; source is not modified.
- [ ] Project metadata persists after app restart.
- [ ] Tests cover valid media, missing FFmpeg, corrupt media, timeout, and invalid URL.
- [ ] Supported input compatibility matrix is documented and backed by representative test fixtures.
- [ ] UI distinguishes `probeable`, `previewable`, and `renderable` where those capabilities differ.
- [ ] Unsupported HDR, VFR, rotation, pixel formats, or audio layouts produce a documented warning or fallback rather than silent misinterpretation.
- [ ] Rights confirmation is stored as a user attestation, not labelled verified ownership.
- [ ] URL acquisition is disabled or marked unavailable when no permitted adapter is configured.
- [ ] Preview backend choice and supported formats are documented and tested.

## Manual QA

1. Launch the app from a clean setup.
2. Import an MP4 with video and audio.
3. Import a video-only file.
4. Import a corrupt file and verify the error.
5. Test a filename containing spaces and non-ASCII characters.
6. Paste a malformed URL.
7. Restart the app and reopen the project.
8. Verify the original source file hash has not changed.

## Deliverables

- Runnable application shell.
- Media import and probe service.
- Basic source preview and documented preview backend choice.
- Tested media compatibility matrix.
- SQLite project metadata (`PRAGMA user_version == 3`) plus optional backward-compatible V1.2 semantic sidecar storage (`semantic_highlights.json`) for project-scoped participants, semantic events, highlight requests, and cached analysis metadata (see `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` §5, §8).
- Automated tests and setup instructions.
- `PROGRESS.md` updated with limitations and open decisions.

## Claude Code execution instruction

Inspect the repository first and review `CORE_CONTRACTS.md` (§1–§3). Preserve existing files. Implement only Phase 1. Do not create placeholder implementations for later phases. Run tests and launch the app or provide reproducible verification commands before reporting completion.
