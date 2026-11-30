# Phase 3 — Automatic Clip Generation

## Objective

Turn accepted highlight candidates into one or more short videos. This phase delivers the first end-to-end clip-generation MVP: import source → detect/review moments → cut clips → assemble short videos → export MP4 (preserving source aspect ratio or an explicit simple fit policy; smart 9:16 vertical reframing is delivered in Phase 4).

## User stories

- I can choose accepted highlights and generate clips.
- I can set target duration and maximum number of Shorts.
- I can choose whether moments are exported individually or combined.
- I can preview the generated sequence.
- I can export MP4 files without changing the source media.

## Functional requirements

### Clip selection
- Use accepted candidates by default.
- Allow manual selection and ordering.
- Allow target total duration, minimum/maximum segment duration, and maximum number of outputs.
- Do not trim away the key action just to meet a duration target.
- If no candidates are accepted, explain that the user must review or adjust analysis.

### Boundary handling
- Apply configurable pre-roll and post-roll.
- Snap to keyframes only when resulting deviation stays within a documented boundary tolerance; otherwise use accurate re-encoding.
- Preserve audio/video synchronization.
- Avoid duplicate moments across outputs unless the user explicitly allows reuse.
- Handle overlapping candidates by merge, trim, or user choice.

### Assembly
Support:
- One Short from multiple selected moments.
- Separate Short per candidate.
- Multiple Shorts generated from a longer list of candidates.
- Optional simple hard cuts between segments.

Smart vertical reframing belongs to Phase 4; advanced effects and style-specific transitions belong to Phase 5/6.

## Render architecture

Create an edit decision list (EDL) independent of FFmpeg commands, following `CORE_CONTRACTS.md` §4–§6.

`ClipSegment`:
- `segment_id`
- `source_id`
- canonical `source_start` and `source_end` (`MediaTime`; derived `source_start_ms` / `source_end_ms` may remain for display/compatibility)
- `output_order`
- `trim_reason`
- `linked_candidate_id`
- `schema_version`

`ShortComposition`:
- `composition_id`
- `revision_id`
- `title`
- `segments[]`
- `target_duration` (or derived `target_duration_ms`)
- `output_profile` (`output_profile_id` and/or immutable `OutputProfile` snapshot)
- `render_status`
- `schema_version`

Build a renderer that converts a validated EDL into a safe FFmpeg filter graph or controlled sequence of commands. Use subprocess argument arrays, timeouts, progress parsing, and cancellation. Never interpolate untrusted text into shell commands.

## UI requirements

- Highlight selection table with checkboxes.
- Drag/reorder or explicit move-up/down controls.
- Output mode: `Combine selected` / `One per highlight` / `Multiple Shorts`.
- Target duration and output count.
- Render progress and cancel.
- Output directory selection.
- Generated file list with duration, resolution, and playback action.

## Output defaults

- MP4 container.
- H.264 video and AAC audio where supported.
- Preserve source aspect ratio and source frame rate by default; offer configurable output frame rate.
- Do not force 60 FPS if source does not support it.
- Keep original audio unless user chooses otherwise; render valid video-only output when source has no audio.
- Store render settings, `OutputProfile` snapshot, and source-to-output segment mapping.

## V1.1 clarifications and required contracts

### Timebase and source-to-output mapping
Use the canonical `MediaTime` and piecewise mapping rules in `CORE_CONTRACTS.md` §3–§4. Millisecond values may be used for display and compatibility, but must not be the only source of truth for frame-accurate boundaries. Preserve source presentation timestamps and time bases, including VFR behavior. Do not derive VFR timestamps solely from `frame_index / nominal_fps`.

Every rendered composition must retain a mapping from each output interval to its source segment and source interval. Speed changes, freeze holds, and transitions introduced in later phases extend this mapping rather than replacing it with ambiguous timestamps.

