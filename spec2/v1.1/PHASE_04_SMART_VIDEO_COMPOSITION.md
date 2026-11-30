# Phase 4 — Smart Video Composition & Vertical Reframing

## Objective

Convert landscape or mixed-aspect footage into a portrait 9:16 composition while keeping the important action visible. Preserve meaningful broadcast information where possible.

## User stories

- I can export a vertical Short from landscape footage.
- The crop follows the active player/action instead of remaining fixed at the center.
- I can choose between smart crop, center crop, fit-with-background, or manual framing.
- I can preview and correct tracking before rendering.

## Composition modes

1. **Smart tracking crop** — track the primary subject/action and move the crop smoothly.
2. **Center crop** — deterministic fallback.
3. **Fit with background** — show the full landscape frame with blurred or solid side/top background.
4. **Manual keyframed crop** — user sets crop position at selected timestamps.
5. **Broadcast-aware crop** — avoid cutting off important scoreboards, captions, or match context when detected or manually marked.

## Technical requirements

- Define a normalized crop coordinate system independent of source resolution (`CORE_CONTRACTS.md` §7).
- Track subject positions over time using a pluggable tracker.
- Smooth camera movement to avoid jitter.
- Add configurable look-ahead and movement limits.
- Handle multiple players and fast movement.
- Detect low-confidence tracking and fall back safely.
- Keep crop within source frame bounds.
- Maintain a configurable safe area for titles and captions.
- Do not assume the center of the frame always contains the action.

## Sports considerations

- Badminton/tennis: keep both sides of the court and shuttle/ball action visible; an overly tight crop can destroy context.
- Football: follow play but avoid excessive camera movement; sometimes the full pitch is more informative.
- Basketball: balance ball-handler focus with nearby players and basket context.

The composition engine should support sport-specific framing policies, not hardcode a single crop behavior.

## UI requirements

- Aspect ratio selector with 9:16 default for Shorts.
- Framing mode selector.
- Preview with crop boundary overlay.
- Tracking confidence indicator.
- Manual crop adjustment and keyframes.
- Safe-area overlay.
- Option to preserve full source frame using background fill.

## V1.1 clarifications and required contracts

### Tracker observation contract
Follow `CORE_CONTRACTS.md` §8: a tracker returns timestamped observations, not only a smoothed crop. Each observation includes:
- source timestamp using the canonical `MediaTime` contract (`CORE_CONTRACTS.md` §3.1)
- explicit `coordinate_space` (`source_normalized`)
- target class/type (for example, player, ball/shuttle, court/scene region)
- stable `track_id` when available
- normalized bounding box in source-frame coordinates (`x`, `y`, `width`, `height`, each within `0..1`)
- detector/tracker confidence
- detector/tracker ID and version

The composition engine consumes these observations and produces a separate, timestamped composition crop-transform track. Never conflate a raw detection box with the final crop rectangle.

### Target selection and fallback policy
- A sport framing policy states which target classes are relevant and how multiple targets are combined.
- Do not require shuttle/ball tracking unless a detector is implemented and evaluated.
- When tracking is missing, low-confidence, or contradictory, use a configured safe fallback (for example, full-frame fit/background or a user-approved deterministic crop); never silently follow a low-confidence target.
- For court sports, preserving both sides and sufficient play context may be more important than tightly following one player.
- Broadcast-aware automatic protection is optional unless a scoreboard/graphic detector is implemented. Manual protected regions remain available where automatic detection is unsupported.

### Coordinate and preview rules
Use distinct, explicitly tagged coordinate spaces (`CORE_CONTRACTS.md` §7) for source-frame detections (`source_normalized`), source crop rectangles (`source_normalized`), and output-frame safe areas (`output_normalized`). Use normalized coordinates with top-left origin, `x` increasing rightward and `y` increasing downward. Apply source rotation normalization consistently, clamp transforms to valid source bounds, and validate aspect-ratio constraints.

Preview and final render must consume the same timestamped composition transform track. Reduced-resolution preview may lower image quality for responsiveness, but must preserve crop geometry and timing within documented parity limits (or clearly disclose any approximation).

## Acceptance criteria

- [ ] Landscape video can be rendered to `1080×1920` (default portrait 9:16 profile unless another supported profile is selected).
- [ ] Smart crop follows supported tracked subjects.
- [ ] Tracking motion is smoothed and does not visibly jitter beyond configured limits.
- [ ] Fallback behavior works when tracking confidence is low.
- [ ] User can choose center crop, fit, smart crop, or manual crop.
- [ ] Important scoreboard regions can be protected when manually or automatically identified.
- [ ] Preview crop matches rendered crop geometry and timing within documented parity rules.
- [ ] No crop coordinates exceed source bounds.
- [ ] Tests cover portrait, landscape, square, multiple subjects, missing detections, and frame-edge subjects.
- [ ] Tracker observations and crop transforms are separate serializable models.
- [ ] Every observation identifies `coordinate_space` and canonical source `MediaTime`.
- [ ] Sport policy declares target priorities and fallback behavior.
- [ ] Unsupported object tracking is reported as `unavailable`, not simulated.
- [ ] Visual regression fixtures cover multi-player context, court edges, low-confidence gaps, and protected broadcast regions.

## Deliverables

- Composition/cropping service.
- Tracking interface and at least one evaluated implementation.
- Framing preview UI.
- Sport-aware framing configuration.
- Unit and visual regression tests.

## Claude Code execution instruction

Reuse Phase 3's EDL and renderer and follow `CORE_CONTRACTS.md` (§3, §4, §6–§8, §14). Add composition as a separate transform stage. Do not change highlight scoring in this phase. Verify both preview and rendered output against test fixtures. Mode-aware framing recommendations (e.g., preserving court context for rallies/defense vs. actor/trajectory for smashes) operate within existing sport framing policies without creating a parallel crop engine.
