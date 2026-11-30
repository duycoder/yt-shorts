# Phase 8 — Quality, Performance, Security & Release

## Objective

Make the application reliable for regular Windows use: predictable rendering, clear diagnostics, resource management, safe packaging, and documented limitations.

## Quality validation

Validate every export for:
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

Quality checks should produce warnings and actionable explanations. Avoid claiming that automated checks guarantee editorial quality.

## Performance and resource management

- Profile analysis and rendering on representative hardware.
- Use configurable proxy/preview resolution.
- Avoid loading full-resolution video frames into memory unnecessarily.
- Stream frames and use bounded queues.
- Limit concurrent renders.
- Provide progress updates and cancellation.
- Detect available hardware encoders and use them only when supported.
- Keep a reliable CPU fallback.
- Record performance metrics without collecting private video content.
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

- Never execute code from a video or repository.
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
- supported input formats
- known limitations by sport and detector
- privacy and external AI processing explanation
- copyright/authorized-content reminder
- troubleshooting guide
- changelog and version number

## Acceptance criteria

- [ ] Export validation catches known malformed outputs.
- [ ] Rendering handles cancellation and temporary-file cleanup.
- [ ] Performance is measured on representative sample media.
- [ ] Memory and concurrency limits are configurable.
- [ ] Project recovery and database integrity tests pass.
- [ ] Secrets are not stored in plaintext or exposed in logs.
- [ ] External AI processing is opt-in and disclosed.
- [ ] Windows package installs and launches on a clean test machine.
- [ ] License and redistribution obligations are documented.
- [ ] User documentation and known limitations are complete.
- [ ] Final regression suite passes.

## Release gate

Do not label the product production-ready until:
1. The complete import → analyze → review → edit → preview → export flow passes.
2. Representative tests cover more than one sport or the app clearly labels its supported sport scope.
3. Known detector limitations are documented.
4. The application can recover from common media and render failures.
5. Privacy, licensing, and authorized-content handling have been reviewed.

## Deliverables

- Quality validation subsystem.
- Performance and reliability improvements.
- Windows packaging scripts/build.
- Documentation and release checklist.
- Final regression report.

## Claude Code execution instruction

Audit all prior phases before making release changes. Fix verified defects; do not add unrelated features. Run the full test suite, build the Windows package, and document anything that could not be verified.
