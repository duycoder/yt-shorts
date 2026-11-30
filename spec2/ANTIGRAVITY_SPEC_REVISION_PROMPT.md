# Antigravity Prompt — AI Sports Shorts Generator Specification Audit & V1.1 Reconciliation

You are acting as a **principal software architect, technical specification reviewer, and documentation editor** for the AI Sports Shorts Generator.

Your task is to audit and improve the supplied specification pack. This is a **documentation/specification task only**. Do not implement the application, generate application source code, install dependencies, change global settings, or modify unrelated project files.

## 1. Source of truth

The input is the original ZIP:

`AI_Sports_Shorts_Generator_Specs.zip`

It contains ten Markdown files: `README.md`, `CLAUDE_CODE_START_PROMPT.md`, and `PHASE_01_FOUNDATION_INGESTION.md` through `PHASE_08_QUALITY_PERFORMANCE_RELEASE.md`.

Read every file completely before proposing or applying changes. Do not rely on filenames, prior summaries, or assumptions about phase contents. Preserve the source ZIP and original files unchanged.

If a V1.1 package or `CORE_CONTRACTS.md` is already present, treat it as a candidate revision to audit, not as proof that the work is correct. Verify it against the original source.

## 2. Product intent to preserve

Preserve the existing product vision and eight-phase roadmap:
1. Foundation & Video Ingestion
2. AI Sports Highlight Detection
3. Automatic Clip Generation
4. Smart Video Composition & Vertical Reframing
5. Editing & Effects Engine
6. Multi-Style Engine & Reference Analysis
7. Preview, Timeline Editing & Batch Production
8. Quality, Performance, Security & Release

Preserve these principles:
- Separate Highlight Engine, Editing Engine, and Style Engine.
- Non-destructive editing; never modify source media.
- Human review of AI-proposed highlights.
- EDL/edit decisions independent from raw FFmpeg command strings.
- Style changes do not require re-running highlight detection.
- Implement one phase at a time; do not create fake placeholders for later phases.
- Do not upload private source media to external AI services by default.
- Do not bypass DRM, authentication, access controls, or platform restrictions.

Do not redesign the product, remove features, or turn the specification into a generic enterprise architecture.

## 3. Audit method

Create an issue matrix before editing. For each finding, record:
- ID and severity (`P0`, `P1`, `P2`)
- exact source file and heading
- source statement or concise evidence
- issue type (`contradiction`, `missing contract`, `ambiguous behavior`, `unverifiable claim`, or `optional improvement`)
- concrete implementation/user risk
- minimum correction required
- whether it blocks the current phase or can be resolved at a later phase gate

Be strict:
- Do not label optional enhancements as blockers.
- Do not repeat a recommendation if the source already specifies it.
- Distinguish missing detail from contradiction.
- Cite exact file/heading references in the change log.
- Do not invent issues to justify adding documents.

Verify at least:
1. Phase-selection logic and First-task instructions in the Claude Code prompt.
2. Cross-phase data model and timebase consistency.
3. Source, composition, and output timeline mapping, including VFR/fractional FPS.
4. Phase 3 output-profile behavior versus Phase 4 vertical reframing.
5. Detector capabilities, ranking score semantics, confidence semantics, and evaluation evidence.
6. Tracking observations versus crop/composition transforms.
7. Edit-operation schemas, timeline domains, coordinate spaces, and deterministic ordering.
8. Style asset references and reference-analysis confidence/provenance.
9. Immutable render-job snapshots, retries, partial output handling, and crash recovery.
10. Security wording distinguishing untrusted media/repository content from reviewed project code and tests.
11. Supported media compatibility, preview backend, performance measurement, and release evidence.

## 4. Required deliverables

Produce a corrected **Specification V1.1** package containing:
- The same ten original Markdown files, revised only where a verified correction or necessary clarification is justified.
- One new `CORE_CONTRACTS.md` only if shared contracts are genuinely missing. Keep it concise and limited to concepts used across multiple phases.
- One `CHANGELOG_V1.1.md` listing each material change, its reason, and affected source file/heading.
- One `SPEC_AUDIT_REPORT_V1.1.md` distinguishing confirmed defects, missing contracts, open product-owner decisions, and optional improvements.

Package revised Markdown files at the ZIP root as:

`AI_Sports_Shorts_Generator_Specs_V1.1.zip`

Also preserve the original ZIP unchanged.

## 5. Do not fabricate

Do not invent:
- AI model vendors/names/capabilities
- detector precision/recall targets
- benchmark numbers
- minimum/recommended hardware
- universal bitrate, CRF, or FPS settings
- supported codecs/containers not tested
- legal conclusions about ownership/copyright

When unknown, define the decision/field, state when it must be decided, and mark it `Decision required` or `Target pending`. Do not silently guess.

A user's rights confirmation is an attestation, not independent proof of ownership. Local-file ingestion may be the dependable MVP path; URL acquisition remains limited to explicitly permitted, implemented provider adapters.

## 6. Shared contracts to consider

If the audit confirms they are needed, define:
- stable IDs and schema versions
- rational media timestamps and frame-rate representation
- CFR/VFR behavior and audio/video synchronization
- source, composition, and output timeline domains
- piecewise source-to-output mapping for speed changes/transitions
- EDL segment identity and bounds
- OutputProfile fields and fallback reporting
- source/output coordinate spaces
- tracker observations versus composition transforms
- typed edit-operation envelope
- immutable render-job snapshots and recovery semantics

Keep contracts implementable. Do not introduce a generalized workflow engine, plugin platform, distributed service architecture, or infrastructure outside the desktop-app scope.

## 7. Claude Code prompt corrections

The revised `CLAUDE_CODE_START_PROMPT.md` must:
- read README, all phase files, and shared contracts before editing
- inspect the actual repository before coding
- implement only the selected phase
- default to Phase 1 only when no phase is selected
- check prerequisites before a later phase
- stop and report unresolved architecture conflicts instead of guessing
- use the user's existing global Claude Code configuration without hardcoding model availability
- run tests and report exact commands/results
- update progress and decision records
- never claim a feature works until implemented and verified

## 8. Validation before delivery

Before packaging:
- Confirm all eight phase files remain present with original names and order.
- Confirm all ten original Markdown files remain represented.
- Check internal filenames and cross-references.
- Search for contradictory/stale instructions introduced by the revision.
- Confirm no acceptance criterion promises an unimplemented detector/capability.
- Confirm no numeric target was invented.
- Confirm security wording is precise and consistent.
- Confirm README inventory matches ZIP contents.
- Check Markdown headings, tables, code fences, and links.
- Keep the original ZIP untouched.

Run a final self-review: explain what changed, what did not change, and which decisions remain open. Do not say “implementation-ready” without qualifying owner decisions and untested assumptions.

## 9. Working sequence

1. Inventory and read all source files.
2. Produce issue matrix and audit report.
3. Apply only verified corrections.
4. Validate cross-file consistency.
5. Package the ZIP.
6. Present concise summary, severity-ranked findings, open decisions, and output paths.

If a correction cannot be justified from the source or reliable technical reasoning, do not add it. Preserve the original intent over adding more documentation.
