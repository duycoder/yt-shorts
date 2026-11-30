# Phase 5 — Editing & Effects Engine

## Objective

Provide a reusable editing pipeline for cuts, transitions, zooms, slow motion, speed changes, titles, captions, audio processing, and visual polish. Effects must be configurable and applied through structured edit instructions rather than scattered hardcoded FFmpeg strings.

## Editing capabilities

### Timing and motion
- Hard cuts.
- Crossfades where appropriate.
- Punch-in / punch-out zoom.
- Slow motion when source frame rate and motion quality allow it.
- Speed ramping with configurable curves.
- Freeze frame or brief emphasis hold.
- Avoid applying effects to every moment automatically.

### Text and graphics
- Headline/title overlay.
- Player/team labels only when verified or user-entered.
- Animated captions from user-authored/imported subtitle tracks (or optional speech-to-text transcription when configured).
- Font, size, color, stroke, shadow, placement, and animation settings.
- Templates for top headline, lower third, and callout.
- Text-safe areas and collision avoidance with broadcast graphics.

### Audio
- Loudness normalization.
- Fade-in/fade-out.
- Optional ducking under narration.
- Optional music and sound effects from user-provided or properly licensed assets.
- Audio peak clipping checks.
- Keep original commentary by default unless the user changes it.

### Color and image
- Optional contrast/saturation presets.
- No destructive modification of source.
- Keep color effects adjustable and reversible.

## Edit decision model

Define typed operations following the envelope in `CORE_CONTRACTS.md` §9, such as:
- `Cut`
- `Transition`
- `Zoom`
- `SpeedChange`
- `FreezeFrame`
- `TextOverlay`
- `CaptionTrack`
- `AudioGain`
- `AudioFade`
- `MusicTrack`
- `ColorAdjustment`

Each operation includes:
- `operation_id` and `operation_type`
- `schema_version`
- `time_range` (`start` and `end` as `MediaTime` with explicit `timeline_domain`: `source`, `composition`, or `output`)
- validated operation-specific `parameters` (with explicit `coordinate_space` on spatial fields)
- `enabled` flag
- deterministic `order`/layer value where ordering matters
- optional source/evidence reference when relevant

The renderer translates these validated operations into a controlled FFmpeg filter graph or staged render steps.

## UX requirements

- Effects panel with enable/disable toggles.
- Preset controls for zoom intensity and slow-motion frequency.
- Caption preview and style controls.
- Title editor with safe-area preview.
- Audio source and volume controls.
- Before/after preview for supported effects.
- Reset-to-default for each operation.

## Quality constraints

- Avoid excessive transitions, shake, flashes, and sound effects.
- Never synthesize or misrepresent sports actions.
- Do not add fake scoreboards, fake player identities, or fabricated match facts.
- Avoid copyrighted music unless the user has rights or a suitable license.
- Do not imply that a generated edit is automatically cleared for commercial use.

## V1.1 clarifications and required contracts

### Typed operation envelope
Use the versioned typed envelope in `CORE_CONTRACTS.md` §9 (`operation_id`, `operation_type`, `schema_version`, `enabled`, `time_range` with explicit `timeline_domain`, validated `parameters`, deterministic `order`/layer, and optional source/evidence reference).

Do not store arbitrary or raw user-controlled FFmpeg command strings as edit operations. The renderer owns translation from validated operations to FFmpeg filter graphs or staged renders. Unknown or unsupported `operation_type` values must fail validation with an actionable error rather than being silently ignored.

### Coordinate and timing semantics
- Every `time_range` identifies its `timeline_domain` (`source`, `composition`, or `output`) and uses canonical `MediaTime`; never assume milliseconds on an unspecified timeline.
- Text, captions, and graphic positions declare their `coordinate_space` per `CORE_CONTRACTS.md` §7 (`source_normalized` or `output_normalized` by default; `pixel` only when paired with explicit frame dimensions and orientation).
- Speed changes, speed ramps, freeze frames, and overlapping transitions update the piecewise source-to-composition/output mapping defined in `CORE_CONTRACTS.md` §4.
- Audio operations consume the same piecewise timing map as video so synchronization is preserved.
- Define overlap and conflict behavior per operation type. If two operations conflict and no deterministic resolution rule exists, reject the composition with an actionable validation error rather than silently choosing an order.

### Deterministic render order
Document and test a stable render-stage order covering:
1. Source selection and accurate trim
2. Timeline mapping (speed changes, speed ramps, freeze holds, and overlapping transitions)
3. Composition transforms (vertical crop, fit/background, orientation normalization)
4. Visual effects, color adjustments, titles, and captions
5. Audio processing, normalization, ducking, and mixing
6. Encoding against the `OutputProfile` snapshot
7. Output validation

An implementation may execute this across multiple staged FFmpeg steps, provided preview and final render interpret the same operation model and stage ordering rules.

## Acceptance criteria

- [ ] Each effect can be enabled/disabled and parameterized.
- [ ] Edit operations are stored in a serializable project format with `schema_version`.
- [ ] Preview and render use the same operation parameters and ordering rules.
- [ ] Audio remains synchronized after speed changes, freeze frames, and transitions.
- [ ] Slow motion handles unsupported source frame rates with documented behavior.
- [ ] Captions can be authored/imported, edited, and repositioned without requiring optional speech-to-text transcription.
- [ ] Title overlays respect safe areas.
- [ ] Audio clipping and missing media assets are reported.
- [ ] Renderer rejects invalid, conflicting, unsupported, or out-of-bounds operations with actionable errors.
- [ ] Tests cover each operation and representative combinations.
- [ ] Every operation has a validated schema, parameter bounds, `timeline_domain`, and `coordinate_space` rules where applicable.
- [ ] Speed changes, transitions, captions, and audio are tested together for synchronization.
- [ ] Render-stage ordering is deterministic and covered by automated tests.
- [ ] No raw user-controlled FFmpeg command text is accepted as an operation.

## Deliverables

- Typed editing operation schema and conflict validator.
- Effects panel and preview.
- FFmpeg rendering integration.
- Caption/title system.
- Audio processing and tests.

## Claude Code execution instruction

Implement the editing engine as a separate layer over Phase 3's EDL/composition model and Phase 4's composition transform and coordinate contracts (`CORE_CONTRACTS.md` §4, §7–§9, §14). Keep style presets out of this phase; Phase 6 will package effect settings into reusable styles. Mode-aware editing recommendations use existing typed operations only; semantic selection never runs inside the renderer. Do not add effects merely for visual novelty—provide sensible defaults and user control.
