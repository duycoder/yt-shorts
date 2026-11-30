# Phase 3 — Automatic Clip Generation

## Objective

Turn accepted highlight candidates into one or more short videos. This phase delivers the first end-to-end MVP: import source → detect/review moments → cut clips → assemble Shorts → export.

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
- Snap to keyframes only when it does not materially alter timing; otherwise use accurate re-encoding.
- Preserve audio/video synchronization.
- Avoid duplicate moments across outputs unless the user explicitly allows reuse.
- Handle overlapping candidates by merge, trim, or user choice.

### Assembly
Support:
- One Short from multiple selected moments.
- Separate Short per candidate.
- Multiple Shorts generated from a longer list of candidates.
- Optional simple hard cuts between segments.

Advanced effects and style-specific transitions belong to Phase 5/6.

## Render architecture

Create an edit decision list (EDL) independent of FFmpeg commands.

`ClipSegment`:
- source_id
- source_start_ms
- source_end_ms
- output_order
- trim_reason
- linked_candidate_id

`ShortComposition`:
- composition_id
- title
- segments[]
- target_duration_ms
- output_profile
- render_status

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
- Preserve source frame rate by default; offer configurable output frame rate.
- Do not force 60 FPS if source does not support it.
- Keep original audio unless user chooses otherwise.
- Store render settings and source-to-output segment mapping.

## Acceptance criteria

- [x] Accepted candidates can be rendered as individual clips.
- [x] Multiple candidates can be combined in chosen order.
- [x] Multiple Shorts can be generated from a candidate set.
- [x] Output durations and segment boundaries are correct within one-frame tolerance on the badminton acceptance clip.
- [x] Audio remains synchronized; ffprobe reports both streams start at 0 and differ in duration by 6.5 ms.
- [x] Render cancellation cleans temporary files safely.
- [x] Existing output files are not silently overwritten.
- [x] Source files remain unchanged.
- [x] Output plays in the in-app Qt player and FFplay.
- [x] Tests cover overlaps, zero candidates, corrupt boundaries, long filenames, cancellation, and overwrite protection.

## MVP exit gate

A user can:
1. Import a local sports video.
2. Run Phase 2 analysis.
3. Accept or adjust at least one candidate.
4. Generate one or more Shorts.
5. Play the exported MP4.

Do not start advanced visual effects before this workflow is reliable.

## Deliverables

- EDL model and validation.
- Clip selection and composition UI.
- FFmpeg renderer.
- Export history and tests.
- End-to-end MVP demonstration.

## Claude Code execution instruction

Build on Phase 1 and Phase 2. Implement only Phase 3 and make the complete MVP workflow work. Prioritize reliability and accurate cuts over visual polish. Run an end-to-end test using a legally usable sample video.
