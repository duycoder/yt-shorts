# Core Contracts — Shared Specification

> Version: 1.1  
> Status: Normative shared contract for Phases 1–8.

## 1. Precedence and change control

1. This document governs concepts shared across phases: stable IDs, schema versions, canonical media time (`MediaTime`), frame rates, timeline domains and piecewise mapping, EDL entities, `OutputProfile`, coordinate spaces, tracker observations vs. composition transforms, typed edit-operation envelopes, render-job snapshots, and detector evidence semantics.
2. A phase may add domain-specific fields but must not silently redefine a shared field, coordinate space, or timeline domain.
3. Record and resolve architectural conflicts or pending owner decisions in `DECISIONS.md` before making architecture-changing assumptions.
4. Version persisted schemas. Changes that cannot be read by the prior schema require an explicit migration and automated test.
5. Keep contracts scoped to this desktop application. Do not introduce abstractions, workflow engines, or distributed infrastructure not required by an implemented or near-term phase.

## 2. Identifiers and persisted records

- Persisted entities use stable IDs, not list positions or display names.
- IDs remain stable across application restarts.
- Display names are human-readable labels, not primary keys.
- Persisted records include an explicit `schema_version` integer where future evolution is expected.
- Store machine-readable wall-clock timestamps in UTC (ISO 8601); format local time only in the UI.
- Never store secrets or API keys in project files.

## 3. Time and frame-rate contract

### 3.1 Canonical media time (`MediaTime`)

The canonical media timestamp type is `MediaTime`, represented as a rational value:

```json
{
  "value": 90000,
  "time_base_num": 1,
  "time_base_den": 90000,
  "clock": "source_video",
  "stream_id": "video_stream_0"
}
```

Represented seconds = `value * time_base_num / time_base_den`.

Rules:
- `value` is an integer.
- `time_base_num` and `time_base_den` are positive integers.
- `clock` identifies the timeline domain (`source_video`, `source_audio`, `composition`, or `output`). Include a stable `stream_id` whenever a source has multiple relevant audio/video streams or when stream identity would otherwise be ambiguous.
- Do not use floating-point seconds as the persisted source of truth.
- Integer milliseconds (such as `start_ms` / `end_ms`) may be stored or derived for UI display and backward compatibility, but `MediaTime` governs frame-accurate cutting, tracking, effects, and rendering.

### 3.2 Frame rates and VFR

- Represent frame rates as rational numerator/denominator pairs (`frame_rate_num`, `frame_rate_den`; for example, `30000/1001`).
- Record whether a probed video stream is constant frame rate (`cfr`), variable frame rate (`vfr`), or `unknown`, along with stream time base and start-time/offset metadata.
- For CFR media, frame indices may be mapped using the declared rational rate and stream start/time base.
- For VFR media, use decoded presentation timestamps (PTS). Never derive authoritative timestamps solely from `frame_index / nominal_fps`.
- Audio timing uses the audio stream's sample rate/time base and remains synchronized with video across cuts, speed changes, and transitions.

### 3.3 Display and rounding

- UI timecodes may display milliseconds or frame numbers.
- Display rounding must not mutate persisted canonical `MediaTime` values.
- Any conversion that can shift a cut boundary must declare its rounding policy and maximum allowed boundary deviation.
- Do not invent a universal boundary tolerance; define, document, and test it as an explicit render/configuration decision (`Target pending` until approved at Phase 3).

## 4. Timeline domains and piecewise mapping

Distinguish three timeline domains:
1. **Source timeline (`source`)** — presentation timestamps in the imported source stream.
2. **Composition timeline (`composition`)** — ordered segments after selection and assembly, before duration-changing effects or final encoding.
3. **Output timeline (`output`)** — timestamps in the rendered file after speed changes, speed ramps, freeze frames, and overlapping transitions.

Rules:
- Every edit-operation time range explicitly declares its `timeline_domain` (`source`, `composition`, or `output`).
- Every composition segment retains its source in/out `MediaTime` bounds and composition/output placement.
- Speed changes, speed ramps, freeze frames (zero source advance over a non-zero output hold), and overlapping transitions (such as crossfades that shorten total output duration) create or modify piecewise mappings between domains.
- Represent mappings as explicit ordered piecewise records; never assume a single constant offset once speed changes, freeze holds, or transitions are present.
- Captions, overlays, audio tracks, and crop keyframes must declare which timeline domain they follow.
- Preview and final render consume the same mapping model.

A minimal piecewise mapping record identifies:
- `segment_id` and `source_id`
- `source_in` and `source_out` (`MediaTime`)
- `composition_in` and `composition_out` (`MediaTime`)
- `output_in` and `output_out` (`MediaTime`, populated once output timing is resolved)
- `mapping_kind` (`linear`, `speed_ramp`, `freeze_hold`, or `transition_overlap`) and parameter reference where applicable
- optional `linked_candidate_id`

## 5. EDL and composition entities

### 5.1 `ClipSegment`

A `ClipSegment` includes:
- `segment_id` (stable ID)
- `source_id`
- canonical `source_start` and `source_end` (`MediaTime`)
- `output_order`
- optional `linked_candidate_id`
- optional `trim_reason`
- `schema_version`

