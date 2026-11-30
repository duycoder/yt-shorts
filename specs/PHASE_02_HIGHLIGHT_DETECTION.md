# Phase 2 — AI Sports Highlight Detection

## Objective

Analyze an imported source video and produce ranked **candidate highlight segments** with timestamps, evidence, confidence, and editable boundaries. The system must support a pluggable sport-specific strategy rather than assuming every sport has the same definition of an exciting moment.

## User stories

- I can analyze an imported video.
- I can select a sport profile or choose `Unknown / General Sports`.
- I receive a ranked list of candidate moments.
- Each candidate shows start/end time, duration, score, and a short explanation.
- I can preview candidates and adjust boundaries.
- I can reject false positives and mark missed highlights.

## Detection pipeline

Use a staged, explainable pipeline:

1. **Sampling and indexing**
   - Generate low-resolution analysis frames at configurable intervals.
   - Preserve timestamps exactly.
   - Detect scene boundaries where useful.
2. **Visual signals**
   - Motion intensity and motion change.
   - Scene/camera changes.
   - Person/player presence and movement where a suitable model exists.
   - Ball/shuttle/goal/net/court cues only when supported by a sport-specific detector.
   - Scoreboard or on-screen text regions as optional signals.
3. **Audio signals**
   - Loudness and sudden audio peaks.
   - Crowd/reaction cues where distinguishable.
   - Commentary transcription as an optional feature.
   - Speech excitement is a weak signal, not proof of a highlight.
4. **Temporal grouping**
   - Merge nearby signals into candidate windows.
   - Add configurable pre-roll and post-roll.
   - Avoid cutting off the setup or reaction.
5. **Scoring and ranking**
   - Combine normalized signals using configurable weights.
   - Return per-signal evidence and overall confidence.
   - Avoid false precision: label the score as a ranking aid, not probability unless calibrated.
6. **Human review**
   - Show candidates on a timeline.
   - Let the user accept, reject, merge, split, or edit timestamps.

## Sport profiles

Initial profile definitions:
- Badminton: rally duration, shuttle movement when detectable, player movement, smash/defensive sequences, point-ending reaction, commentary/audio peaks.
- Football/soccer: attacks, shots, saves, goals, celebrations, crowd/commentary peaks.
- Basketball: fast breaks, shots, blocks, dunks, turnovers, celebrations.
- Tennis: rally intensity, serve/return, winners, long rallies, point-ending reaction.
- General sports: motion, scene, audio, and user-reviewed candidate ranking.

Do not claim a model can detect a specific action until it is implemented and evaluated. Each sport profile must declare which detectors are actually available and which signals are heuristic.

## Data model

`HighlightCandidate`:
- `candidate_id`
- `source_id`
- `start_ms`
- `end_ms`
- `sport`
- `overall_score`
- `confidence_label`
- `evidence[]` (signal name, value, explanation)
- `detector_versions`
- `status` (`proposed`, `accepted`, `rejected`, `edited`)
- `user_notes`

Validate `start_ms < end_ms`, non-negative values, and `end_ms <= source_duration`.

## UI requirements

- Analyze button with progress stages.
- Sport selector.
- Candidate list sorted by score or timeline.
- Timeline markers.
- Preview player with candidate loop.
- Start/end timestamp editing.
- Accept/reject controls.
- Show why a candidate was selected.
- Allow user to run analysis again with different sensitivity.

## Configuration

Provide three sensitivity settings:
- Conservative: fewer, higher-confidence candidates.
- Balanced: default.
- Exploratory: more candidates, more false positives expected.

Expose weights only in an advanced settings view. Store analysis configuration with each result.

## Acceptance criteria

- [x] Analysis runs on imported local media without modifying the source.
- [x] Candidate timestamps map correctly to source playback.
- [x] Candidate segments are ranked and have evidence fields.
- [x] Sport selection changes the enabled strategy/configuration.
- [x] Unsupported detectors are clearly identified rather than simulated.
- [x] User can preview, accept, reject, and edit candidates.
- [x] Analysis can be cancelled safely.
- [x] Re-running analysis does not overwrite prior accepted edits without confirmation.
- [x] Tests cover timestamp bounds, empty audio, video-only input, short clips, and no-candidate results.
- [x] Evaluation fixtures document expected candidate ranges for representative sample videos.

## Acceptance evidence — 2026-11-28

- The user-provided badminton clip produced four candidates with the Badminton profile, Exploratory sensitivity, and 0.5 s sampling. Preview playback, candidate seeking, boundary editing, looping, accept/reject, and project-reopen persistence were verified in the desktop UI.
- A live analysis was cancelled from the UI; the app reported no partial run or candidate saved. The source SHA-256 was unchanged.
- The automated suite passed with 38 tests, including synthetic evaluation ranges and cancellation persistence checks. This single sports clip verifies workflow behavior, not real-world detection accuracy.

## Evaluation approach

Create a small, legally usable test set with manually annotated highlight ranges. Measure:
- Candidate recall at a chosen tolerance window.
- Precision of top-ranked candidates.
- Timestamp boundary error.
- Duplicate/overlapping candidate rate.

Record limitations per sport. Do not optimize only for one badminton reference clip.

## Deliverables

- Highlight analysis service and pluggable detector interfaces.
- Initial sport profiles with honest capability reporting.
- Candidate timeline/list UI.
- Persisted analysis results.
- Evaluation fixtures and tests.

## Claude Code execution instruction

Inspect Phase 1 implementation and its tests. Reuse the existing media abstractions. Implement Phase 2 only. Do not add unsupported AI model claims or silently call paid cloud APIs. Run unit tests and evaluate against the documented fixtures.
