"""Honest sport profile declarations for heuristic analysis strategies."""

from __future__ import annotations

from dataclasses import dataclass

from sports_shorts.highlights.models import Sport


@dataclass(frozen=True, slots=True)
class SportProfile:
    sport: Sport
    display_name: str
    weights: dict[str, float]
    heuristic_signals: tuple[str, ...]
    unavailable_detectors: tuple[str, ...]


_SIGNALS = ("motion", "motion_change", "scene_change", "audio_peak")

PROFILES: dict[Sport, SportProfile] = {
    Sport.GENERAL: SportProfile(
        sport=Sport.GENERAL,
        display_name="Unknown / General Sports",
        weights=dict(zip(_SIGNALS, (0.30, 0.20, 0.15, 0.35), strict=True)),
        heuristic_signals=(
            "generic sampled-frame motion heuristic",
            "frame-difference scene-change heuristic",
            "relative audio-energy peak heuristic",
        ),
        unavailable_detectors=("player/object tracking", "sport-action classification", "scoreboard OCR", "crowd/commentary recognition"),
    ),
    Sport.BADMINTON: SportProfile(
        sport=Sport.BADMINTON,
        display_name="Badminton",
        weights=dict(zip(_SIGNALS, (0.40, 0.25, 0.05, 0.30), strict=True)),
        heuristic_signals=(
            "generic sampled-frame motion heuristic",
            "frame-difference scene-change heuristic",
            "relative audio-energy peak heuristic",
        ),
        unavailable_detectors=("shuttle tracking", "player pose tracking", "rally/smash/defense classification", "crowd/commentary recognition"),
    ),
    Sport.FOOTBALL: SportProfile(
        sport=Sport.FOOTBALL,
        display_name="Football / Soccer",
        weights=dict(zip(_SIGNALS, (0.22, 0.18, 0.12, 0.48), strict=True)),
        heuristic_signals=(
            "generic sampled-frame motion heuristic",
            "frame-difference scene-change heuristic",
            "relative audio-energy peak heuristic",
        ),
        unavailable_detectors=("ball/player tracking", "attack/shot/save/goal classification", "scoreboard OCR", "crowd/commentary recognition"),
    ),
    Sport.BASKETBALL: SportProfile(
        sport=Sport.BASKETBALL,
        display_name="Basketball",
        weights=dict(zip(_SIGNALS, (0.32, 0.24, 0.08, 0.36), strict=True)),
        heuristic_signals=(
            "generic sampled-frame motion heuristic",
            "frame-difference scene-change heuristic",
            "relative audio-energy peak heuristic",
        ),
        unavailable_detectors=("ball/player tracking", "fast-break/shot/block/dunk classification", "scoreboard OCR", "crowd/commentary recognition"),
    ),
    Sport.TENNIS: SportProfile(
        sport=Sport.TENNIS,
        display_name="Tennis",
        weights=dict(zip(_SIGNALS, (0.40, 0.25, 0.05, 0.30), strict=True)),
        heuristic_signals=(
            "generic sampled-frame motion heuristic",
            "frame-difference scene-change heuristic",
            "relative audio-energy peak heuristic",
        ),
        unavailable_detectors=("ball tracking", "serve/return/winner/rally classification", "player pose tracking", "crowd/commentary recognition"),
    ),
}


def profile_for(sport: Sport) -> SportProfile:
    """Return the declared heuristic weighting and missing detector capabilities."""
    return PROFILES[sport]