Derived `source_start_ms` and `source_end_ms` may remain for display and compatibility, but canonical `MediaTime` bounds govern rendering.

### 5.2 `ShortComposition`

A `ShortComposition` includes:
- `composition_id` (stable ID)
- `revision_id` (immutable revision identity when edited/saved)
- `title`
- ordered `segments[]` (segment references or embedded segment snapshots)
- optional `target_duration` (`MediaTime` or derived `target_duration_ms`)
- `output_profile_id` and/or immutable `OutputProfile` snapshot
- `render_status`
- `schema_version`

Validate segment bounds against source duration (`0 <= source_start < source_end <= source_duration`) and output placements against the composition/output timeline.

## 6. `OutputProfile` contract

`OutputProfile` is a versioned, validated media-encoding configuration with at least:

| Field | Meaning |
|---|---|
| `profile_id`, `version`, `schema_version` | Stable profile identity, profile version, and schema version |
| `container` | Output container format (for example, `mp4`) |
| `video_codec` | Requested video codec |
| `width`, `height` | Explicit output dimensions, or explicit preserve-source mode |
| `aspect_policy` | `preserve_source`, `crop`, or `fit_background` |
| `frame_rate_mode` | `preserve_source` or `constant` |
| `frame_rate_num`, `frame_rate_den` | Rational rate required when `frame_rate_mode` is `constant` |
| `pixel_format` | Selected pixel format where relevant |
| `video_quality_mode` | Quality-based or bitrate-based encoding mode |
| `video_quality_value` | Validated value for the chosen mode (`Decision required` before finalizing preset defaults) |
| `audio_mode` | `preserve`, `encode`, or `none` |
| `audio_codec` | Required when `audio_mode` is `encode` |
| `audio_sample_rate` | Required when resampling/encoding to a configured rate |
| `audio_channel_policy` | Preserve channels or explicitly map channel layout |
| `rotation_policy` | How source rotation metadata is normalized/applied |
| `metadata_policy` | Which safe metadata fields are retained or stripped |

Rules:
- Phase 3 default is MP4 with H.264 video and AAC audio where supported, preserving source aspect ratio and frame-rate behavior by default.
- Phase 4 introduces the 9:16 vertical composition profile; its existing `1080×1920` acceptance target remains the default portrait target unless the user selects another supported profile.
- Do not force 60 FPS or invent universal bitrate or CRF settings.
- A source without audio may produce valid video-only output (`audio_mode` fallback reported); never fabricate audio.
- Report actual rendered output properties and any encoder/format fallback.
- Destination folder, filename template, and overwrite/collision policy belong to the render job/destination configuration (§10 and Phase 7), not `OutputProfile`.
- Every render job binds an immutable snapshot of the selected `OutputProfile`.

## 7. Coordinate spaces

Use explicit coordinate-space tags on all spatial fields:
- `source_normalized`: relative to the orientation-normalized decoded source frame.
- `output_normalized`: relative to the final composition/output frame.
- `pixel`: relative to an explicitly named frame size (`width`, `height`) and orientation.

For normalized spaces: origin `(0, 0)` is top-left; `x` increases right; `y` increases down; `x`, `y`, `width`, and `height` are in `0..1`. Rectangles must remain within frame bounds unless an operation explicitly declares off-canvas support.

Never combine coordinates from different spaces without an explicit transform. Apply source rotation/orientation normalization consistently before detection, tracking, crop calculation, preview, and final render.

## 8. Tracking observations vs. composition transforms

Keep raw detector/tracker observations separate from composition crop decisions.

- **Tracker observation**: includes source `MediaTime`, `coordinate_space` (`source_normalized`), target class/type, stable `track_id` when available, bounding box (`x`, `y`, `width`, `height`), detector/tracker confidence, and `detector_id`/`version`.
- **Composition transform**: includes timestamp/keyframe `MediaTime`, `coordinate_space`, source crop rectangle or transform parameters, output dimensions and `aspect_policy`, selected target/strategy, and confidence/fallback reason where applicable.

A sport framing policy defines target priorities and low-confidence fallback behavior. Unsupported detectors are marked `unavailable`, never simulated. Preview and final render consume the same composition transform track.

## 9. Edit-operation envelope

Every edit operation uses a typed, versioned envelope:

```json
{
  "operation_id": "op_example",
  "operation_type": "Zoom",
  "schema_version": 1,
  "enabled": true,
  "time_range": {
    "timeline_domain": "output",
    "start": {"value": 0, "time_base_num": 1, "time_base_den": 30, "clock": "output"},
    "end": {"value": 90, "time_base_num": 1, "time_base_den": 30, "clock": "output"}
  },
  "parameters": {},
  "order": 10
}
```

Rules:
- `operation_type` must be registered and validated against an operation-specific schema and parameter bounds.
- No raw or arbitrary FFmpeg command strings are accepted as edit operations.
- Every `time_range` declares its `timeline_domain` (`source`, `composition`, or `output`) and uses `MediaTime`.
- Spatial parameters explicitly declare their `coordinate_space` (§7).
- Overlap and conflict behavior are defined per operation type; unresolved conflicts fail validation with an actionable error instead of silently choosing an order.
- Unknown or unsupported operations fail clearly and are never silently ignored.
- Render-stage ordering is deterministic and shared by preview and final render.

