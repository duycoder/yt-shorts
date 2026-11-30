"""Typed errors used to present actionable messages to the user."""


class SportsShortsError(Exception):
    """Base class for errors that are safe to show in the application UI."""


class ProjectError(SportsShortsError):
    """Project creation, opening, or persistence failed."""


class MediaImportError(SportsShortsError):
    """A local source could not be inspected or imported."""


class MediaToolUnavailable(MediaImportError):
    """A required FFmpeg command-line tool is not installed or usable."""


class MediaProbeTimeout(MediaImportError):
    """ffprobe did not finish before its configured deadline."""


class ImportCancelled(MediaImportError):
    """The user cancelled an import before it was committed."""


class UnsupportedMediaError(MediaImportError):
    """The selected file does not contain a supported video stream."""


class UrlValidationError(SportsShortsError):
    """A URL is malformed, unsupported, or lacks an authorization attestation."""


class UrlAcquisitionUnavailable(SportsShortsError):
    """No permitted provider is configured to acquire a validated video URL."""


class AnalysisError(SportsShortsError):
    """A local highlight analysis could not complete."""


class AnalysisCancelled(AnalysisError):
    """The user cancelled highlight analysis before results were saved."""


class ClipGenerationError(SportsShortsError):
    """A clip plan or export could not be completed safely."""


class RenderCancelled(ClipGenerationError):
    """The user cancelled rendering before outputs were published."""


class RenderToolUnavailable(ClipGenerationError):
    """FFmpeg or a required encoder is unavailable."""


class RenderTimeout(ClipGenerationError):
    """FFmpeg exceeded the configured render time limit."""


class EditingError(ClipGenerationError):
    """An editing operation, caption cue, or audio asset is invalid or unsafe to render."""


class StyleError(SportsShortsError):
    """A style profile, reference analysis, or style application failed validation."""


class ProductionError(SportsShortsError):
    """A timeline edit, revision, naming template, or batch queue operation failed."""


class QualityValidationError(SportsShortsError):
    """An exported Short failed mandatory technical readability or integrity validation."""


class SecurityError(SportsShortsError):
    """Secret storage or security validation failed."""
