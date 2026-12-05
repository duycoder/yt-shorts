"""Sport-agnostic layout presets and sequence builders for the Simple Text Overlay Editor."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Sequence

from sports_shorts.editing.models import (
    TextAlignment,
    TextAnimation,
    TextOverlayOperation,
    TextTemplate,
)

TEXT_LAYER_ID_PREFIX = "text_layer_"

# Curated, reliable fonts preinstalled on Windows 10/11 with clean sports typography
DEFAULT_TEXT_FONTS: tuple[str, ...] = (
    "Bahnschrift",
    "Segoe UI",
    "Impact",
    "Arial Black",
    "Arial",
    "Trebuchet MS",
    "Georgia",
    "Consolas",
)

QUICK_COLOR_SWATCHES: tuple[tuple[str, str], ...] = (
    ("White", "#FFFFFF"),
    ("Gold", "#FACC15"),
    ("Sky", "#38BDF8"),
    ("Crimson", "#EF4444"),
    ("Mint", "#22C55E"),
    ("Slate", "#0F172A"),
)

# Default 6-item sports intro sequence (EP. 03 = series episode number, NOT rally index)
DEFAULT_SEQUENCE_LINES: tuple[str, ...] = (
    "US OPEN 2022",
    "KENTO MOMOTA",
    "VS",
    "LIN DAN",
    "SET 1 · 20–10",
    "BEST RALLIES · EP. 03",
)

HOOK_TEMPLATE_CHOICES: tuple[tuple[str, str], ...] = (
    ("shot_count_hook", "Shot-Count Hook (e.g. 26-SHOT RALLY 🔥)"),
    ("climax_hook", "Climax Teaser Hook (e.g. WAIT FOR SHOT #26 💥)"),
    ("speed_hook", "Reflex Speed Hook (e.g. 0.3s REFLEX BATTLE ⚡)"),
    ("matchup_classic", "Classic Matchup Stack (Snappy 2.8s)"),
)


@dataclass(frozen=True, slots=True)
class TextLayoutPreset:
    preset_id: str
    name: str
    description: str
    font_family: str
    secondary_font_family: str
    base_font_size: int
    bold: bool
    italic: bool
    text_color: str
    accent_color: str
    muted_color: str
    stroke_color: str
    stroke_width: int
    shadow_color: str
    shadow_offset: int
    box_color: str
    box_opacity: float
    text_opacity: float
    letter_spacing: float
    alignment: TextAlignment
    enter_animation: TextAnimation
    exit_animation: TextAnimation
    enter_duration_ms: int
    exit_duration_ms: int


TEXT_LAYOUT_PRESETS: dict[str, TextLayoutPreset] = {
    "sports_broadcast": TextLayoutPreset(
        preset_id="sports_broadcast",
        name="Sports Broadcast",
        description="Clean borderless Bahnschrift 60px sports typography with crisp outline, drop shadow & gold accents.",
        font_family="Bahnschrift",
        secondary_font_family="Bahnschrift",
        base_font_size=60,
        bold=True,
        italic=False,
        text_color="#FFFFFF",
        accent_color="#FACC15",
        muted_color="#E2E8F0",
        stroke_color="#0F172A",
        stroke_width=3,
        shadow_color="#000000",
        shadow_offset=3,
        box_color="#0F172A",
        box_opacity=0.0,
        text_opacity=1.0,
        letter_spacing=2.0,
        alignment=TextAlignment.CENTER,
        enter_animation=TextAnimation.SLIDE,
        exit_animation=TextAnimation.FADE,
        enter_duration_ms=300,
        exit_duration_ms=260,
    ),
    "minimal": TextLayoutPreset(
        preset_id="minimal",
        name="Minimal",
        description="Clean borderless sports typography with crisp shadow and generous breathing room.",
        font_family="Segoe UI",
        secondary_font_family="Segoe UI",
        base_font_size=46,
        bold=True,
        italic=False,
        text_color="#FFFFFF",
        accent_color="#38BDF8",
        muted_color="#CBD5E1",
        stroke_color="#0F172A",
        stroke_width=1,
        shadow_color="#000000",
        shadow_offset=2,
        box_color="#0F172A",
        box_opacity=0.0,
        text_opacity=1.0,
        letter_spacing=1.5,
        alignment=TextAlignment.CENTER,
        enter_animation=TextAnimation.FADE,
        exit_animation=TextAnimation.FADE,
        enter_duration_ms=280,
        exit_duration_ms=250,
    ),
    "cinematic": TextLayoutPreset(
        preset_id="cinematic",
        name="Cinematic",
        description="Wide-tracked theatrical titles with subtle scrim and smooth scale reveal.",
        font_family="Georgia",
        secondary_font_family="Bahnschrift",
        base_font_size=48,
        bold=True,
        italic=False,
        text_color="#F8FAFC",
        accent_color="#FDE047",
        muted_color="#E2E8F0",
        stroke_color="#09090B",
        stroke_width=2,
        shadow_color="#000000",
        shadow_offset=4,
        box_color="#09090B",
        box_opacity=0.38,
        text_opacity=0.96,
        letter_spacing=5.0,
        alignment=TextAlignment.CENTER,
        enter_animation=TextAnimation.SCALE,
        exit_animation=TextAnimation.FADE,
        enter_duration_ms=380,
        exit_duration_ms=340,
    ),
}


def get_text_preset(preset_id: str) -> TextLayoutPreset:
    return TEXT_LAYOUT_PRESETS.get(preset_id, TEXT_LAYOUT_PRESETS["sports_broadcast"])


def new_text_layer_id() -> str:
    return f"{TEXT_LAYER_ID_PREFIX}{uuid.uuid4().hex[:10]}"


def create_single_text_layer(
    text: str = "HIGHLIGHT",
    *,
    start_ms: int = 0,
    end_ms: int = 3_000,
    clip_duration_ms: int = 10_000,
    preset_id: str = "sports_broadcast",
    anchor_x: float = 0.50,
    anchor_y: float = 0.16,
    display_order: int = 0,
    operation_id: str | None = None,
) -> TextOverlayOperation:
    """Create one customizable, freely-positioned text overlay item."""
    preset = get_text_preset(preset_id)
    clamped_start = max(0, min(start_ms, max(0, clip_duration_ms - 200)))
    clamped_end = max(clamped_start + 200, min(end_ms, max(clamped_start + 200, clip_duration_ms)))
    return TextOverlayOperation(
        operation_id=operation_id or new_text_layer_id(),
        timeline_start_ms=clamped_start,
        timeline_end_ms=clamped_end,
        text=text.strip() or "HIGHLIGHT",
        template=TextTemplate.TOP_HEADLINE,
        verified_by_user=True,
        font_family=preset.font_family,
        font_size=preset.base_font_size,
        text_color=preset.text_color,
        stroke_color=preset.stroke_color,
        stroke_width=preset.stroke_width,
        shadow_color=preset.shadow_color,
        shadow_offset=preset.shadow_offset,
        box_color=preset.box_color,
        box_opacity=preset.box_opacity,
        anchor_x=anchor_x,
        anchor_y=anchor_y,
        animation=preset.enter_animation,
        enabled=True,
        bold=preset.bold,
        italic=preset.italic,
        alignment=preset.alignment,
        letter_spacing=preset.letter_spacing,
        text_opacity=preset.text_opacity,
        exit_animation=preset.exit_animation,
        enter_duration_ms=preset.enter_duration_ms,
        exit_duration_ms=preset.exit_duration_ms,
        free_position=True,
        display_order=display_order,
    )


def build_text_sequence(
    lines: Sequence[str],
    *,
    clip_duration_ms: int = 10_000,
    preset_id: str = "sports_broadcast",
    start_ms: int = 200,
    stagger_ms: int = 350,
    hold_duration_ms: int = 4_500,
    stacked_overlap: bool = True,
    base_display_order: int = 0,
    bottom_series_tag: bool = False,
) -> list[TextOverlayOperation]:
    """Create an ordered sequence of independently editable text layers in upper-center layout.

    When ``stacked_overlap=True``, items stagger in sequentially and remain stacked together
    in the upper-center zone (above the main action). When ``bottom_series_tag=True``, a trailing
    ``series_tag`` (e.g., ``BEST RALLIES · EP. 01``) is anchored cleanly near the lower court
    (``anchor_y=0.80``). When ``stacked_overlap=False``, items appear one after another at the
    same upper-center anchor.
    """
    cleaned = [line.strip() for line in lines if line and line.strip()]
    if not cleaned:
        return []

    preset = get_text_preset(preset_id)
    safe_clip_ms = max(1_000, clip_duration_ms)
    count = len(cleaned)
    results: list[TextOverlayOperation] = []

    roles = [_classify_sequence_line(line, idx, count) for idx, line in enumerate(cleaned)]
    upper_indices = [
        idx for idx, r in enumerate(roles) if not (bottom_series_tag and stacked_overlap and r == "series_tag")
    ]
    upper_count = max(1, len(upper_indices))

    # Place upper stack cleanly in upper-center inside safe area (Y ~ 0.145 to 0.268 for 4 lines), avoiding athlete zone
    top_y = 0.145
    max_span_y = 0.245
    step_y = min(0.041, max_span_y / max(1, upper_count - 1)) if upper_count > 1 else 0.0

    upper_slot = 0
    for idx, (line, role) in enumerate(zip(cleaned, roles, strict=True)):
        font_size, font_family, color, letter_sp, italic, box_op = _role_styling(preset, role)

        if stacked_overlap:
            item_start = min(start_ms + idx * stagger_ms, max(0, safe_clip_ms - 400))
            seq_end = min(safe_clip_ms, start_ms + hold_duration_ms)
            item_end = max(item_start + 350, seq_end)
            item_end = min(item_end, safe_clip_ms)
            if item_end <= item_start:
                item_start = max(0, safe_clip_ms - 400)
                item_end = safe_clip_ms
            if bottom_series_tag and role == "series_tag":
                anchor_y = 0.80
            else:
                anchor_y = round(min(0.42, top_y + upper_slot * step_y), 4)
                upper_slot += 1
        else:
            slot = max(400, min(hold_duration_ms, (safe_clip_ms - start_ms) // max(1, count)))
            item_start = min(start_ms + idx * slot, max(0, safe_clip_ms - 350))
            item_end = min(safe_clip_ms, item_start + slot)
            if item_end <= item_start:
                item_start = max(0, safe_clip_ms - 350)
                item_end = safe_clip_ms
            anchor_y = 0.16

        results.append(
            TextOverlayOperation(
                operation_id=new_text_layer_id(),
                timeline_start_ms=item_start,
                timeline_end_ms=item_end,
                text=line[:140],
                template=TextTemplate.TOP_HEADLINE,
                verified_by_user=True,
                font_family=font_family,
                font_size=font_size,
                text_color=color,
                stroke_color=preset.stroke_color,
                stroke_width=preset.stroke_width,
                shadow_color=preset.shadow_color,
                shadow_offset=preset.shadow_offset,
                box_color=preset.box_color,
                box_opacity=box_op,
                anchor_x=0.50,
                anchor_y=anchor_y,
                animation=preset.enter_animation,
                enabled=True,
                bold=preset.bold,
                italic=italic,
                alignment=preset.alignment,
                letter_spacing=letter_sp,
                text_opacity=preset.text_opacity,
                exit_animation=preset.exit_animation,
                enter_duration_ms=preset.enter_duration_ms,
                exit_duration_ms=preset.exit_duration_ms,
                free_position=True,
                display_order=base_display_order + idx,
            )
        )
    return results


def build_viral_hook_overlays(
    hook_style_id: str,
    *,
    headline: str,
    subtitle: str = "",
    tournament: str = "",
    clip_duration_ms: int = 10_000,
    preset_id: str = "sports_broadcast",
    start_ms: int = 100,
    hold_duration_ms: int = 2_600,
    base_display_order: int = 0,
) -> list[TextOverlayOperation]:
    """Create a punchy 2.6s Frame-1 visual hook so consecutive Shorts never share an identical opening.

    Anchored cleanly in the upper safe zone (`Y = 14%..23%`) to keep the action court clear and
    stay 100% separate from the bottom-safe-zone Rally Hit Counter (`Y = 68%`).
    """
    preset = get_text_preset(preset_id)
    safe_clip_ms = max(1_000, clip_duration_ms)
    clamped_start = min(max(0, start_ms), max(0, safe_clip_ms - 400))
    clamped_end = min(safe_clip_ms, max(clamped_start + 500, clamped_start + hold_duration_ms))

    style_key = hook_style_id.strip().lower()
    if style_key == "matchup_classic":
        lines = [part for part in (tournament, headline, subtitle) if part and part.strip()]
        return build_text_sequence(
            lines or [headline or "HIGHLIGHT"],
            clip_duration_ms=safe_clip_ms,
            preset_id=preset_id,
            start_ms=clamped_start,
            stagger_ms=220,
            hold_duration_ms=min(2_800, hold_duration_ms + 200),
            stacked_overlap=True,
            base_display_order=base_display_order,
        )

    palette = {
        "shot_count_hook": ("#FACC15", "#FFFFFF", TextAnimation.POP),
        "climax_hook": ("#EF4444", "#FACC15", TextAnimation.SCALE),
        "speed_hook": ("#38BDF8", "#FFFFFF", TextAnimation.SLIDE),
    }
    head_color, sub_color, enter_anim = palette.get(
        style_key,
        (preset.accent_color, preset.text_color, preset.enter_animation),
    )

    layers: list[TextOverlayOperation] = []
    order = base_display_order
    if tournament.strip():
        layers.append(
            TextOverlayOperation(
                operation_id=new_text_layer_id(),
                timeline_start_ms=clamped_start,
                timeline_end_ms=clamped_end,
                text=tournament.strip()[:100],
                template=TextTemplate.TOP_HEADLINE,
                verified_by_user=True,
                font_family=preset.secondary_font_family,
                font_size=max(28, round(preset.base_font_size * 0.54)),
                text_color=preset.muted_color,
                stroke_color=preset.stroke_color,
                stroke_width=preset.stroke_width,
                shadow_color=preset.shadow_color,
                shadow_offset=preset.shadow_offset,
                box_color=preset.box_color,
                box_opacity=0.0,
                anchor_x=0.50,
                anchor_y=0.115,
                animation=TextAnimation.FADE,
                enabled=True,
                bold=True,
                italic=False,
                alignment=TextAlignment.CENTER,
                letter_spacing=3.0,
                text_opacity=0.95,
                exit_animation=TextAnimation.FADE,
                enter_duration_ms=200,
                exit_duration_ms=220,
                free_position=True,
                display_order=order,
            )
        )
        order += 1

    layers.append(
        TextOverlayOperation(
            operation_id=new_text_layer_id(),
            timeline_start_ms=clamped_start,
            timeline_end_ms=clamped_end,
            text=(headline.strip() or "INCREDIBLE RALLY 🔥")[:100],
            template=TextTemplate.TOP_HEADLINE,
            verified_by_user=True,
            font_family=preset.font_family,
            font_size=min(96, max(52, round(preset.base_font_size * 1.15))),
            text_color=head_color,
            stroke_color=preset.stroke_color,
            stroke_width=max(3, preset.stroke_width),
            shadow_color=preset.shadow_color,
            shadow_offset=max(3, preset.shadow_offset),
            box_color=preset.box_color,
            box_opacity=0.0,
            anchor_x=0.50,
            anchor_y=0.165 if tournament.strip() else 0.145,
            animation=enter_anim,
            enabled=True,
            bold=True,
            italic=False,
            alignment=TextAlignment.CENTER,
            letter_spacing=2.5,
            text_opacity=1.0,
            exit_animation=TextAnimation.FADE,
            enter_duration_ms=240,
            exit_duration_ms=220,
            free_position=True,
            display_order=order,
        )
    )
    order += 1

    if subtitle.strip():
        sub_start = min(clamped_start + 180, max(clamped_start, clamped_end - 400))
        layers.append(
            TextOverlayOperation(
                operation_id=new_text_layer_id(),
                timeline_start_ms=sub_start,
                timeline_end_ms=clamped_end,
                text=subtitle.strip()[:120],
                template=TextTemplate.TOP_HEADLINE,
                verified_by_user=True,
                font_family=preset.secondary_font_family,
                font_size=max(32, round(preset.base_font_size * 0.68)),
                text_color=sub_color,
                stroke_color=preset.stroke_color,
                stroke_width=preset.stroke_width,
                shadow_color=preset.shadow_color,
                shadow_offset=preset.shadow_offset,
                box_color=preset.box_color,
                box_opacity=0.0,
                anchor_x=0.50,
                anchor_y=0.220 if tournament.strip() else 0.200,
                animation=TextAnimation.SLIDE,
                enabled=True,
                bold=True,
                italic=False,
                alignment=TextAlignment.CENTER,
                letter_spacing=1.5,
                text_opacity=0.98,
                exit_animation=TextAnimation.FADE,
                enter_duration_ms=220,
                exit_duration_ms=220,
                free_position=True,
                display_order=order,
            )
        )

    return layers


def apply_preset_to_layers(
    layers: Sequence[TextOverlayOperation],
    preset_id: str,
) -> list[TextOverlayOperation]:
    """Restyle all existing text layers cleanly with a layout preset while preserving text, timing & position."""
    preset = get_text_preset(preset_id)
    count = len(layers)
    updated: list[TextOverlayOperation] = []
    for idx, layer in enumerate(layers):
        role = _classify_sequence_line(layer.text, idx, count)
        font_size, font_family, color, letter_sp, italic, box_op = _role_styling(preset, role)
        updated.append(
            replace(
                layer,
                font_family=font_family,
                font_size=font_size,
                text_color=color,
                stroke_color=preset.stroke_color,
                stroke_width=preset.stroke_width,
                shadow_color=preset.shadow_color,
                shadow_offset=preset.shadow_offset,
                box_color=preset.box_color,
                box_opacity=box_op,
                text_opacity=preset.text_opacity,
                bold=preset.bold,
                italic=italic,
                letter_spacing=letter_sp,
                alignment=preset.alignment,
                animation=preset.enter_animation,
                exit_animation=preset.exit_animation,
                enter_duration_ms=preset.enter_duration_ms,
                exit_duration_ms=preset.exit_duration_ms,
                free_position=True,
            )
        )
    return updated


def copy_style_between_layers(
    source_layers: Sequence[TextOverlayOperation],
    target_layers: Sequence[TextOverlayOperation],
    *,
    include_position: bool = True,
) -> list[TextOverlayOperation]:
    """Copy typography, color, outline, shadow, background, and animations from source to target layers.

    Preserves each target layer's text content, timing, enabled state, display order, and source_reference.
    """
    if not source_layers or not target_layers:
        return list(target_layers)
    updated: list[TextOverlayOperation] = []
    for idx, tgt in enumerate(target_layers):
        src = source_layers[idx] if idx < len(source_layers) else source_layers[-1]
        kwargs: dict[str, object] = {
            "font_family": src.font_family,
            "font_size": src.font_size,
            "bold": src.bold,
            "italic": src.italic,
            "alignment": src.alignment,
            "letter_spacing": src.letter_spacing,
            "text_color": src.text_color,
            "text_opacity": src.text_opacity,
            "stroke_color": src.stroke_color,
            "stroke_width": src.stroke_width,
            "shadow_color": src.shadow_color,
            "shadow_offset": src.shadow_offset,
            "box_color": src.box_color,
            "box_opacity": src.box_opacity,
            "animation": src.animation,
            "exit_animation": src.exit_animation,
            "enter_duration_ms": src.enter_duration_ms,
            "exit_duration_ms": src.exit_duration_ms,
            "free_position": True,
        }
        if include_position:
            kwargs["anchor_x"] = src.anchor_x
            kwargs["anchor_y"] = src.anchor_y
        updated.append(replace(tgt, **kwargs))
    return updated


def clone_layers_for_clip(
    source_layers: Sequence[TextOverlayOperation],
    *,
    target_source_reference: str | None,
    target_duration_ms: int,
) -> list[TextOverlayOperation]:
    """Clone styled text layers onto another clip with fresh IDs and clamped duration."""
    safe_dur = max(500, target_duration_ms)
    cloned: list[TextOverlayOperation] = []
    for order_idx, layer in enumerate(source_layers):
        st = min(layer.timeline_start_ms, max(0, safe_dur - 300))
        en = max(st + 200, min(layer.timeline_end_ms, safe_dur))
        cloned.append(
            replace(
                layer,
                operation_id=new_text_layer_id(),
                timeline_start_ms=st,
                timeline_end_ms=en,
                source_reference=target_source_reference,
                display_order=order_idx,
                free_position=True,
            )
        )
    return cloned


def _classify_sequence_line(text: str, index: int, total: int) -> str:
    upper = text.strip().upper()
    if upper in {"VS", "V.S.", "VS."}:
        return "connector"
    if "EP." in upper or "EPISODE" in upper or (total >= 4 and index == total - 1):
        return "series_tag"
    if index == 0 and total >= 3:
        return "kicker"
    if any(tok in upper for tok in ("SET ", "GAME ", "Q1", "Q2", "Q3", "Q4", "HALF", "ROUND", "–", "-")):
        if any(ch.isdigit() for ch in upper):
            return "score"
    return "headline"


def _role_styling(
    preset: TextLayoutPreset,
    role: str,
) -> tuple[int, str, str, float, bool, float]:
    """Return (font_size, font_family, text_color, letter_spacing, italic, box_opacity)."""
    base = preset.base_font_size
    if role == "kicker":
        return (
            max(24, round(base * 0.68)),
            preset.secondary_font_family,
            preset.accent_color,
            min(12.0, preset.letter_spacing + 3.0),
            False,
            preset.box_opacity * 0.85,
        )
    if role == "connector":
        return (
            max(22, round(base * 0.56)),
            preset.secondary_font_family,
            preset.accent_color,
            min(10.0, preset.letter_spacing + 2.0),
            True,
            0.0 if preset.box_opacity < 0.5 else preset.box_opacity * 0.6,
        )
    if role == "score":
        return (
            max(26, round(base * 0.72)),
            preset.secondary_font_family,
            preset.muted_color,
            preset.letter_spacing + 1.0,
            False,
            min(0.85, max(preset.box_opacity, 0.55) if preset.box_opacity > 0.0 else 0.0),
        )
    if role == "series_tag":
        return (
            max(24, round(base * 0.62)),
            preset.secondary_font_family,
            preset.accent_color,
            min(12.0, preset.letter_spacing + 2.5),
            False,
            preset.box_opacity * 0.8,
        )
    # headline (e.g., player/team names or main title)
    return (
        min(120, max(28, base)),
        preset.font_family,
        preset.text_color,
        preset.letter_spacing,
        preset.italic,
        preset.box_opacity,
    )
