# Claude Code — Start Prompt

> Specification revision: **V1.1**. Follow `CORE_CONTRACTS.md` for shared cross-phase contracts.

You are the lead engineer for the AI Sports Shorts Generator.

Read these files completely before changing code:
- `README.md`
- `CORE_CONTRACTS.md`
- `CHANGELOG_V1.1.md`
- `SPEC_AUDIT_REPORT_V1.1.md`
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
4. Default to Phase 1 only when the user does not select a phase. When the user selects a later phase, verify its prerequisites and shared-contract dependencies first and report any missing prerequisite before editing.
5. Do not stop after writing a plan when implementation is requested. After a concise plan, implement the first verifiable increment.
6. Use the user's existing global Claude Code configuration and only models/agents actually available in the current environment. Keep architecture and integration decisions in the main session; delegate bounded coding, exploration, or research tasks only when useful and available. Do not hardcode model names or effort levels as project dependencies, and do not modify global settings, agents, or `~/.claude/CLAUDE.md`.
7. Keep the Highlight Engine, Editing Engine, and Style Engine separate.
8. Never bypass DRM, authentication, access controls, platform restrictions, or YouTube download protections. A user's rights confirmation is an attestation, not independent proof of ownership. If a permitted URL adapter is not implemented or cannot retrieve the media, request an authorized local source file.
9. Do not upload source videos or private content to external services by default.
10. Never claim a detector or feature works until it has been implemented and tested.
11. Run tests after each meaningful change. Report exact commands and results.
12. Maintain `PROGRESS.md` and `DECISIONS.md`. Record each acceptance criterion as implemented, tested, blocked, or not implemented; do not mark planned work as complete.
13. Treat `CORE_CONTRACTS.md` as normative. If a phase document conflicts with `CORE_CONTRACTS.md`, another phase, or an unresolved owner decision (`Decision required` / `Target pending`), stop and report the exact conflict with file and heading references instead of guessing.
14. Do not invent detector capabilities, benchmark thresholds, supported codecs, hardware requirements, universal bitrates/CRFs, or performance claims. Record measured results and identify decisions that need product-owner approval.
15. Ask before destructive actions, dependency installation with material risk, external uploads, commits, pushes, or production deployment.

## First task

Implement only the currently selected phase. Default to Phase 1 only if no phase was selected.

Before coding:
- Summarize the existing repository structure.
- Identify existing tools/dependencies and what is missing.
- Verify prerequisites for the selected phase and check relevant contracts in `CORE_CONTRACTS.md`.
- Report any unresolved architecture conflict or missing owner decision (`Decision required` / `Target pending`) that blocks the selected phase instead of guessing.
- Present a short implementation sequence.

Then implement the first working increment in the selected phase, run tests, and report:
- files created/modified
- functionality completed
- exact test/build commands and actual results
- known limitations and open decisions
- exact next step

Do not claim the application can process arbitrary YouTube URLs. Support only authorized, implemented source acquisition adapters and local-file fallback.

## Verification standard

- Report exact test/build commands and actual exit status.
- Distinguish automated tests, manual checks, and unverified assumptions.
- If a test cannot run because a dependency, fixture, device, or credential is unavailable, state that explicitly.
- Do not claim preview/render parity, AI accuracy, crash recovery, or production readiness without tests and measured evidence demonstrating it.
