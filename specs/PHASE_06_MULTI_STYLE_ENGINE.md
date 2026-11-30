# Phase 6 — Multi-Style Engine & Reference Analysis

## Objective

Support many distinct short-form editing styles without changing the Highlight Engine. A style is a reusable, validated configuration for the Editing Engine and Composition Engine.

## Core principle

Separate:
- **Highlight Engine:** what moments to select.
- **Editing Engine:** how to cut, compose, and render.
- **Style Engine:** which editing/composition parameters and assets to apply.

Adding a new style must not require rewriting highlight detection.

## Built-in style presets

Initial examples (all configurable):
1. Cinematic Sports — restrained dramatic grading, deliberate pacing, selective slow motion.
2. Viral Highlights — fast pacing, bold titles/captions, selective zoom and sound emphasis.
3. Sports Broadcast — preserve original broadcast context and scoreboard; clean cuts and limited overlays.
4. Storytelling — setup, context, climax, and payoff sequence.
5. Hyper Edit — fast cuts and selective speed ramps; never obscure the action.
6. Clean Professional — minimal graphics, clean typography, restrained transitions.
7. Sport-specific variants — badminton, football, basketball, tennis, and general sports.

These are starting presets, not claims about a universal trend or a guaranteed match to a reference clip.

## Style schema

A `StyleProfile` should include:
- style_id, name, description, version
- supported sports
- pacing configuration
- transition configuration
- zoom and motion configuration
- slow-motion and speed-ramp configuration
- title and caption theme
- typography and color tokens
- audio processing and optional licensed asset references
- composition/framing preferences
- intensity level
- prohibited/disabled effects
- required capabilities and fallback behavior

Validate all style parameters. Store style profiles as versioned JSON/YAML with schema migration support.

## Reference video style analysis

Allow the user to provide a reference video file they are authorized to analyze. Extract **descriptive editing characteristics**, not source footage for reuse:
- aspect ratio and resolution
- approximate shot/segment duration distribution
- cut frequency
- title/caption placement and visual hierarchy
- font-like visual properties (do not claim exact font identity without evidence)
- transition types where detectable
- zoom/motion patterns
- color/contrast characteristics
- audio loudness and music/commentary balance

Return a proposed style profile with confidence and editable values. Do not copy protected footage, logos, music, or unique artwork. Do not promise exact style cloning. Require user review before saving or applying the profile.

For the uploaded badminton Short, use it as a reference for a possible badminton highlight preset. Do not assume every sports clip should use this style.

## Auto Style mode

Auto mode may recommend a style based on:
- selected sport
- source aspect ratio and broadcast layout
- highlight type and pacing
- user-selected target platform/audience
- available effects and media capabilities

Explain why a style was selected and allow the user to override it. Auto mode must not silently apply expensive cloud processing.

## UI requirements

- Style gallery with preview thumbnails or sample renders.
- Filter by sport and style category.
- Style intensity control.
- Reference video import and analysis.
- Proposed style editor.
- Save, duplicate, rename, export, and import style profiles.
- Auto Style recommendation with explanation.
- Reset style to defaults.

## Acceptance criteria

- [ ] Built-in presets load from versioned profile files.
- [ ] Style settings are independent from highlight detection.
- [ ] A user can create, edit, duplicate, import, and export a style.
- [ ] Reference analysis produces descriptive editable parameters, not copied footage.
- [ ] Unsupported effects trigger clear fallbacks.
- [ ] Auto Style explains its recommendation and can be overridden.
- [ ] Applying a style does not modify accepted highlight timestamps.
- [ ] Style versions are stored with each render for reproducibility.
- [ ] Tests validate schema, migration, missing assets, unsupported features, and deterministic preset application.

## Deliverables

- Style profile schema and registry.
- Built-in style pack.
- Style gallery and editor.
- Reference analysis workflow.
- Auto Style recommendation logic and tests.

## Claude Code execution instruction

Build on Phase 4 and Phase 5. Do not merge style logic into highlight detection. Keep the style system data-driven and extensible. Use the uploaded badminton Short as one reference example only; do not hardcode it as the default for all sports.
