"""Telemetry-driven Shorts visual hooks & curiosity-first YouTube title/metadata generator.

Grounds every title and hook strictly in measured rally telemetry (detected shuttle hits,
rally duration, rapid-fire burst cadence, peak impact) and verified/provided player names
so consecutive Shorts never repeat generic `EP. 04` titles or identical opening frames.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from sports_shorts.rally_hud.models import RallyHitMetadata

HOOK_STYLE_ORDER: tuple[str, ...] = (
    "shot_count_hook",
    "climax_hook",
    "speed_hook",
    "matchup_classic",
)

_VS_SPLIT_RE = re.compile(r"\s+(?:vs\.?|v\.?)\s+", re.IGNORECASE)
_COUNTRY_SEED_RE = re.compile(
    r"(?:\s*\([A-Z]{2,3}\)|\s*\[[0-9]+\]|\s+\b(?:DEN|CHN|JPN|INA|MAS|KOR|IND|THA|TPE|FRA|ESP|ENG|GER|USA|SGP|HKG|CAN|NED|AUS|VIE)\b|\s+\b(?:MS|WS|MD|WD|XD|SF|QF|R16|R32|F)\b|\s+\b[1-8]\b)+",
    re.IGNORECASE,
)
_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)\s*$")
_YEAR_RE = re.compile(r"(19|20)\d{2}")
_NON_ALNUM_SPACE_RE = re.compile(r"[^a-zA-Z0-9\s\-&']")


@dataclass(frozen=True, slots=True)
class MatchupContext:
    """Parsed player names & tournament context from overlays, participants, or filename."""

    player_a: str
    player_b: str
    tournament: str
    matchup_display: str
    matchup_key: str


@dataclass(frozen=True, slots=True)
class RallyTelemetry:
    """Objective acoustic/timing features measured from detected rally hits."""

    total_hits: int
    duration_s: float
    hits_per_second: float
    fastest_burst_gap_s: float | None
    fastest_burst_hits: int
    peak_hit_number: int | None
    peak_hit_strength: float
    final_hit_strength: float
    rally_archetype: str


@dataclass(frozen=True, slots=True)
class YouTubeMetadataPack:
    """Ready-to-paste YouTube Shorts title, alternatives, description, hashtags, and hook card."""

    video_filename: str
    primary_title: str
    alternative_titles: tuple[str, ...]
    hook_style_id: str
    hook_headline: str
    hook_subtitle: str
    tournament: str
    matchup_display: str
    matchup_key: str
    description: str
    hashtags: tuple[str, ...]
    telemetry: RallyTelemetry

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_filename": self.video_filename,
            "primary_title": self.primary_title,
            "alternative_titles": list(self.alternative_titles),
            "hook_style_id": self.hook_style_id,
            "hook_headline": self.hook_headline,
            "hook_subtitle": self.hook_subtitle,
            "tournament": self.tournament,
            "matchup_display": self.matchup_display,
            "matchup_key": self.matchup_key,
            "description": self.description,
            "hashtags": list(self.hashtags),
            "telemetry": asdict(self.telemetry),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> YouTubeMetadataPack:
        raw_tel = data.get("telemetry") or {}
        tel = RallyTelemetry(
            total_hits=int(raw_tel.get("total_hits", 0)),
            duration_s=float(raw_tel.get("duration_s", 0.0)),
            hits_per_second=float(raw_tel.get("hits_per_second", 0.0)),
            fastest_burst_gap_s=(
                float(raw_tel["fastest_burst_gap_s"])
                if raw_tel.get("fastest_burst_gap_s") is not None
                else None
            ),
            fastest_burst_hits=int(raw_tel.get("fastest_burst_hits", 0)),
            peak_hit_number=(
                int(raw_tel["peak_hit_number"])
                if raw_tel.get("peak_hit_number") is not None
                else None
            ),
            peak_hit_strength=float(raw_tel.get("peak_hit_strength", 0.0)),
            final_hit_strength=float(raw_tel.get("final_hit_strength", 0.0)),
            rally_archetype=str(raw_tel.get("rally_archetype", "intense_exchange")),
        )
        return cls(
            video_filename=str(data.get("video_filename", "")),
            primary_title=str(data.get("primary_title", "")),
            alternative_titles=tuple(str(t) for t in (data.get("alternative_titles") or ())),
            hook_style_id=str(data.get("hook_style_id", "shot_count_hook")),
            hook_headline=str(data.get("hook_headline", "")),
            hook_subtitle=str(data.get("hook_subtitle", "")),
            tournament=str(data.get("tournament", "")),
            matchup_display=str(data.get("matchup_display", "")),
            matchup_key=str(data.get("matchup_key", "")),
            description=str(data.get("description", "")),
            hashtags=tuple(str(h) for h in (data.get("hashtags") or ())),
            telemetry=tel,
        )

    def format_text(self) -> str:
        tel = self.telemetry
        lines = [
            f"=== YouTube Shorts Metadata Pack: {self.video_filename} ===",
            "",
            "RECOMMENDED TITLE (<= 100 chars, curiosity + search-friendly):",
            f"  {self.primary_title}",
            "",
            "ALTERNATIVE TITLES:",
        ]
        for idx, alt in enumerate(self.alternative_titles, start=1):
            lines.append(f"  {idx}. {alt}")
        lines.extend(
            [
                "",
                f"FRAME-1 VISUAL HOOK ({self.hook_style_id}):",
                f"  Headline: {self.hook_headline}",
            ]
        )
        if self.hook_subtitle:
            lines.append(f"  Subtitle: {self.hook_subtitle}")
        lines.extend(
            [
                "",
                "DESCRIPTION:",
                self.description,
                "",
                "HASHTAGS:",
                "  " + " ".join(self.hashtags),
                "",
                "MEASURED RALLY TELEMETRY:",
                f"  Hits: {tel.total_hits} | Duration: {tel.duration_s:.1f}s | Pace: {tel.hits_per_second:.2f} hits/s | Archetype: {tel.rally_archetype}",
            ]
        )
        if tel.fastest_burst_gap_s is not None:
            lines.append(
                f"  Fastest Exchange: {tel.fastest_burst_gap_s:.2f}s avg gap ({tel.fastest_burst_hits}-shot streak)"
            )
        if tel.peak_hit_number is not None:
            lines.append(f"  Peak Impact Shot: Hit #{tel.peak_hit_number} (strength {tel.peak_hit_strength:.2f})")
        return "\n".join(lines) + "\n"

    def save_sidecars(self, output_video_path: Path) -> tuple[Path, Path]:
        """Atomically save `<stem>.youtube.txt` and `<stem>.youtube.json` next to the exported MP4."""
        parent = output_video_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        txt_path = parent / f"{output_video_path.stem}.youtube.txt"
        json_path = parent / f"{output_video_path.stem}.youtube.json"
        _atomic_write_text(txt_path, self.format_text())
        _atomic_write_text(json_path, json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return txt_path, json_path

    @classmethod
    def load_for_video(cls, output_video_path: Path) -> YouTubeMetadataPack | None:
        json_path = output_video_path.parent / f"{output_video_path.stem}.youtube.json"
        if not json_path.is_file():
            return None
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return cls.from_dict(raw)
        except (OSError, ValueError, TypeError):
            return None
        return None


def _atomic_write_text(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".ytmeta_", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _clean_player_name(raw: str) -> str:
    text = _COPY_SUFFIX_RE.sub("", raw or "").strip()
    text = _COUNTRY_SEED_RE.sub(" ", text)
    text = _NON_ALNUM_SPACE_RE.sub(" ", text)
    tokens = [tok for tok in text.split() if tok]
    # Keep up to 4 words for clean player name
    return " ".join(tokens[:4]).strip()


def _normalize_matchup_key(player_a: str, player_b: str, fallback: str) -> str:
    if player_a and player_b:
        pair = sorted((player_a.lower().strip(), player_b.lower().strip()))
        return f"{pair[0]} vs {pair[1]}"
    if player_a:
        return player_a.lower().strip()
    cleaned = re.sub(r"[^a-z0-9]+", "_", fallback.lower()).strip("_")
    return cleaned or "rally"


def parse_matchup_context(
    source_display_name: str = "",
    *,
    text_overlay_lines: Sequence[str] = (),
    participants: Sequence[str] = (),
) -> MatchupContext:
    """Extract clean player names and tournament label without ever inventing identities."""
    player_a = ""
    player_b = ""
    tournament = ""

    # 1. Explicit saved match participants (highest trust)
    valid_parts = [_clean_player_name(p) for p in participants if _clean_player_name(p)]
    if len(valid_parts) >= 2:
        player_a, player_b = valid_parts[0], valid_parts[1]

    # 2. Text overlay lines (e.g. ["Kumamoto Masters Japan 2023", "Viktor Axelsen (DEN)", "VS", "Shi Yu Qi (CHN)"])
    cleaned_overlays = [line.strip() for line in text_overlay_lines if line and line.strip()]
    if cleaned_overlays:
        for idx, line in enumerate(cleaned_overlays):
            if line.upper() in {"VS", "VS.", "V.S."}:
                if not player_a and idx > 0:
                    player_a = _clean_player_name(cleaned_overlays[idx - 1])
                if not player_b and idx + 1 < len(cleaned_overlays):
                    player_b = _clean_player_name(cleaned_overlays[idx + 1])
                if not tournament and idx >= 2:
                    tournament = cleaned_overlays[0].strip()
                break
            elif _VS_SPLIT_RE.search(line) and (not player_a or not player_b):
                left, right = _VS_SPLIT_RE.split(line, maxsplit=1)
                player_a = player_a or _clean_player_name(left)
                player_b = player_b or _clean_player_name(right)

    # 3. Fallback: parse source filename (e.g. "Kumamoto Masters Japan 2023 Viktor Axelsen DEN 1 vs. Shi Yu Qi CHN 4 F (1).mp4")
    stem = Path(source_display_name).stem if source_display_name else ""
    stem_clean = _COPY_SUFFIX_RE.sub("", stem).replace("_", " ").strip()
    if stem_clean and (not player_a or not player_b):
        if _VS_SPLIT_RE.search(stem_clean):
            left_raw, right_raw = _VS_SPLIT_RE.split(stem_clean, maxsplit=1)
            # Split optional tournament prefix ending at a 4-digit year or delimiter (`-`, `|`)
            year_match = None
            for m in _YEAR_RE.finditer(left_raw):
                year_match = m
            if year_match is not None and year_match.end() < len(left_raw) - 2:
                cand_tourney = left_raw[: year_match.end()].strip(" -|_")
                cand_left_player = left_raw[year_match.end() :].strip(" -|_")
                if cand_left_player:
                    tournament = tournament or cand_tourney
                    left_raw = cand_left_player
            elif " - " in left_raw:
                t_part, p_part = left_raw.rsplit(" - ", 1)
                tournament = tournament or t_part.strip()
                left_raw = p_part.strip()
            player_a = player_a or _clean_player_name(left_raw)
            player_b = player_b or _clean_player_name(right_raw)

    matchup_display = f"{player_a} vs {player_b}" if (player_a and player_b) else (player_a or "")
    matchup_key = _normalize_matchup_key(player_a, player_b, stem_clean or "rally")
    return MatchupContext(
        player_a=player_a,
        player_b=player_b,
        tournament=tournament,
        matchup_display=matchup_display,
        matchup_key=matchup_key,
    )


def extract_rally_telemetry(
    metadata: RallyHitMetadata,
    *,
    hit_strengths: Sequence[float] = (),
) -> RallyTelemetry:
    """Measure real rally intensity features from detected hit timestamps and strengths."""
    hits = metadata.hit_timestamps
    total = len(hits)
    dur_s = round(max(0.1, float(metadata.duration)), 2)
    pace = round(total / max(0.5, dur_s), 2)

    gaps = [round(hits[i + 1] - hits[i], 3) for i in range(max(0, total - 1))]
    fastest_gap: float | None = None
    fastest_streak = 1 if total >= 1 else 0
    if gaps:
        # Longest streak of consecutive hits with gap <= 0.55s
        cur_streak = 1
        for g in gaps:
            if g <= 0.55:
                cur_streak += 1
                fastest_streak = max(fastest_streak, cur_streak)
            else:
                cur_streak = 1
        # Fastest 3-interval (4-shot) average gap, or single fastest gap for shorter rallies
        if len(gaps) >= 3:
            fastest_gap = round(min(sum(gaps[i : i + 3]) / 3.0 for i in range(len(gaps) - 2)), 2)
        else:
            fastest_gap = round(min(gaps), 2)

    strengths = [float(s) for s in hit_strengths[:total]]
    peak_hit_num: int | None = None
    peak_str = 0.0
    final_str = 0.0
    if strengths:
        peak_idx = max(range(len(strengths)), key=lambda i: strengths[i])
        peak_hit_num = peak_idx + 1
        peak_str = round(strengths[peak_idx], 3)
        final_str = round(strengths[-1], 3)
    elif total > 0:
        peak_hit_num = total

    if total >= 20 or dur_s >= 22.0:
        archetype = "marathon"
    elif fastest_streak >= 4 and fastest_gap is not None and fastest_gap <= 0.45:
        archetype = "lightning"
    elif total >= 5 and (final_str >= 0.60 or (peak_hit_num is not None and peak_hit_num >= total - 1 and peak_str >= 0.65)):
        archetype = "climax_smash"
    else:
        archetype = "intense_exchange"

    return RallyTelemetry(
        total_hits=total,
        duration_s=dur_s,
        hits_per_second=pace,
        fastest_burst_gap_s=fastest_gap,
        fastest_burst_hits=fastest_streak,
        peak_hit_number=peak_hit_num,
        peak_hit_strength=peak_str,
        final_hit_strength=final_str,
        rally_archetype=archetype,
    )


def _clamp_yt_title(title: str, limit: int = 100) -> str:
    cleaned = " ".join(title.split())
    if len(cleaned) <= limit:
        return cleaned
    # Try dropping secondary hashtag before truncating words
    if " #badminton" in cleaned:
        shorter = cleaned.replace(" #badminton", "")
        if len(shorter) <= limit:
            return shorter
    return cleaned[: limit - 1].rstrip(" |-:,") + "…"


def generate_youtube_metadata_pack(
    video_filename: str,
    metadata: RallyHitMetadata,
    *,
    hit_strengths: Sequence[float] = (),
    source_display_name: str = "",
    text_overlay_lines: Sequence[str] = (),
    participants: Sequence[str] = (),
    clip_index: int = 0,
    sport: str = "badminton",
    best_moment: str = "",
) -> YouTubeMetadataPack:
    """Build curiosity-driven YouTube titles & a distinct Frame-1 hook style for one Short."""
    ctx = parse_matchup_context(
        source_display_name,
        text_overlay_lines=text_overlay_lines,
        participants=participants,
    )
    tel = extract_rally_telemetry(metadata, hit_strengths=hit_strengths)

    # Rotate visual hook templates across multi-clip exports while prioritizing real telemetry fit
    preferred_order: list[str]
    if tel.rally_archetype == "lightning":
        preferred_order = ["speed_hook", "shot_count_hook", "climax_hook", "matchup_classic"]
    elif tel.rally_archetype == "climax_smash":
        preferred_order = ["climax_hook", "shot_count_hook", "speed_hook", "matchup_classic"]
    else:
        preferred_order = ["shot_count_hook", "climax_hook", "speed_hook", "matchup_classic"]
    hook_style = preferred_order[clip_index % len(preferred_order)]

    hits = tel.total_hits
    dur_int = max(1, int(round(tel.duration_s)))
    climax_num = tel.peak_hit_number or max(1, hits)
    matchup_tail = f" | {ctx.matchup_display}" if ctx.matchup_display else ""
    sport_cap = sport.strip().title() or "Badminton"
    sport_tag = f"#{re.sub(r'[^a-z0-9]', '', sport.lower()) or 'badminton'}"

    # Build 3 distinct curiosity-driven title candidates (no generic EP. 04 spam!)
    candidates: list[str] = []
    if hits >= 8:
        candidates.append(f"{hits}-Shot Rally in {dur_int}s! Who Breaks First?{matchup_tail} #shorts")
        candidates.append(f"Wait for Shot #{climax_num}... Insane {hits}-Hit Exchange{matchup_tail} {sport_tag} #shorts")
        if tel.fastest_burst_gap_s is not None and tel.fastest_burst_gap_s <= 0.50:
            candidates.append(
                f"{tel.fastest_burst_gap_s:.1f}s Reflex Exchange! {tel.fastest_burst_hits} Rapid Shots{matchup_tail} #shorts"
            )
        else:
            candidates.append(
                f"Non-Stop {dur_int}s {sport_cap} Battle ({hits} Hits!){matchup_tail} {sport_tag} #shorts"
            )
    else:
        candidates.append(f"Blink and You'll Miss This {dur_int}s Rally!{matchup_tail} {sport_tag} #shorts")
        candidates.append(f"Unbelievable {dur_int}s Finish!{matchup_tail} {sport_tag} #shorts")
        candidates.append(f"Pure {sport_cap} Reflexes in {dur_int} Seconds{matchup_tail} #shorts")

    # Rotate which candidate leads so batch exports from the same match get fresh title angles
    rotated = [candidates[(clip_index + i) % len(candidates)] for i in range(len(candidates))]

    # Week 3: When the creator supplies a specific Best Moment phrase (e.g. "Insane diving save"),
    # lead the primary title & Frame-1 hook directly with that concrete moment + player names for Search.
    cleaned_moment = " ".join(best_moment.strip().split())
    if cleaned_moment:
        punct = "" if cleaned_moment[-1] in {"!", "?", "."} else "!"
        hit_suffix = f" ({hits}-Shot Rally)" if hits >= 8 else ""
        moment_title = f"{cleaned_moment}{punct}{hit_suffix}{matchup_tail} #shorts"
        rotated = [moment_title, rotated[0], rotated[1]]

    clamped = [_clamp_yt_title(t) for t in rotated]

    # Visual Frame-1 hook headline matching the rotated style (or explicit Best Moment)
    if cleaned_moment:
        headline = cleaned_moment.upper()[:42]
    elif hook_style == "shot_count_hook":
        headline = f"{hits}-SHOT RALLY 🔥" if hits >= 5 else f"{dur_int}s NON-STOP RALLY 🔥"
    elif hook_style == "climax_hook":
        headline = f"WAIT FOR SHOT #{climax_num} 💥" if hits >= 5 else "WAIT FOR THE FINISH 💥"
    elif hook_style == "speed_hook":
        if tel.fastest_burst_gap_s is not None and tel.fastest_burst_gap_s <= 0.55:
            headline = f"{tel.fastest_burst_gap_s:.1f}s REFLEX BATTLE ⚡"
        else:
            headline = "LIGHTNING EXCHANGE ⚡"
    else:
        headline = ctx.matchup_display.upper() if ctx.matchup_display else f"{sport_cap.upper()} RALLY"

    subtitle = ctx.matchup_display if hook_style != "matchup_classic" else (ctx.tournament or f"{hits} HITS")

    hashtags_list = ["#shorts", sport_tag, "#sports"]
    if ctx.player_a:
        tag_a = "#" + re.sub(r"[^a-zA-Z0-9]", "", ctx.player_a)
        if len(tag_a) > 2:
            hashtags_list.append(tag_a)
    if ctx.player_b:
        tag_b = "#" + re.sub(r"[^a-zA-Z0-9]", "", ctx.player_b)
        if len(tag_b) > 2:
            hashtags_list.append(tag_b)
    hashtags = tuple(dict.fromkeys(hashtags_list))

    desc_parts: list[str] = []
    if hits >= 2:
        desc_parts.append(f"{hits} rapid shots packed into {tel.duration_s:.1f} seconds of non-stop {sport.lower()} action.")
    else:
        desc_parts.append(f"{tel.duration_s:.1f} seconds of high-intensity {sport.lower()} action.")
    if ctx.matchup_display:
        match_line = f"Matchup: {ctx.matchup_display}"
        if ctx.tournament:
            match_line += f" ({ctx.tournament})"
        desc_parts.append(match_line)
    desc_parts.append("Which shot was your favorite? Drop the hit number in the comments!")
    desc_parts.append(" ".join(hashtags))

    return YouTubeMetadataPack(
        video_filename=video_filename,
        primary_title=clamped[0],
        alternative_titles=tuple(clamped[1:]),
        hook_style_id=hook_style,
        hook_headline=headline,
        hook_subtitle=subtitle,
        tournament=ctx.tournament,
        matchup_display=ctx.matchup_display,
        matchup_key=ctx.matchup_key,
        description="\n".join(desc_parts),
        hashtags=hashtags,
        telemetry=tel,
    )