### `OutputProfile`
Use the validated, versioned `OutputProfile` schema in `CORE_CONTRACTS.md` §6 (covering `profile_id`/`version`/`schema_version`, `container`, `video_codec`, `width`/`height`, `aspect_policy`, `frame_rate_mode` and rational rate, `pixel_format`, `video_quality_mode`/`video_quality_value`, `audio_mode`/`audio_codec`/`audio_sample_rate`/`audio_channel_policy`, `rotation_policy`, and `metadata_policy`). Destination folder, output naming, and collision/overwrite protection are governed by the render-job destination policy (`CORE_CONTRACTS.md` §10 and Phase 7), not embedded inside `OutputProfile`.

The Phase 3 default is MP4 with H.264 and AAC where supported, preserving source aspect ratio and source frame-rate behavior unless the user selects a tested alternative. Do not invent universal bitrate/CRF defaults (`Decision required` before finalizing preset quality values) or force 60 FPS. If the source has no audio, render valid video-only output and report that no audio stream is present.

### Phase boundary
Phase 3's MVP exit gate proves accurate clip selection, assembly, and export. Smart 9:16 reframing is delivered by Phase 4. Until Phase 4 is implemented, do not claim landscape footage has smart vertical composition; Phase 3 preserves source aspect ratio or uses an explicitly selected simple fit policy.

### Boundary and render policy
- Exact cuts take precedence over stream-copy speed. Re-encode when required to meet configured boundary tolerance (`Target pending` until approved for Phase 3) and A/V synchronization requirements.
- Keyframe snapping is allowed only when resulting boundary deviation is within the explicit documented tolerance and is visible to the user where material.
- Record render mode, `OutputProfile` snapshot, and source-to-output mapping in the render manifest.
- Validate the final file against its `OutputProfile`; an FFmpeg exit code alone does not prove a valid output.

## Acceptance criteria

- [ ] Accepted candidates can be rendered as individual clips.
- [ ] Multiple candidates can be combined in chosen order.
- [ ] Multiple Shorts can be generated from a candidate set.
- [ ] Output durations and segment boundaries are correct within documented tolerance.
- [ ] Audio remains synchronized.
- [ ] Render cancellation cleans temporary files safely.
- [ ] Existing output files are not silently overwritten.
- [ ] Source files remain unchanged.
- [ ] Output can be played in the app and a standard media player.
- [ ] Tests cover overlaps, zero candidates, corrupt segments, long filenames, cancellation, and overwrite protection.
- [ ] `OutputProfile` is schema-validated and persisted with each composition/render.
- [ ] CFR and VFR fixtures verify source-to-output timing.
- [ ] Frame rates are represented rationally, including fractional rates.
- [ ] Video-only sources render without fabricated or required audio.
- [ ] Preview/export metadata reports the actual rendered profile and any fallback.
- [ ] Phase 3 documentation distinguishes clip-generation MVP from Phase 4 vertical reframing.

## MVP exit gate

A user can:
1. Import a local sports video.
2. Run Phase 2 analysis.
3. Accept or adjust at least one candidate.
4. Generate one or more short MP4 clips (without yet requiring Phase 4 smart vertical reframing).
5. Play the exported MP4.

Do not start advanced visual effects before this workflow is reliable.

## Deliverables

- EDL model and validation.
- `OutputProfile` schema and persistence.
- Clip selection and composition UI.
- FFmpeg renderer.
- Export history and tests.
- End-to-end clip-generation MVP demonstration.

## Claude Code execution instruction

Build on Phase 1, Phase 2, and `CORE_CONTRACTS.md` (§3–§6, §14). Implement only Phase 3 and make the complete clip-generation MVP workflow work. Prioritize reliability and accurate cuts over visual polish. Run an end-to-end test using a legally usable sample video.

## V1.2 semantic highlights extension reconciliation

Mode-specific boundary/context policies (Smash setup/contact/outcome, Rally continuity with explicit `partial` disclosure if clipped, Defense incoming attack + recovery) and `HighlightRequest` provenance feed into the existing `ClipSegment`/`ShortComposition` EDL and Phase 3 assembly modes (`Combine selected`, `One per highlight`, `Multiple Shorts`) without introducing a second rendering pipeline or filling duration/count shortages with unrelated events.
