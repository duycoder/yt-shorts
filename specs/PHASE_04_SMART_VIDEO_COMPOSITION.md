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
5. **Broadcast-aware crop** — avoid cutting off important scoreboards, captions, or match context when detected.

## Technical requirements

- Define a normalized crop coordinate system independent of source resolution.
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

## Acceptance criteria

- [ ] Landscape video can be rendered to 1080×1920.
- [ ] Smart crop follows supported tracked subjects.
- [ ] Tracking motion is smoothed and does not visibly jitter beyond configured limits.
- [ ] Fallback behavior works when tracking confidence is low.
- [ ] User can choose center crop, fit, smart crop, or manual crop.
- [ ] Important scoreboard regions can be protected when manually or automatically identified.
- [ ] Preview crop matches rendered crop.
- [ ] No crop coordinates exceed source bounds.
- [ ] Tests cover portrait, landscape, square, multiple subjects, missing detections, and frame-edge subjects.

## Deliverables

- Composition/cropping service.
- Tracking interface and at least one evaluated implementation.
- Framing preview UI.
- Sport-aware framing configuration.
- Unit and visual regression tests.

## Claude Code execution instruction

Reuse Phase 3's EDL and renderer. Add composition as a separate transform stage. Do not change highlight scoring in this phase. Verify both preview and rendered output against test fixtures.
