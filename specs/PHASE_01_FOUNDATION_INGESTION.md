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
- Clear message when a URL is unsupported or authorization cannot be verified.

Do not make URL import appear guaranteed. If the app cannot obtain the video through a permitted route, explain that the user must provide an authorized local file.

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

Define a `MediaSource` model with:
- `source_id`
- `source_type` (`local_file` or `authorized_url`)
- `display_name`
- `local_path` when available
- `source_uri` only when needed
- `authorization_status`
- `import_status`
- `created_at`

Define a `MediaMetadata` model with:
- duration
- width and height
- frame rate as a rational or numerator/denominator
- video codec
- audio codec and stream presence
- pixel format
- bitrate when available
- file size
- container format

Use `ffprobe` through a safe subprocess invocation with argument arrays, timeout, and captured output. Never build shell command strings from user input. Validate file paths and handle unusual filenames.

## Acceptance criteria

- [ ] App launches on supported Windows environment.
- [ ] User can create a project.
- [ ] User can import a supported local video.
- [ ] ffprobe metadata is displayed correctly for valid test files.
- [ ] Unsupported/corrupt files produce actionable errors.
- [ ] Preview playback and seeking work for supported media.
- [ ] URL validation rejects malformed and unsupported URLs.
- [ ] URL processing does not bypass access restrictions or platform protections.
- [ ] Source file hash or equivalent identity is recorded; source is not modified.
- [ ] Project metadata persists after app restart.
- [ ] Tests cover valid media, missing FFmpeg, corrupt media, timeout, and invalid URL.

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
- Basic source preview.
- SQLite project metadata.
- Automated tests and setup instructions.
- `PROGRESS.md` updated with limitations.

## Claude Code execution instruction

Inspect the repository first. Preserve existing files. Implement only Phase 1. Do not create placeholder implementations for later phases. Run tests and launch the app or provide reproducible verification commands before reporting completion.
