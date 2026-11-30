# AI Sports Shorts Generator — Specification Pack

> Specification revision: **V1.1** (extended by **V1.2**: `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` — **Badminton-first, Multi-sport by design** semantic highlight modes, Sport Registry, Participant identity contracts, and dynamic scalable UI). This revision clarifies cross-phase contracts and resolves audited inconsistencies while preserving the original eight-phase product roadmap.

This package contains eight implementation specifications for a Windows desktop application that turns **videos the user owns or is authorized to process** into short-form sports highlight videos.

## Product objective

The MVP uses an authorized local video file as its dependable source. Optional URL ingestion is supported only through an explicitly implemented, permitted provider adapter; a URL and a user's rights confirmation are an attestation, not independent proof of ownership or a guarantee of retrieval. The application analyzes the footage, proposes exciting moments, creates short clips, applies a chosen editing style, previews the result, and—once Phase 4 vertical composition is implemented—exports vertical MP4 videos.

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
| `README.md` | Product objective, architecture principles, and package guide |
| `CORE_CONTRACTS.md` | Normative shared contracts for IDs, time, timelines, coordinates, EDL, output profiles, edit operations, and render jobs |
| `CHANGELOG_V1.1.md` | Material V1.1 changes with reasons and exact file/heading citations |
| `SPEC_AUDIT_REPORT_V1.1.md` | Full issue matrix, confirmed defects, missing contracts, open owner decisions, and optional improvements |
| `CLAUDE_CODE_START_PROMPT.md` | Prompt to start phased implementation in Claude Code |
| `PHASE_01_FOUNDATION_INGESTION.md` | Desktop foundation, source input, metadata, preview |
| `PHASE_02_HIGHLIGHT_DETECTION.md` | Candidate moment detection, scoring, review |
| `PHASE_03_AUTOMATIC_CLIP_GENERATION.md` | Cut, trim, sequence, multi-Short output |
| `PHASE_04_SMART_VIDEO_COMPOSITION.md` | Vertical framing, tracking, safe areas |
| `PHASE_05_EDITING_EFFECTS_ENGINE.md` | Effects, captions, audio, render pipeline |
| `PHASE_06_MULTI_STYLE_ENGINE.md` | Presets, reference analysis, custom styles, auto style |
| `PHASE_07_PREVIEW_BATCH_PRODUCTION.md` | Timeline review, revisions, batch export |
| `PHASE_08_QUALITY_PERFORMANCE_RELEASE.md` | QA, performance, packaging, release readiness |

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
3. Treat media files, embedded metadata, subtitles, URLs, and downloaded artifacts as untrusted data. Never execute scripts, macros, or commands embedded in media. Inspect third-party repository code before running it; execute reviewed project code and tests only within the approved development workspace and normal security controls.
4. Do not bypass DRM, authentication, access controls, platform restrictions, or YouTube download protections.
5. If a YouTube URL cannot be processed through an authorized, implemented adapter, ask the user to provide an authorized local file or export.
6. Do not upload private source videos to external AI services by default. Any external processing must be opt-in and clearly disclosed.
7. AI-generated timestamps and scores are suggestions, not guaranteed truth. Always allow user review.
8. Never promise that generated content is copyright-safe or eligible for monetization.
9. Keep rendering reproducible: save source references, edit decisions, style settings, output profile snapshots, app version, and render settings.
10. Implement one phase at a time. Do not scaffold all phases with fake functionality.
11. `CORE_CONTRACTS.md` is the normative source for concepts shared across phases. A phase may add domain-specific detail but must not silently redefine a shared contract.
12. Phase 3 validates clip generation and export; Phase 4 adds vertical reframing. Do not describe pre-Phase-4 output as smart-framed vertical Shorts.

## Definition of done for every phase

- Acceptance criteria are implemented.
- Automated tests cover core behavior and failure cases.
- A manual verification checklist is completed.
- No unrelated files are modified.
- `PROGRESS.md` is updated with actual work and test results.
- Known limitations are documented.

## Global Claude Code model policy

Use the user's existing global Claude Code configuration and only the models and agents actually available in that environment. Keep architecture, decisions, integration review, and difficult debugging in the main session. Delegate bounded coding, exploration, or research tasks only when configured agents are available and the task can be isolated.

Do not hardcode a model name or effort level as a project dependency. Do not change global settings, global agents, or user-level instruction files.

## V1.1 implementation boundary

- Local-file ingestion is the dependable Phase 1 path. URL acquisition is an optional adapter, not a promise that arbitrary URLs can be downloaded.
- A user's rights confirmation is an attestation, not automated legal or ownership verification.
- Shared timestamps (`MediaTime`), coordinate spaces, timeline domains, EDL mapping, `OutputProfile`, edit-operation envelopes, and render-job snapshots are governed by `CORE_CONTRACTS.md`.
- Do not invent model capabilities, detector accuracy targets, supported media formats, hardware requirements, universal bitrates/CRFs, or performance thresholds. Measure what is implemented and mark unapproved targets as `Decision required` or `Target pending` (see `SPEC_AUDIT_REPORT_V1.1.md`).
- Phase-specific V1.1 clarification sections refine the phase they appear in. Where a clarification resolves an ambiguity, it takes precedence over a less-specific statement.
