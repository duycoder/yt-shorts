# Phase 8 — Quality, Performance, Security & Release

## Objective

Make the application reliable for regular Windows use: predictable rendering, clear diagnostics, resource management, safe packaging, and documented limitations.

## Quality validation

Validate every export against the queued job's immutable `OutputProfile` snapshot for:
- container and codec readability
- expected resolution and aspect ratio
- duration and frame rate
- audio presence and synchronization
- black/frozen frames where detectable
- clipped audio peaks
- missing media/assets
- subtitle/title safe areas
- unintended crop loss
- output file size and successful finalization

Quality checks should produce warnings and actionable explanations. Automated diagnostics do not guarantee editorial quality.

## Performance and resource management

- Profile analysis and rendering on explicitly described representative hardware (`Decision required` before finalizing minimum/recommended hardware specs).
- Use configurable proxy/preview resolution.
- Avoid loading full-resolution video frames into memory unnecessarily.
- Stream frames and use bounded queues.
- Limit concurrent renders.
- Provide progress updates and cancellation.
- Detect available hardware encoders and use them only when verified as supported.
- Keep a reliable CPU fallback.
- Record anonymized performance metrics without collecting private video content.
- Clean temporary files safely after successful completion or cancellation.

## Reliability

- Recover project state after normal application restart.
- Handle missing source files and moved folders.
- Validate project file versions and migrate safely.
- Provide actionable error logs.
- Avoid corrupting project databases on abrupt shutdown.
- Use atomic writes for critical project metadata.
- Make render jobs idempotent where practical.

## Security and privacy

- Treat media files, embedded metadata, subtitles, URLs, and downloaded artifacts as untrusted data; never execute scripts, macros, or commands embedded in them. Inspect third-party repository code before running it; run reviewed project code and tests only within the approved development workspace and normal security controls.
- Use safe subprocess argument arrays; do not invoke a shell with user-controlled command text.
- Validate paths and URL schemes.
- Do not bypass DRM, authentication, access controls, or platform restrictions.
- Do not send source videos, transcripts, or extracted frames to external AI services without explicit opt-in.
- Store API keys in an OS-appropriate secret store, not plaintext project files.
- Redact secrets from logs.
- Make external service usage visible to the user.
- Do not claim copyright clearance, platform-policy compliance, or monetization eligibility.

## Windows packaging

- Provide a reproducible build process.
- Package the Python application and required runtime components appropriately.
- Document FFmpeg licensing and distribution implications; do not bundle binaries without checking redistribution terms.
- Sign the application if a suitable code-signing certificate is available; otherwise clearly document unsigned-build warnings.
- Provide uninstall and update guidance.
- Test on a clean Windows environment.

## Release documentation

Include:
- installation guide
- supported Windows/Python versions
- FFmpeg setup and licensing notes
- supported input formats (backed by tested compatibility matrix)
- known limitations by sport and detector
- privacy and external AI processing explanation
- copyright/authorized-content reminder (noting that user rights confirmation is an attestation, not legal proof)
- troubleshooting guide
- changelog and version number

## V1.1 clarifications and required contracts

### QA matrix and measurable release evidence
Build a release QA matrix directly from the tested media compatibility matrix (Phase 1) and actual implemented detector/composition capabilities (Phases 2–6). Include representative combinations of containers/codecs claimed as supported, CFR/VFR, fractional frame rates, audio-present/video-only sources, portrait/landscape/square inputs, relevant rotation/color/HDR cases, missing/corrupt media, interrupted renders, and supported sports/events.

For each release candidate, record fixture IDs, expected behavior, actual results, and known gaps. A smoke test does not prove broad sport or codec coverage.

### Performance targets and measurement context
Measure import/probe, preview, analysis, memory usage, and rendering on explicitly described representative hardware and media. Record CPU/GPU, RAM/VRAM where applicable, storage type, source resolution/duration/frame rate, and model/runtime configuration.

Do not invent universal performance thresholds or hardware requirements. Establish measured baselines first; have the product owner approve target thresholds (`Target pending` — decide before Phase 8 release gate) and minimum/recommended hardware (`Decision required` — decide before Phase 8 release gate). If target hardware is unavailable, mark the benchmark explicitly as not measured.

### Output validation
Validate every exported file against the exact `OutputProfile` snapshot persisted on the render job (`CORE_CONTRACTS.md` §6, §10). Report actual codec, dimensions, frame rate, duration, audio streams, and any fallback applied. Automated checks for black/frozen frames, crop loss, audio loudness, or safe areas are technical diagnostics, not guarantees of editorial quality.

## Acceptance criteria

- [ ] Export validation catches known malformed outputs.
- [ ] Rendering handles cancellation and temporary-file cleanup.
- [ ] Performance is measured on representative sample media with hardware and media details recorded.
- [ ] Memory and concurrency limits are configurable.
- [ ] Project recovery and database integrity tests pass.
- [ ] Secrets are not stored in plaintext or exposed in logs.
- [ ] External AI processing is opt-in and disclosed.
- [ ] Windows package installs and launches on a clean test machine.
- [ ] License and redistribution obligations are documented.
- [ ] User documentation and known limitations are complete.
- [ ] Final regression suite passes.
- [ ] Release report maps every supported media/profile claim to concrete test evidence.
- [ ] Unapproved performance or accuracy targets are marked `Target pending` rather than invented.
- [ ] Final output validation uses the queued job's immutable `OutputProfile` snapshot.
- [ ] Security review distinguishes untrusted media/external data from reviewed project code and tests.

## Release gate

Do not label the product production-ready until:
1. The complete import → analyze → review → edit → preview → export flow passes.
2. Representative tests cover more than one sport or the app clearly labels its supported sport scope.
3. Known detector limitations and open `Decision required` / `Target pending` items are resolved or explicitly scoped out of the release.
4. The application can recover from common media and render failures.
5. Privacy, licensing, and authorized-content handling have been reviewed.

## Deliverables

- Quality validation subsystem.
- Performance and reliability improvements.
- Windows packaging scripts/build.
- Documentation, evidence-mapped QA report, and release checklist.
- Final regression report.

## Claude Code execution instruction

Audit all prior phases against `CORE_CONTRACTS.md` (§1–§14) before making release changes. Maintain an honest sport/mode support matrix, semantic evaluation baselines (when semantic detectors are implemented), and multi-sport extensibility tests. Fix verified defects; do not add unrelated features. Run the full test suite, build the Windows package, and explicitly document anything that could not be verified.
