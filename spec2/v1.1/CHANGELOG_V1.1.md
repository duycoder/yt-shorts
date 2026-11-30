# Change Log — Specification V1.1

## Scope

V1.1 reconciles confirmed contradictions, missing cross-phase contracts, and unverifiable assumptions found in the original `AI_Sports_Shorts_Generator_Specs.zip` (V1.0), and corrects additional defects caught while auditing the candidate V1.1 draft. It preserves the original product vision, eight-phase roadmap, Highlight/Editing/Style engine separation, non-destructive workflow, and desktop-application scope.

These changes are **specification corrections only**; they do not claim that the application, any detector, or any release benchmark has been implemented or verified.

## Added deliverable files

- `CORE_CONTRACTS.md` — normative shared contracts for stable IDs & schema versions (§2), canonical rational `MediaTime` & VFR rules (§3), timeline domains & piecewise mapping (§4), EDL entities (§5), `OutputProfile` (§6), coordinate spaces (§7), tracker observations vs. composition transforms (§8), typed edit-operation envelopes (§9), immutable render-job manifests & crash recovery (§10), detector evidence/score semantics (§11), error/fallback reporting (§12), and phase integration gates (§13).
- `CHANGELOG_V1.1.md` — this change log with exact file/heading citations.
- `SPEC_AUDIT_REPORT_V1.1.md` — full severity-ranked issue matrix (`P0`/`P1`/`P2`), candidate V1.1 reconciliation fixes, open owner decisions with phase gates, and optional improvements.

## Material changes by file and heading

### `README.md`
- **`## Product objective` & `## V1.1 implementation boundary`**: Clarified local-file ingestion as the dependable MVP path, scoped URL ingestion to explicitly implemented permitted adapters, distinguished user rights attestation from proof of ownership, and clarified that vertical MP4 output arrives in Phase 4.
- **`## Package contents`**: Synchronized inventory 1-to-1 with the 13 Markdown files packaged in `AI_Sports_Shorts_Generator_Specs_V1.1.zip` (excluding the audit prompt).
- **`## Architecture principles`**: Refined Principle 3 to separate untrusted media/external data from inspected project code and tests; added Principles 11–12 establishing `CORE_CONTRACTS.md` precedence and the Phase 3 vs. Phase 4 boundary.
- **`## Global Claude Code model policy`**: Removed hardcoded `Opus 5.5` / `Fable advisor` dependencies so the prompt uses the user's actual global Claude Code configuration.

### `CLAUDE_CODE_START_PROMPT.md`
- **`## Rules` (Rules 4, 6, 8, 12–15) & `## First task`**: Resolved the P0 contradiction where Rule 4 allowed selecting another phase while `## First task` forced Phase 1 unconditionally; added `CORE_CONTRACTS.md` reading/precedence checks, prerequisite checks before later phases, stop-and-report rules for architecture conflicts or pending owner decisions, non-hardcoded model configuration, and fixed duplicate rule numbering (`13./14./13.` → `13./14./15.`) from the candidate V1.1 draft.
- **`## Verification standard`**: Added explicit reporting rules distinguishing automated tests, manual checks, unavailable dependencies, and unverified assumptions.

### `PHASE_01_FOUNDATION_INGESTION.md`
- **`## UX requirements`**: Replaced "authorization cannot be verified" with missing rights attestation / unavailable permitted adapter wording so UX does not imply automated ownership verification.
- **`## Technical design`**: Aligned `MediaSource` (`authorization_status`, `source_fingerprint`, UTC `created_at`, `schema_version`) and `MediaMetadata` (`MediaTime`, rational FPS, CFR/VFR flag, time base/offset, rotation, HDR/color metadata) with `CORE_CONTRACTS.md` §2–§3.
- **`## V1.1 clarifications and required contracts` & `## Acceptance criteria` & `## Claude Code execution instruction`**: Distinguished `probeable`, `previewable`, and `renderable` states; marked supported input compatibility matrix, preview backend selection, and MVP URL adapter scope as `Decision required`; moved V1.1 clarifications ahead of acceptance criteria and referenced `CORE_CONTRACTS.md`.

### `PHASE_02_HIGHLIGHT_DETECTION.md`
- **`## Detection pipeline` & `## Data model`**: Aligned sampling timestamps and `HighlightCandidate` with canonical `MediaTime` (`CORE_CONTRACTS.md` §3) and unified `evidence[]` metadata with `CORE_CONTRACTS.md` §11.
- **`## Sport profiles`, `## V1.1 clarifications and required contracts`, `## Evaluation approach`, & `## Acceptance criteria`**: Added explicit detector capability states (`implemented_evaluated`, `implemented_not_yet_evaluated`, `heuristic`, `unavailable`), separated `overall_score` (ranking aid) from `confidence_label` (detection/evidence confidence), and marked MVP sport/event scope (`Decision required`), ML runtime (`Decision required`), and accuracy/tolerance thresholds (`Target pending`).

