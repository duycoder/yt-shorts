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

- Multi-segment timeline with source timestamps (`MediaTime` per `CORE_CONTRACTS.md` §3–§4).
- Segment trim handles or numeric timestamp fields.
- Reorder segments.
- Split and merge segments.
- Replace a segment with another accepted candidate.
- Toggle effects per segment.
- Change title/captions and style profile.
- Undo/redo for user edits.
- Save immutable revisions (`revision_id`) without destroying prior versions.

## Preview requirements

- Preview should use the same edit decision model, timing map, and composition transforms as final render.
- If preview quality is reduced for performance, clearly label it as preview quality.
- Show render/output aspect ratio and safe areas.
- Preview audio and caption timing.
- Warn when preview cannot accurately represent a specific effect.

## Batch queue

Each job follows `CORE_CONTRACTS.md` §10 and includes:
- `job_id` and `attempt_id`
- `project_id`, `composition_id`, and immutable `revision_id`
- immutable snapshots of selected `StyleProfile` (with resolved asset IDs/hashes) and `OutputProfile`
- status (`queued`, `running`, `interrupted`, `completed`, `failed`, `cancelled`, plus `paused` if job-level pause is implemented rather than queue-level pause)
- progress
- error details
- destination `output_path` and temporary staging path
- start/end UTC timestamps

Support:
- queue multiple compositions
- pause (at queue or safe job-boundary level) and cancel where safe
- retry failed or interrupted jobs
- avoid overwriting existing files
- recover queue state after app restart (restarting interrupted jobs safely when no verified checkpoint exists)
- limit concurrent renders based on available resources

## Export naming

Provide a configurable naming template, for example:
`{project}_{sport}_{style}_{sequence}_{date}.mp4`

Sanitize filenames and prevent path traversal. Show the resolved final output path before rendering. Output naming and collision policy belong to render-job destination configuration, separate from `OutputProfile` (`CORE_CONTRACTS.md` §6, §10).

## V1.1 clarifications and required contracts

### Immutable render-job snapshot
At queue time, create an immutable job manifest (`CORE_CONTRACTS.md` §10) containing at least:
- `job_id`, `attempt_id`, and `schema_version`
- `project_id`, `composition_id`, and `revision_id`
- EDL/composition snapshot
- source media identities/fingerprints and resolved paths
- resolved `StyleProfile` ID/version and resolved asset identities/hashes
- immutable `OutputProfile` snapshot
- operation/effect settings and source-to-composition/output piecewise timing map
- application and render-engine versions
- UTC creation timestamp and output destination

Later edits to a project, timeline, style profile, asset, or `OutputProfile` must never mutate an already-queued job. Queue a new job from the newer revision when updated edits should be rendered.

### Crash recovery and retry semantics
- Persist job state transitions atomically and retain enough manifest data to identify what was running at shutdown.
- On restart, transition any job left in `running` state to `interrupted`. Resume mid-render from a checkpoint **only** if a verified, tested checkpoint format is implemented (`Decision required` before Phase 7 exit); otherwise restart the job cleanly from the beginning as a new attempt.
- Each retry receives a distinct `attempt_id` and writes to a unique temporary staging path.
- Validate the completed temporary output against the job's `OutputProfile` snapshot before atomically finalizing it at the destination path.
- Never treat a partial temporary MP4 as completed output, and never silently overwrite an existing final output file.
- Cancellation leaves final job state and temporary-file cleanup outcome explicit.

### Revision identity
Use immutable `revision_id` values or equivalent snapshots for saved composition revisions. Undo/redo and saved revisions must never mutate the inputs of queued jobs. Record parent revision links where needed for history navigation.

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
- [ ] Editing a project, style, or asset after queueing does not mutate the queued job manifest.
- [ ] Restart tests cover `queued`, `running`-at-shutdown (transitioning to `interrupted`), `completed`, `failed`, and `cancelled` jobs.
- [ ] Interrupted jobs resume only from a verified checkpoint; otherwise a new attempt restarts safely from the beginning.
- [ ] Temporary outputs are validated against the job's `OutputProfile` snapshot before atomic finalization.
- [ ] Retries and output naming are collision-safe and do not silently overwrite existing files.

## Deliverables

- Timeline editor.
- Preview pipeline.
- Revision/undo-redo model.
- Batch render queue with immutable job manifests.
- Export naming and job persistence.
- Automated and manual QA checklist.

## Claude Code execution instruction

Reuse the existing EDL, edit-operation, composition, and render models and follow `CORE_CONTRACTS.md` (§4–§10, §14). Display highlight mode and subject alongside style, duration, and output settings in batch production, binding immutable `HighlightRequest` snapshots into queued manifests. Do not build a separate rendering path for the timeline. Prioritize correctness and predictable recovery over adding many UI controls at once.
