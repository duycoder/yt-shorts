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
- Animated captions from transcription.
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

Define typed operations such as:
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

Each operation must have:
- operation ID
- timeline start/end
- parameters with validation
- enabled flag
- source/evidence reference when relevant

The renderer translates these operations into a controlled FFmpeg filter graph or staged render steps.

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

## Acceptance criteria

- [ ] Each effect can be enabled/disabled and parameterized.
- [ ] Edit operations are stored in a serializable project format.
- [ ] Preview and render use the same operation parameters.
- [ ] Audio remains synchronized after speed changes and transitions.
- [ ] Slow motion handles unsupported frame rates with documented behavior.
- [ ] Captions can be edited and repositioned.
- [ ] Title overlays respect safe areas.
- [ ] Audio clipping and missing media assets are reported.
- [ ] Renderer rejects invalid or out-of-bounds operations.
- [ ] Tests cover each operation and representative combinations.

## Deliverables

- Typed editing operation schema.
- Effects panel and preview.
- FFmpeg rendering integration.
- Caption/title system.
- Audio processing and tests.

## Claude Code execution instruction

Implement the editing engine as a separate layer over Phase 3's composition model. Keep style presets out of this phase; Phase 6 will package effect settings into reusable styles. Do not add effects merely for visual novelty—provide sensible defaults and user control.
