"""Deterministically apply a validated StyleProfile to CompositionConfig, EditPlan, and RenderConfig."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Sequence

from sports_shorts.clips.models import RenderConfig
from sports_shorts.composition.models import CompositionConfig
from sports_shorts.editing.models import (
    AudioFadeOperation,
    AudioGainOperation,
    CaptionTrackOperation,
    ColorAdjustmentOperation,
    ColorPreset,
    EditOperation,
    EditPlan,
    MusicTrackOperation,
    OperationType,
    SlowMoFrequencyPreset,
    TextOverlayOperation,
    TextTemplate,
    TransitionOperation,
    TransitionType,
    ZoomIntensityPreset,
)
from sports_shorts.highlights.models import HighlightCandidate, Sport
from sports_shorts.media.models import MediaSource
from sports_shorts.styles.models import StyleProfile


@dataclass(frozen=True, slots=True)
class AppliedStyleResult:
    render_config: RenderConfig
    composition_config: CompositionConfig
    edit_plan: EditPlan
    style_snapshot: dict[str, Any]
    fallback_warnings: tuple[str, ...]


def apply_style_to_configs(
    profile: StyleProfile,
    base_render_config: RenderConfig,
    source: MediaSource,
    candidates: Sequence[HighlightCandidate],
    *,
    sport: Sport | None = None,
    intensity_override: float | None = None,
    existing_edit_plan: EditPlan | None = None,
) -> AppliedStyleResult:
    """Translate a StyleProfile into Render/Composition/Edit configs without altering highlights.

    Unsupported effects and missing assets trigger explicit fallback disclosures instead of crashes.
    """
    eff_intensity = (
        profile.intensity
        if intensity_override is None
        else max(0.0, min(1.5, float(intensity_override)))
    )
    prohibited = set(profile.prohibited_effects)
    warnings: list[str] = []

    effective_sport = sport or (candidates[0].sport if candidates else Sport.GENERAL)
    meta = source.metadata
    source_fps = (meta.frame_rate if meta and meta.frame_rate else 30.0)
    has_audio = bool(meta and meta.audio_stream_count > 0)

    # 1. CompositionConfig — preserves any user-locked protected region or manual keyframes
    base_comp = base_render_config.composition
    comp_pref = profile.composition
    from sports_shorts.composition.models import FallbackBehavior, FramingMode
    from sports_shorts.composition.policies import policy_for

    sport_pol = policy_for(effective_sport)
    if sport_pol.shuttle_tracking and comp_pref.framing_mode is FramingMode.SMART_TRACK:
        eff_fallback = FallbackBehavior.CENTER_CROP
        eff_max_move = max(comp_pref.max_movement_per_second, sport_pol.max_movement_per_second)
        eff_look_ahead = min(comp_pref.look_ahead_ms, sport_pol.look_ahead_ms)
        eff_sample_rate = max(base_comp.tracking_sample_rate_hz, sport_pol.sample_rate_hz)
    else:
        eff_fallback = comp_pref.low_confidence_fallback
        eff_max_move = comp_pref.max_movement_per_second
        eff_look_ahead = comp_pref.look_ahead_ms
        eff_sample_rate = base_comp.tracking_sample_rate_hz

    composition_config = CompositionConfig(
        aspect_ratio=comp_pref.aspect_ratio,
        framing_mode=comp_pref.framing_mode,
        background_style=comp_pref.background_style,
        safe_area_percent=comp_pref.safe_area_percent,
        show_safe_area=base_comp.show_safe_area,
        manual_keyframes=base_comp.manual_keyframes,
        protected_region=base_comp.protected_region,
        auto_detect_scoreboard=comp_pref.auto_detect_scoreboard,
        low_confidence_fallback=eff_fallback,
        sport_policy=effective_sport,
        look_ahead_ms=eff_look_ahead,
        max_movement_per_second=eff_max_move,
        confidence_threshold=base_comp.confidence_threshold,
        deadzone=base_comp.deadzone,
        tracking_sample_rate_hz=eff_sample_rate,
        output_width=base_comp.output_width,
    )

    # 2. Build Phase 5 EditPlan scaled by intensity while honoring prohibited_effects & fallbacks
    ops: list[EditOperation] = []
    short_duration_est = max(
        1_000,
        sum(max(500, c.end_ms - c.start_ms) for c in candidates) if candidates else (meta.duration_ms if meta else 5_000),
    )

    # Transitions
    if (
        profile.transitions.enabled
        and profile.transitions.transition_type is TransitionType.CROSSFADE
        and OperationType.TRANSITION not in prohibited
        and eff_intensity > 0.05
    ):
        scaled_dur = max(100, min(1_500, round(profile.transitions.duration_ms * min(1.3, max(0.5, eff_intensity)))))
        if len(candidates) >= 2:
            ops.append(
                TransitionOperation(
                    operation_id="style_transition",
                    transition_type=TransitionType.CROSSFADE,
                    duration_ms=scaled_dur,
                    enabled=True,
                    evidence_reference=f"style:{profile.style_id}",
                )
            )
        else:
            warnings.append("Crossfade transition skipped because only one highlight segment is selected.")

    # Selective Zoom preset
    zoom_preset = profile.zoom.intensity_preset
    if OperationType.ZOOM in prohibited or eff_intensity <= 0.05:
        zoom_preset = ZoomIntensityPreset.OFF
    elif zoom_preset is not ZoomIntensityPreset.OFF:
        zoom_preset = _scale_zoom_preset(zoom_preset, eff_intensity)

    # Selective Slow-Motion preset with FPS capability fallback
    slowmo_preset = profile.slow_motion.frequency_preset
    if OperationType.SPEED_CHANGE in prohibited or eff_intensity <= 0.05:
        slowmo_preset = SlowMoFrequencyPreset.OFF
    elif slowmo_preset is not SlowMoFrequencyPreset.OFF:
        if source_fps < 25.0:
            slowmo_preset = SlowMoFrequencyPreset.OFF
            warnings.append(
                f"Style slow motion disabled because source frame rate ({source_fps:.1f} fps) is below 25 fps."
            )
        elif source_fps < 50.0 and "high_fps_slowmo" in profile.required_capabilities:
            warnings.append(
                f"Source frame rate ({source_fps:.1f} fps) is below 50 fps; slow motion will clamp safely to >=24 effective fps."
            )

    # Color adjustment scaled by intensity
    if (
        profile.color.enabled
        and profile.color.preset is not ColorPreset.NONE
        and OperationType.COLOR_ADJUSTMENT not in prohibited
        and eff_intensity > 0.05
    ):
        c = max(0.70, min(1.50, 1.0 + (profile.color.contrast - 1.0) * eff_intensity))
        b = max(-0.25, min(0.25, profile.color.brightness * eff_intensity))
        s = max(0.50, min(1.60, 1.0 + (profile.color.saturation - 1.0) * eff_intensity))
        ops.append(
            ColorAdjustmentOperation(
                operation_id="style_color",
                preset=ColorPreset.CUSTOM,
                contrast=round(c, 3),
                brightness=round(b, 3),
                saturation=round(s, 3),
                enabled=True,
                evidence_reference=f"style:{profile.style_id}",
            )
        )

    # Typography: Title overlay (never fabricate player/team labels!)
    typo = profile.typography
    if (
        typo.enable_title_by_default
        and OperationType.TEXT_OVERLAY not in prohibited
        and eff_intensity > 0.05
        and typo.title_template is not TextTemplate.PLAYER_LABEL
    ):
        title_end = max(800, min(short_duration_est, 3_000))
        ops.append(
            TextOverlayOperation(
                operation_id="style_title",
                timeline_start_ms=0,
                timeline_end_ms=title_end,
                text=typo.default_title_text,
                template=typo.title_template,
                font_family=typo.font_family,
                font_size=typo.title_font_size,
                text_color=typo.text_color,
                stroke_color=typo.stroke_color,
                stroke_width=typo.stroke_width,
                box_color=typo.box_color,
                box_opacity=typo.box_opacity,
                anchor_x=0.50,
                anchor_y=typo.title_anchor_y,
                animation=typo.title_animation,
                enabled=True,
                evidence_reference=f"style:{profile.style_id}",
            )
        )

    # Preserve existing user captions & verified identity labels, restyled with the new style's tokens
    if existing_edit_plan is not None:
        for existing in existing_edit_plan.operations:
            if isinstance(existing, CaptionTrackOperation) and existing.cues:
                ops.append(
                    replace(
                        existing,
                        font_family=typo.font_family,
                        font_size=typo.caption_font_size,
                        text_color=typo.text_color,
                        highlight_color=typo.highlight_color,
                        stroke_color=typo.stroke_color,
                        stroke_width=typo.stroke_width,
                        box_color=typo.box_color,
                        box_opacity=typo.box_opacity,
                        anchor_y=typo.caption_anchor_y,
                        animation=typo.caption_animation,
                    )
                )
            elif isinstance(existing, TextOverlayOperation) and (
                existing.operation_id.startswith("text_layer_")
                or (
                    existing.enabled
                    and existing.template is TextTemplate.PLAYER_LABEL
                    and existing.verified_by_user
                )
            ):
                ops.append(existing)

    # Audio gain, fades, and optional licensed music with missing-asset fallback
    aud = profile.audio
    if has_audio:
        if OperationType.AUDIO_GAIN not in prohibited and (
            aud.loudness_normalize or abs(aud.gain_db) > 1e-3 or not aud.keep_commentary
        ):
            ops.append(
                AudioGainOperation(
                    operation_id="style_audio_gain",
                    keep_commentary=aud.keep_commentary,
                    gain_db=round(aud.gain_db * min(1.2, eff_intensity), 2),
                    loudness_normalize=aud.loudness_normalize,
                    target_lufs=aud.target_lufs,
                    enabled=True,
                    evidence_reference=f"style:{profile.style_id}",
                )
            )
        if OperationType.AUDIO_FADE not in prohibited and (aud.fade_in_ms > 0 or aud.fade_out_ms > 0):
            ops.append(
                AudioFadeOperation(
                    operation_id="style_audio_fade",
                    fade_in_ms=aud.fade_in_ms,
                    fade_out_ms=aud.fade_out_ms,
                    enabled=True,
                    evidence_reference=f"style:{profile.style_id}",
                )
            )
    elif aud.loudness_normalize or abs(aud.gain_db) > 1e-3:
        warnings.append("Source video has no audio track; style commentary audio processing skipped.")

    if aud.music_asset_path.strip() and OperationType.MUSIC_TRACK not in prohibited:
        music_file = Path(aud.music_asset_path).expanduser().resolve()
        if not music_file.is_file():
            warnings.append(
                f"Style music asset ({music_file.name}) is missing; rendering without background music."
            )
        elif not aud.music_license_attested:
            warnings.append(
                "Style music track lacks rights attestation; skipped until the user confirms license rights."
            )
        else:
            ops.append(
                MusicTrackOperation(
                    operation_id="style_music",
                    asset_path=str(music_file),
                    license_attested=True,
                    gain_db=aud.music_gain_db,
                    duck_under_commentary=aud.duck_under_commentary,
                    enabled=True,
                    evidence_reference=f"style:{profile.style_id}",
                )
            )

    edit_plan = EditPlan(
        operations=tuple(ops),
        zoom_preset=zoom_preset,
        slowmo_preset=slowmo_preset,
    )

    snapshot = profile.version_snapshot(eff_intensity)
    pacing = profile.pacing
    render_config = replace(
        base_render_config,
        mode=pacing.output_mode,
        target_duration_ms=pacing.target_duration_ms,
        min_segment_duration_ms=pacing.min_segment_duration_ms,
        max_segment_duration_ms=pacing.max_segment_duration_ms,
        max_outputs=pacing.max_outputs,
        pre_roll_ms=pacing.pre_roll_ms,
        post_roll_ms=pacing.post_roll_ms,
        composition=composition_config,
        edit_plan=edit_plan,
        style_metadata=snapshot,
    )
    return AppliedStyleResult(
        render_config=render_config,
        composition_config=composition_config,
        edit_plan=edit_plan,
        style_snapshot=snapshot,
        fallback_warnings=tuple(dict.fromkeys(warnings)),
    )


def _scale_zoom_preset(preset: ZoomIntensityPreset, intensity: float) -> ZoomIntensityPreset:
    ladder = [
        ZoomIntensityPreset.OFF,
        ZoomIntensityPreset.SUBTLE,
        ZoomIntensityPreset.MODERATE,
        ZoomIntensityPreset.STRONG,
    ]
    idx = ladder.index(preset)
    if intensity < 0.5:
        idx = max(0, idx - 1)
    elif intensity > 1.25:
        idx = min(len(ladder) - 1, idx + 1)
    return ladder[idx]
