# AI Sports Shorts Generator — Specification Pack

This package contains eight implementation specifications for a Windows desktop application that turns **videos the user owns or is authorized to process** into short-form sports highlight videos.

## Product objective

The user supplies an authorized local video file or a YouTube URL for content they own or are authorized to use. The application analyzes the footage, proposes exciting moments, creates short clips, applies a chosen editing style, previews the result, and exports vertical MP4 videos.

The uploaded badminton Short is the **visual reference for a possible output style**, not a source from which the application should extract or reuse footage. Its broad reference characteristics are:
- Short-form sports highlight presentation.
- Badminton match footage and on-screen broadcast information.
- Prominent headline treatment.
- Fast, focused presentation of rally/action moments.
- Vertical social-video framing.

Do not hardcode this one style. The product must support multiple sports and an extensible style system.

## Package contents

| File | Scope |
|---|---|
| `PHASE_01_FOUNDATION_INGESTION.md` | Desktop foundation, source input, metadata, preview |
| `PHASE_02_HIGHLIGHT_DETECTION.md` | Candidate moment detection, scoring, review |
| `PHASE_03_AUTOMATIC_CLIP_GENERATION.md` | Cut, trim, sequence, multi-Short output |
| `PHASE_04_SMART_VIDEO_COMPOSITION.md` | Vertical framing, tracking, safe areas |
| `PHASE_05_EDITING_EFFECTS_ENGINE.md` | Effects, captions, audio, render pipeline |
| `PHASE_06_MULTI_STYLE_ENGINE.md` | Presets, reference analysis, custom styles, auto style |
| `PHASE_07_PREVIEW_BATCH_PRODUCTION.md` | Timeline review, revisions, batch export |
| `PHASE_08_QUALITY_PERFORMANCE_RELEASE.md` | QA, performance, packaging, release readiness |
| `CLAUDE_CODE_START_PROMPT.md` | Prompt to start implementation in Claude Code |

## Suggested stack

- Python 3.12+
- PySide6 desktop GUI
- FFmpeg / ffprobe for media inspection and rendering
- OpenCV for frame processing
- PySceneDetect where useful for scene boundaries
- Whisper-compatible speech-to-text as an optional component
- Pluggable computer-vision models for person/player/ball/action detection
- SQLite for local project and job metadata
- Pydantic or dataclasses for validated internal models
- pytest for automated tests

Do not make every AI dependency mandatory in the first milestone. Define interfaces and provide deterministic fallback behavior where practical.

## Architecture principles

1. **Separate the Highlight Engine, Editing Engine, and Style Engine.**
2. Keep source media unchanged. All processing is non-destructive.
3. Never execute downloaded repository code or arbitrary media-supplied scripts.
4. Do not bypass DRM, access controls, platform restrictions, or YouTube download protections.
5. If a YouTube URL cannot be processed through an authorized method, ask the user to provide a local file or authorized export.
6. Do not upload private source videos to external AI services by default. Any external processing must be opt-in and clearly disclosed.
7. AI-generated timestamps and scores are suggestions, not guaranteed truth. Always allow user review.
8. Never promise that generated content is copyright-safe or eligible for monetization.
9. Keep rendering reproducible: save source references, edit decisions, style settings, app version, and render settings.
10. Implement one phase at a time. Do not scaffold all phases with fake functionality.

## Definition of done for every phase

- Acceptance criteria are implemented.
- Automated tests cover core behavior and failure cases.
- A manual verification checklist is completed.
- No unrelated files are modified.
- `PROGRESS.md` is updated with actual work and test results.
- Known limitations are documented.

## Global Claude Code model policy

Use the user's existing global Claude Code configuration:
- Main session: Opus 5.5, High effort.
- `code-explorer`, `worker`, `researcher`: Sonnet, Medium effort when explicitly delegated.
- Fable advisor according to the existing advisor rules.

Do not change global settings or global agents. Delegate bounded implementation and research tasks to Sonnet agents where useful; keep architecture, decisions, integration review, and difficult debugging in the main session.
