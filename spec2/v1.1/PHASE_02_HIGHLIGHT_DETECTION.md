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
   - Preserve source presentation timestamps and timebase per `CORE_CONTRACTS.md` §3 (including VFR PTS rules).
   - Detect scene boundaries where useful.
2. **Visual signals**
   - Motion intensity and motion change.
   - Scene/camera changes.
   - Person/player presence and movement where a suitable model exists.
   - Ball/shuttle/goal/net/court cues only when supported by an implemented sport-specific detector.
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
   - Return per-signal evidence, ranking score, and separate detection/evidence confidence.
   - Avoid false precision: label `overall_score` as a ranking aid, not a probability unless calibrated.
6. **Human review**
   - Show candidates on a timeline.
   - Let the user accept, reject, merge, split, or edit timestamps.

## Sport profiles

Initial profile definitions (target domains; actual active capabilities depend on implemented detectors):
- Badminton: rally duration, shuttle movement when detectable, player movement, smash/defensive sequences, point-ending reaction, commentary/audio peaks.
- Football/soccer: attacks, shots, saves, goals, celebrations, crowd/commentary peaks.
- Basketball: fast breaks, shots, blocks, dunks, turnovers, celebrations.
- Tennis: rally intensity, serve/return, winners, long rallies, point-ending reaction.
- General sports: motion, scene, audio, and user-reviewed candidate ranking.

Do not claim a model can detect a specific action until it is implemented and evaluated. Each sport profile must declare which detectors are actually available and which signals are heuristic. Which sports and events are in scope for the first MVP is `Decision required` before Phase 2 exit.

## Data model

`HighlightCandidate` (aligned with `CORE_CONTRACTS.md` §2, §3, and §11):
- `candidate_id` (stable ID)
- `source_id`
- canonical `start` and `end` (`MediaTime` on the `source` timeline; derived `start_ms` and `end_ms` may remain for display/compatibility)
- `sport`
- `overall_score` (ranking aid)
- `confidence_label` (detection/evidence confidence)
- `evidence[]` (`signal`, `value`, `explanation`, `detector_version`, and availability/status where applicable)
- `detector_versions`
- `status` (`proposed`, `accepted`, `rejected`, `edited`)
- `user_notes`
- `schema_version`

Validate `0 <= start < end <= source_duration` in canonical time (and consistent derived `start_ms < end_ms`).

## UI requirements

- Analyze button with progress stages.
- Sport selector.
- Candidate list sorted by score or timeline.
- Timeline markers.
- Preview player with candidate loop.
- Start/end timestamp editing.
- Accept/reject controls.
- Show why a candidate was selected (including heuristic vs. detector provenance).
- Allow user to run analysis again with different sensitivity.

## Configuration

Provide three sensitivity settings:
- Conservative: fewer, higher-confidence candidates.
- Balanced: default.
- Exploratory: more candidates, more false positives expected.

Expose weights only in an advanced settings view. Store analysis configuration with each result.

## V1.1 clarifications and required contracts

### Detector capability declaration
Every sport profile must declare actual detector capabilities in the current build using explicit states: `implemented_evaluated`, `implemented_not_yet_evaluated`, `heuristic`, and `unavailable`. A planned detector must not appear as active. For each detector, record ID/version, supported sports/events, required inputs, runtime/dependencies (`Decision required` before adopting specific CV/ML runtimes), local versus external processing, known failure modes, and evaluation status. External processing follows the opt-in/privacy rules in `README.md`.

### Sport event taxonomy
Use stable event identifiers for supported event categories. A profile may define sport-specific events (for example, rally, shot, save, goal, smash, or point-ending reaction), but an event must not be claimed as detected unless an implemented detector or explicitly labelled heuristic provides evidence. Keep the MVP taxonomy small and evidence-based.

### Score and confidence semantics
- `overall_score` is a ranking score used to order candidates. It is not a probability unless a calibration study demonstrates that interpretation.
- `confidence_label` describes confidence in the underlying evidence/detection, not how exciting or valuable the highlight is.
- Keep ranking quality and detection confidence separate. Store per-signal evidence and detector versions.
- If a confidence label is threshold-derived, document the thresholds and whether they are empirically calibrated.

### Evaluation and acceptance
Maintain a legally usable, versioned evaluation set with manually annotated intervals and documented sport/source coverage. Report candidate recall at a documented temporal tolerance, precision among top-ranked candidates, boundary error, and duplicate/overlap rate.

Do not invent numeric accuracy targets. Obtain product-owner-approved thresholds before claiming an MVP quality target (`Target pending` — decide before Phase 2 exit / Phase 8 release gate). Until then, report measured baselines and mark targets `Target pending`. Smoke fixtures are not proof of general sports performance.

## Acceptance criteria

- [ ] Analysis runs on imported local media without modifying the source.
- [ ] Candidate timestamps map correctly to source playback using `CORE_CONTRACTS.md` §3.
- [ ] Candidate segments are ranked and have evidence fields.
- [ ] Sport selection changes the enabled strategy/configuration.
- [ ] Unsupported detectors are clearly identified as `unavailable` rather than simulated.
- [ ] User can preview, accept, reject, and edit candidates.
- [ ] Analysis can be cancelled safely.
- [ ] Re-running analysis does not overwrite prior accepted edits without confirmation.
- [ ] Tests cover timestamp bounds, empty audio, video-only input, short clips, and no-candidate results.
- [ ] Evaluation fixtures document expected candidate ranges for representative sample videos.
- [ ] Each enabled detector has a capability declaration and version.
- [ ] Each sport profile lists supported event categories and known unsupported events.
- [ ] UI labels heuristic or unavailable capabilities honestly.
- [ ] Ranking score and detection confidence have separate definitions and tests.
- [ ] Evaluation reports include dataset coverage, metrics, temporal tolerance, and limitations.
- [ ] No paid/cloud detector is invoked without explicit user opt-in and disclosure.

## Evaluation approach

Create a small, legally usable test set with manually annotated highlight ranges. Measure:
- Candidate recall at a chosen temporal tolerance window (`Target pending`).
- Precision of top-ranked candidates (`Target pending`).
- Timestamp boundary error (`Target pending`).
- Duplicate/overlapping candidate rate (`Target pending`).

Record limitations per sport. Do not optimize only for one badminton reference clip.

## Deliverables

- Highlight analysis service and pluggable detector interfaces.
- Initial sport profiles with honest capability reporting.
- Candidate timeline/list UI.
- Persisted analysis results.
- Evaluation fixtures, measured baseline report, and tests.

## Claude Code execution instruction

Inspect Phase 1 implementation, its tests, and `CORE_CONTRACTS.md` (§2, §3, §11, §14). Reuse the existing media abstractions. Implement Phase 2 only. Do not add unsupported AI model claims or silently call paid cloud APIs. Run unit tests and evaluate against the documented fixtures.

## V1.2 semantic highlights extension (Badminton-first, Multi-sport by design)

Per `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md`, Phase 2 hosts the `SportRegistry`, namespaced `HighlightMode` descriptors (starting with `badminton.smash`, `badminton.rally`, and `badminton.defense` alongside existing heuristic/manual modes), `Participant`/`ParticipantAssociation`, `TemporalEventSegment`, `SemanticEvent`, `HighlightRequest`, truthful capability gating, cache reuse/invalidation, and the dynamic capability-driven analysis/review UI. Unsupported semantic detectors must remain truthfully labelled `unavailable` (with manual semantic tagging available) rather than silently falling back to generic motion peaks.
