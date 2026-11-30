"""Sport-specific framing policies for vertical composition."""

from __future__ import annotations

from dataclasses import dataclass, replace

from sports_shorts.composition.models import CompositionConfig, FallbackBehavior, FramingMode
from sports_shorts.highlights.models import Sport


@dataclass(frozen=True, slots=True)
class SportFramingPolicy:
    """Explicit reframing rules tuned to how action unfolds in each sport."""

    sport: Sport
    display_name: str
    recommended_mode: FramingMode
    default_fallback: FallbackBehavior
    max_movement_per_second: float
    look_ahead_ms: int
    smoothing_alpha: float
    deadzone: float
    confidence_threshold: float
    wide_spread_threshold: float
    prefer_primary_subject: bool
    vertical_bias: float
    guidance: str
    # Optional play-zone ROI, horizontal pan guard, sampling rate, and shuttle-direction tracking
    roi_left: float = 0.0
    roi_top: float = 0.0
    roi_right: float = 1.0
    roi_bottom: float = 1.0
    max_pan_deviation: float = 0.50
    sample_rate_hz: int = 2
    shuttle_tracking: bool = False

    def __post_init__(self) -> None:
        if not 0.05 <= self.max_movement_per_second <= 2.0:
            raise ValueError("Policy movement speed must be between 0.05 and 2.0.")
        if not 0 <= self.look_ahead_ms <= 5_000:
            raise ValueError("Policy look-ahead must be between 0 and 5,000 ms.")
        if not 0.05 <= self.smoothing_alpha <= 1.0:
            raise ValueError("Policy smoothing alpha must be between 0.05 and 1.0.")
        if not 0.0 <= self.deadzone <= 0.25:
            raise ValueError("Policy deadzone must be between 0.0 and 0.25.")
        if not 0.0 <= self.confidence_threshold <= 1.0:
            raise ValueError("Policy confidence threshold must be between 0.0 and 1.0.")
        if not 0.15 <= self.wide_spread_threshold <= 1.0:
            raise ValueError("Policy wide-spread threshold must be between 0.15 and 1.0.")
        if not 0.0 <= self.vertical_bias <= 1.0:
            raise ValueError("Policy vertical bias must be between 0.0 and 1.0.")


POLICIES: dict[Sport, SportFramingPolicy] = {
    Sport.GENERAL: SportFramingPolicy(
        sport=Sport.GENERAL,
        display_name="General sports",
        recommended_mode=FramingMode.SMART_TRACK,
        default_fallback=FallbackBehavior.FIT_BACKGROUND,
        max_movement_per_second=0.45,
        look_ahead_ms=500,
        smoothing_alpha=0.45,
        deadzone=0.025,
        confidence_threshold=0.18,
        wide_spread_threshold=0.58,
        prefer_primary_subject=True,
        vertical_bias=0.50,
        guidance="Smoothly follows concentrated motion; falls back to full frame when motion is weak or wide.",
    ),
    Sport.BADMINTON: SportFramingPolicy(
        sport=Sport.BADMINTON,
        display_name="Badminton",
        recommended_mode=FramingMode.SMART_TRACK,
        default_fallback=FallbackBehavior.CENTER_CROP,
        max_movement_per_second=0.65,
        look_ahead_ms=250,
        smoothing_alpha=0.55,
        deadzone=0.018,
        confidence_threshold=0.12,
        wide_spread_threshold=0.72,
        prefer_primary_subject=True,
        vertical_bias=0.50,
        guidance=(
            "Full-height 9:16 close-up pan locked strictly inside the badminton court (41%–59% center X, "
            "below top LED boards at y>=40% and above bottom banners at y<=77%), following players & shuttle at 5 fps."
        ),
        roi_left=0.22,
        roi_top=0.40,
        roi_right=0.78,
        roi_bottom=0.77,
        max_pan_deviation=0.09,
        sample_rate_hz=5,
        shuttle_tracking=True,
    ),
    Sport.TENNIS: SportFramingPolicy(
        sport=Sport.TENNIS,
        display_name="Tennis",
        recommended_mode=FramingMode.SMART_TRACK,
        default_fallback=FallbackBehavior.CENTER_CROP,
        max_movement_per_second=0.65,
        look_ahead_ms=280,
        smoothing_alpha=0.55,
        deadzone=0.02,
        confidence_threshold=0.14,
        wide_spread_threshold=0.74,
        prefer_primary_subject=True,
        vertical_bias=0.50,
        guidance=(
            "Full-height 9:16 close-up pan locked inside the tennis court (38%–62% center X), "
            "ignoring top crowd/LED ads and keeping 9:16 close-up framing at 5 fps."
        ),
        roi_left=0.18,
        roi_top=0.36,
        roi_right=0.82,
        roi_bottom=0.80,
        max_pan_deviation=0.12,
        sample_rate_hz=5,
        shuttle_tracking=True,
    ),
    Sport.FOOTBALL: SportFramingPolicy(
        sport=Sport.FOOTBALL,
        display_name="Football",
        recommended_mode=FramingMode.SMART_TRACK,
        default_fallback=FallbackBehavior.FIT_BACKGROUND,
        max_movement_per_second=0.30,
        look_ahead_ms=650,
        smoothing_alpha=0.35,
        deadzone=0.04,
        confidence_threshold=0.20,
        wide_spread_threshold=0.55,
        prefer_primary_subject=False,
        vertical_bias=0.50,
        guidance="Follows play steadily with long look-ahead and low pan speed; falls back to full pitch on wide transitions.",
    ),
    Sport.BASKETBALL: SportFramingPolicy(
        sport=Sport.BASKETBALL,
        display_name="Basketball",
        recommended_mode=FramingMode.SMART_TRACK,
        default_fallback=FallbackBehavior.FIT_BACKGROUND,
        max_movement_per_second=0.55,
        look_ahead_ms=400,
        smoothing_alpha=0.52,
        deadzone=0.02,
        confidence_threshold=0.16,
        wide_spread_threshold=0.62,
        prefer_primary_subject=True,
        vertical_bias=0.48,
        guidance="Balances primary ball-handler motion with nearby players and basket context using responsive tracking.",
    ),
}


def policy_for(sport: Sport) -> SportFramingPolicy:
    return POLICIES.get(sport, POLICIES[Sport.GENERAL])


def apply_policy_defaults(config: CompositionConfig, sport: Sport) -> CompositionConfig:
    """Return a copy of config populated with the recommended parameters for a sport."""
    policy = policy_for(sport)
    return replace(
        config,
        sport_policy=sport,
        framing_mode=policy.recommended_mode,
        low_confidence_fallback=policy.default_fallback,
        max_movement_per_second=policy.max_movement_per_second,
        look_ahead_ms=policy.look_ahead_ms,
        confidence_threshold=policy.confidence_threshold,
        deadzone=policy.deadzone,
        tracking_sample_rate_hz=policy.sample_rate_hz,
    )