### `PHASE_03_AUTOMATIC_CLIP_GENERATION.md`
- **`## Objective`, `## Assembly`, `## Output defaults`, & `## MVP exit gate`**: Clarified that Phase 3 delivers accurate clip selection, assembly, and MP4 export (preserving source aspect ratio or simple fit), while Phase 4 delivers smart 9:16 vertical reframing.
- **`## Render architecture`**: Aligned `ClipSegment` (`segment_id`, canonical `MediaTime`, `schema_version`) and `ShortComposition` (`revision_id`, `OutputProfile` snapshot, `schema_version`) with `CORE_CONTRACTS.md` §5.
- **`## V1.1 clarifications and required contracts` & `## Acceptance criteria`**: Integrated `MediaTime`, piecewise mapping, and `OutputProfile` (`CORE_CONTRACTS.md` §6), removed output naming/collision policy from `OutputProfile` (reconciling the candidate V1.1 schema mismatch with `CORE_CONTRACTS.md` §6), and marked quality defaults (`Decision required`) and boundary tolerance (`Target pending`).

### `PHASE_04_SMART_VIDEO_COMPOSITION.md`
- **`## Composition modes` & `## Technical requirements`**: Referenced `CORE_CONTRACTS.md` §7 coordinate spaces and clarified manual vs. detected broadcast protection.
- **`## V1.1 clarifications and required contracts` & `## Acceptance criteria`**: Separated timestamped tracker observations (`MediaTime`, now formally defined in `CORE_CONTRACTS.md` §3.1) from composition crop transforms, defined low-confidence safe fallbacks, and qualified preview/render crop parity against documented geometry/timing rules.

### `PHASE_05_EDITING_EFFECTS_ENGINE.md`
- **`## Editing capabilities — Text and graphics`**: Clarified that animated captions support user-authored/imported subtitle tracks as well as optional transcription so Phase 5 does not implicitly require optional Whisper transcription.
- **`## Edit decision model`, `## V1.1 clarifications and required contracts`, & `## Acceptance criteria`**: Aligned operations with the typed envelope in `CORE_CONTRACTS.md` §9 (`schema_version`, `timeline_domain`, `MediaTime`, `coordinate_space` including `pixel` with explicit frame dimensions, deterministic `order`, explicit conflict errors, and documented 7-stage render ordering).
- **`## Claude Code execution instruction`**: Updated stale reference ("over Phase 3's composition model") to include Phase 4's composition transforms and coordinate contracts.

### `PHASE_06_MULTI_STYLE_ENGINE.md`
- **`## Style schema`, `## V1.1 clarifications and required contracts`, & `## Acceptance criteria`**: Added `schema_version`, defined managed local/bundled asset records (ID, version/hash, type, license metadata), distinguished `required` vs. `optional` missing-asset handling, required immutable asset snapshots in queued render jobs, and separated measured vs. inferred reference-analysis properties with provenance.

### `PHASE_07_PREVIEW_BATCH_PRODUCTION.md`
- **`## Timeline and revision capabilities`, `## Batch queue`, & `## Export naming`**: Added `revision_id`, `attempt_id`, `interrupted` state (and clarified queue-level vs. optional job-level `paused`), and explicitly separated export naming/collision policy from `OutputProfile`.
- **`## V1.1 clarifications and required contracts` & `## Acceptance criteria`**: Defined immutable queue-time manifests, collision-safe retries, temporary-output validation prior to atomic finalization, and explicit restart tests covering `running`-at-shutdown transitioning to `interrupted`; marked checkpointed mid-render resume as `Decision required`.

### `PHASE_08_QUALITY_PERFORMANCE_RELEASE.md`
- **`## Quality validation`, `## Performance and resource management`, & `## Security and privacy`**: Bound validation to the queued job's `OutputProfile` snapshot, corrected overbroad "never execute code from a repository" wording, and grounded performance profiling in explicit hardware/media context.
- **`## V1.1 clarifications and required contracts`, `## Acceptance criteria`, & `## Release gate`**: Added evidence-mapped QA matrix requirements and marked hardware specs (`Decision required`) and performance thresholds (`Target pending`) rather than fabricating numbers.

## Deliberately not added

- No specific AI model vendor, architecture, or cloud API selection.
- No fabricated precision/recall targets, temporal tolerances, benchmark numbers, minimum/recommended hardware specs, or universal bitrate/CRF values.
- No untested codec/container compatibility claims.
- No extra services, workflow engines, or distributed infrastructure beyond desktop-app contracts.
- No application source-code edits, dependency installs, or global setting changes.

## Open product-owner decisions

| ID | Decision / Field | Decide By | Status |
|---|---|---|---|
| OD-1 | Initial supported input codec/container/pixel-format matrix and preview playback backend | Phase 1 exit | `Decision required` |
| OD-2 | Whether any permitted URL provider adapter is included in the MVP (vs. local-file only) | Phase 1 exit | `Decision required` |
| OD-3 | Which sports and event categories are in scope for the initial MVP | Phase 2 exit | `Decision required` |
| OD-4 | Specific CV/ML detector implementations and local runtime stack | Phase 2 / Phase 4 | `Decision required` |
| OD-5 | Approved detector recall/precision, boundary error, and temporal tolerance thresholds | Phase 2 exit / Phase 8 gate | `Target pending` |
| OD-6 | Allowed cut-boundary rounding/keyframe-snap deviation tolerance | Phase 3 exit | `Target pending` |
| OD-7 | Default `OutputProfile` video quality values and platform-specific export presets | Phase 3 / Phase 4 exit | `Decision required` |
| OD-8 | Whether verified mid-render checkpoint resume will be implemented (absent it, interrupted jobs restart safely) | Phase 7 exit | `Decision required` |
| OD-9 | Representative minimum/recommended Windows hardware specifications | Phase 8 release gate | `Decision required` |
| OD-10 | Approved import, preview, analysis, memory, and rendering performance thresholds | Phase 8 release gate | `Target pending` |