## 10. Render-job snapshot and recovery

At queue time, persist an immutable render-job manifest containing:
- `job_id`, `attempt_id`, and `schema_version`
- `project_id`, `composition_id`, and immutable `revision_id`
- EDL/composition snapshot
- source media identities/fingerprints and resolved paths
- resolved `StyleProfile` ID/version and resolved asset identities/hashes
- immutable `OutputProfile` snapshot
- operation/effect settings and source-to-output piecewise timing map
- application and render-engine versions
- destination path/naming policy and UTC creation timestamp

Recovery and finalization rules:
- A valid `queued` job may remain `queued` after restart.
- A job in `running` state at crash/abrupt shutdown transitions to `interrupted` on restart unless a verified, tested checkpoint format exists.
- Without a verified checkpoint mechanism, interrupted jobs restart safely from the beginning as a new attempt; do not claim arbitrary mid-render resume.
- Each retry gets a distinct `attempt_id` and a unique temporary staging output path.
- Validate temporary output against the job's `OutputProfile` snapshot before atomic finalization to the destination path.
- Never treat an unfinalized temporary file as completed output, and never silently overwrite an existing final output file.
- Project, timeline, or style edits made after queueing must never mutate an already-queued job snapshot.

## 11. Detector evidence and score semantics

- `overall_score` is a ranking aid used to order candidates, not a probability unless empirically calibrated and documented.
- `confidence_label` describes confidence in the underlying detection/evidence, not how exciting or valuable the highlight is.
- Evidence entries identify `signal`, `value`, `explanation`, `detector_version`, and availability/status (`implemented_evaluated`, `implemented_not_yet_evaluated`, `heuristic`, or `unavailable`) where applicable.
- Heuristic signals and unavailable detectors are disclosed honestly in persisted data and UI.

## 12. Error and fallback behavior

- User-facing errors identify the failed stage, affected source or job, and an actionable next step where possible.
- Fallbacks are explicit, deterministic, and surfaced when they materially affect output.
- Never silently downgrade a requested capability while reporting unqualified success.
- Diagnostic logs must never store private source video content or secrets.

## 13. Phase integration gates

| Phase | Must consume | Must produce / verify |
|---|---|---|
| 1 — Foundation | Project & media contracts (§2, §3) | Source identity/fingerprint, metadata, tested media capability state (`probeable`/`previewable`/`renderable`) |
| 2 — Detection | Phase 1 media & `MediaTime` contracts (§3, §11) | Evidence-backed candidates with canonical source timestamps and honest capability states |
| 3 — Clip generation | Accepted candidates, `MediaTime`, EDL, `OutputProfile` (§3–§6) | Validated EDL, composition, `OutputProfile`, and source-to-output mapping |
| 4 — Composition | Phase 3 EDL, time mapping, coordinate & transform contracts (§4, §7–§8) | Separate tracker observations and timestamped crop transforms; verified portrait output |
| 5 — Editing | Phase 3/4 composition, timelines, coordinates, operation envelope (§4, §7, §9) | Typed edit operations, conflict validation, and deterministic render stages |
| 6 — Style | Phase 4/5 capability & operation contracts (§8–§9) | Versioned `StyleProfile`, managed asset references, and measured-vs-inferred reference provenance |
| 7 — Preview/batch | Immutable revision, style, output, and manifest contracts (§5, §10) | Reproducible preview and recoverable batch render jobs |
| 8 — QA/release | All prior contracts (§1–§12) | Evidence-based quality, performance, security, and release report |

## 14. Multi-sport semantic highlights extension (V1.2 reconciliation)

Per `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` (**Badminton-first, Multi-sport by design**), semantic event selection extends—rather than replaces—the contracts above:
- **Registry & modes:** `SportRegistry`, `SportProfile`, `HighlightMode`, `DetectorCapability`, and data-only UI `OptionDescriptor` records govern sport/mode discovery and truthful capability gating (`ready`/`not_installed`/`unavailable` separate from `implemented_evaluated`/`heuristic`/`manual_only`/`unavailable`).
- **Logical semantic records:** `Participant`, `ParticipantAssociation`, `TemporalEventSegment`, `SemanticEvent`, `EventEvidence`, and `HighlightRequest` use stable IDs, `schema_version`, and canonical `MediaTime` (§2–§3) and link into existing `HighlightCandidate`, `ClipSegment`, `ShortComposition`, `StyleProfile`, `OutputProfile`, and `RenderJobManifest` without duplicating editing/output models.
- **Strict attribution & provenance:** Participant selection keys on stable `participant_id` (never names, screen sides, or track IDs), preserves `unknown` identity, separates detector confidence / participant-association confidence / editorial ranking score, deduplicates broadcast replays via `duplicate_group_id`, and never silently substitutes generic motion scoring for unavailable semantic detection.
