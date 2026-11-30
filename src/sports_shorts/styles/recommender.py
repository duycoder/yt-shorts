"""Deterministic, local Auto Style recommender with transparent explanations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from sports_shorts.highlights.models import HighlightCandidate, Sport
from sports_shorts.media.models import MediaSource
from sports_shorts.styles.models import StyleCategory, StyleProfile, TargetPlatform
from sports_shorts.styles.registry import StyleRegistry


@dataclass(frozen=True, slots=True)
class StyleRecommendation:
    profile: StyleProfile
    score: float
    reasons: tuple[str, ...]
    alternatives: tuple[StyleProfile, ...]


def recommend_style(
    registry: StyleRegistry,
    *,
    sport: Sport,
    source: MediaSource,
    candidates: Sequence[HighlightCandidate],
    target_platform: TargetPlatform = TargetPlatform.YOUTUBE_SHORTS,
    has_broadcast_scoreboard: bool = False,
) -> StyleRecommendation:
    """Recommend a starting StyleProfile locally with explicit reasons (always overridable)."""
    available = registry.list_styles()
    if not available:
        raise ValueError("StyleRegistry contains no styles to recommend.")

    meta = source.metadata
    source_fps = meta.frame_rate if (meta and meta.frame_rate) else 30.0
    is_landscape = bool(meta and meta.width > meta.height)
    has_audio = bool(meta and meta.audio_stream_count > 0)
    avg_dur_ms = (
        sum(max(500, c.end_ms - c.start_ms) for c in candidates) / len(candidates)
        if candidates
        else 6_000.0
    )
    clip_count = len(candidates)

    scored: list[tuple[float, StyleProfile, list[str]]] = []
    for profile in available:
        if profile.category is StyleCategory.REFERENCE_PROPOSED:
            continue
        score = 50.0
        reasons: list[str] = []

        # 1. Sport-specific fit
        if sport is not Sport.GENERAL and sport in profile.supported_sports and len(profile.supported_sports) == 1:
            score += 22.0
            reasons.append(f"Tuned specifically for {sport.value} framing and rally/play dynamics.")
        elif sport in profile.supported_sports:
            score += 8.0

        # 2. Broadcast scoreboard protection
        if has_broadcast_scoreboard:
            if profile.category is StyleCategory.BROADCAST or profile.composition.auto_detect_scoreboard:
                score += 18.0
                reasons.append("Protects detected broadcast graphics and match scoreboards.")

        # 3. Highlight pacing & clip count
        if avg_dur_ms <= 4_500 and clip_count >= 3:
            if profile.category in {StyleCategory.VIRAL, StyleCategory.HYPER}:
                score += 12.0
                reasons.append(f"Fast-cut pacing suits {clip_count} short moments (avg {avg_dur_ms / 1000:.1f}s).")
        elif avg_dur_ms >= 9_000:
            if profile.category in {StyleCategory.CINEMATIC, StyleCategory.STORYTELLING, StyleCategory.SPORT_VARIANT}:
                score += 10.0
                reasons.append(f"Deliberate pacing fits longer sequences (avg {avg_dur_ms / 1000:.1f}s).")

        # 4. Target platform audience
        if target_platform in {TargetPlatform.TIKTOK, TargetPlatform.REELS}:
            if profile.category in {StyleCategory.VIRAL, StyleCategory.HYPER, StyleCategory.SPORT_VARIANT}:
                score += 7.0
                reasons.append(f"Matches crisp vertical rhythm for {target_platform.value.replace('_', ' ')}.")
        elif target_platform is TargetPlatform.YOUTUBE_SHORTS:
            if profile.category in {StyleCategory.SPORT_VARIANT, StyleCategory.CLEAN, StyleCategory.VIRAL, StyleCategory.BROADCAST}:
                score += 6.0
                reasons.append("Balanced vertical framing and loudness suited for YouTube Shorts.")

        # 5. Capability compatibility
        if "high_fps_slowmo" in profile.required_capabilities and source_fps < 50.0:
            score -= 8.0
        elif source_fps >= 50.0 and profile.slow_motion.frequency_preset.value != "off":
            score += 6.0
            reasons.append(f"Source frame rate ({source_fps:.0f} fps) supports smooth selective slow motion.")

        if "audio_stream" in profile.required_capabilities and not has_audio:
            score -= 10.0

        if is_landscape and profile.composition.framing_mode.value in {"fit_background", "broadcast_aware"} and sport in {Sport.BADMINTON, Sport.TENNIS}:
            score += 8.0
            reasons.append("Preserves full-court landscape context instead of over-cropping across opposite baselines.")

        if not reasons:
            reasons.append("Balanced general-purpose starting profile for local vertical export.")
        scored.append((score, profile, reasons))

    scored.sort(key=lambda item: (-item[0], item[1].name.lower()))
    best_score, best_profile, best_reasons = scored[0]
    alternatives = tuple(item[1] for item in scored[1:4])
    return StyleRecommendation(
        profile=best_profile,
        score=round(best_score, 1),
        reasons=tuple(best_reasons),
        alternatives=alternatives,
    )
