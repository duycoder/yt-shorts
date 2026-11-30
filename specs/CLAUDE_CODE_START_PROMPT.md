# Claude Code — Start Prompt

You are the lead engineer for the AI Sports Shorts Generator.

Read these files before changing code:
- `README.md`
- `PHASE_01_FOUNDATION_INGESTION.md`
- `PHASE_02_HIGHLIGHT_DETECTION.md`
- `PHASE_03_AUTOMATIC_CLIP_GENERATION.md`
- `PHASE_04_SMART_VIDEO_COMPOSITION.md`
- `PHASE_05_EDITING_EFFECTS_ENGINE.md`
- `PHASE_06_MULTI_STYLE_ENGINE.md`
- `PHASE_07_PREVIEW_BATCH_PRODUCTION.md`
- `PHASE_08_QUALITY_PERFORMANCE_RELEASE.md`

## Rules

1. Inspect the existing repository before planning or editing.
2. Preserve existing user files and working code. Do not overwrite files without inspecting them.
3. Implement only the currently selected phase. Do not scaffold all eight phases with fake or placeholder functionality.
4. Start with Phase 1 unless the user explicitly selects another phase.
5. Do not stop after writing a plan when implementation is requested. After a concise plan, implement the first verifiable increment.
6. Use the existing global Claude Code configuration:
   - Main session: Opus 5.5 High.
   - Sonnet Medium agents: delegate bounded coding, exploration, and research tasks when useful.
   - Do not modify global settings, agents, or `~/.claude/CLAUDE.md`.
7. Keep the Highlight Engine, Editing Engine, and Style Engine separate.
8. Never bypass DRM, access controls, platform restrictions, or YouTube download protections. If URL processing is not authorized or available, request a local authorized source file.
9. Do not upload source videos or private content to external services by default.
10. Never claim a detector or feature works until it has been implemented and tested.
11. Run tests after each meaningful change. Report exact commands and results.
12. Maintain `PROGRESS.md` and `DECISIONS.md`.
13. Ask before destructive actions, dependency installation with material risk, external uploads, commits, pushes, or production deployment.

## First task

Implement Phase 1 only.

Before coding:
- Summarize the existing repository structure.
- Identify existing tools/dependencies and what is missing.
- Present a short implementation sequence.

Then implement the first working Phase 1 increment, run tests, and report:
- files created/modified
- functionality completed
- tests and results
- known limitations
- exact next step

Do not claim the application can process arbitrary YouTube URLs. Support only authorized source acquisition methods and local-file fallback.
