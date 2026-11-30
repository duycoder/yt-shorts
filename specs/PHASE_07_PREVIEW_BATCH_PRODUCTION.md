# Phase 7 — Preview, Timeline Editing & Batch Production

## Objective

Give users control over AI-generated results before export and support reliable batch production of multiple Shorts.

## User stories

- I can preview the full composition and each segment.
- I can adjust clip order and boundaries.
- I can remove, replace, or regenerate a segment.
- I can change a style and re-render without repeating highlight analysis.
- I can queue multiple outputs and monitor progress.

## Timeline and revision capabilities

- Multi-segment timeline with source timestamps.
- Segment trim handles or numeric timestamp fields.
- Reorder segments.
- Split and merge segments.
- Replace a segment with another accepted candidate.
- Toggle effects per segment.
- Change title/captions and style profile.
- Undo/redo for user edits.
- Save revisions without destroying prior versions.

## Preview requirements

- Preview should use the same edit decision model as final render.
- If preview quality is reduced for performance, clearly label it as preview quality.
- Show render/output aspect ratio and safe areas.
- Preview audio and caption timing.
- Warn when preview cannot accurately represent a specific effect.

## Batch queue

Each job should have:
- job ID
- project and composition IDs
- selected style profile and version
- output settings
- status (`queued`, `running`, `completed`, `failed`, `cancelled`)
- progress
- error details
- output path
- start/end timestamps

Support:
- queue multiple compositions
- pause/cancel where safe
- retry failed jobs
- avoid overwriting existing files
- resume queue after app restart if job state is recoverable
- limit concurrent renders based on available resources

## Export naming

Provide a configurable naming template, for example:
`{project}_{sport}_{style}_{sequence}_{date}.mp4`

Sanitize filenames and prevent path traversal. Show final output path before rendering.

## Acceptance criteria

- [ ] User can reorder, trim, split, merge, remove, and replace timeline segments.
- [ ] Undo/redo works for supported editing operations.
- [ ] Style can be changed without rerunning highlight detection.
- [ ] Preview and final render are consistent within documented limits.
- [ ] Batch jobs show accurate progress and final status.
- [ ] Failed jobs expose actionable error information.
- [ ] Queue can recover or clearly report non-recoverable jobs after restart.
- [ ] Output naming is safe and collision-resistant.
- [ ] No output is silently overwritten.
- [ ] Tests cover queue state transitions, cancellation, retry, restart recovery, and edit history.

## Deliverables

- Timeline editor.
- Preview pipeline.
- Revision/undo-redo model.
- Batch render queue.
- Export naming and job persistence.
- Automated and manual QA checklist.

## Claude Code execution instruction

Reuse the existing edit decision and render models. Do not build a separate rendering path for the timeline. Prioritize correctness and predictable recovery over adding many UI controls at once.
