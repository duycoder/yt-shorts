"""Spaced YouTube Shorts upload scheduler & matchup/hook diversity planner.

Prevents batch-upload throttling (e.g., publishing 6 Shorts in 20 minutes) by assigning
1–2 spaced daily slots (>= 6–8 hours apart), interleaving different player matchups and
visual hook templates, and flagging repetitive-matchup streaks before you upload.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from sports_shorts.clips.player_market import (
    MatchupTestSuggestion,
    classify_matchup_market,
    suggest_next_matchups,
)


@dataclass(frozen=True, slots=True)
class PublishCandidateItem:
    """One exported Short waiting to be scheduled for YouTube Shorts publishing."""

    filename: str
    matchup_key: str
    matchup_display: str
    hook_style_id: str
    recommended_title: str
    duration_s: float
    total_hits: int
    hashtags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["hashtags"] = list(self.hashtags)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PublishCandidateItem:
        return cls(
            filename=str(data.get("filename", "")),
            matchup_key=str(data.get("matchup_key", "rally")),
            matchup_display=str(data.get("matchup_display", "")),
            hook_style_id=str(data.get("hook_style_id", "shot_count_hook")),
            recommended_title=str(data.get("recommended_title", "")),
            duration_s=float(data.get("duration_s", 0.0)),
            total_hits=int(data.get("total_hits", 0)),
            hashtags=tuple(str(h) for h in (data.get("hashtags") or ())),
        )


@dataclass(frozen=True, slots=True)
class ScheduledShortSlot:
    """One spaced upload slot in the generated YouTube Shorts publishing calendar."""

    slot_index: int
    day_number: int
    publish_at_local: str
    filename: str
    matchup_key: str
    matchup_display: str
    hook_style_id: str
    recommended_title: str
    duration_s: float
    total_hits: int
    hashtags: tuple[str, ...] = ()
    note: str = ""
    slot_role: str = ""
    rpm_tier: str = ""
    target_markets: str = ""


@dataclass(frozen=True, slots=True)
class PublishSchedulePlan:
    """Complete spaced publishing plan + diversity diagnostics + next player test suggestions."""

    slots: tuple[ScheduledShortSlot, ...]
    diversity_warnings: tuple[str, ...]
    max_per_day: int = 2
    daily_hours: tuple[int, ...] = (11, 19)
    next_matchup_suggestions: tuple[MatchupTestSuggestion, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_per_day": self.max_per_day,
            "daily_hours": list(self.daily_hours),
            "diversity_warnings": list(self.diversity_warnings),
            "slots": [
                {**asdict(slot), "hashtags": list(slot.hashtags)}
                for slot in self.slots
            ],
            "next_matchup_suggestions": [asdict(s) for s in self.next_matchup_suggestions],
        }

    def format_markdown(self) -> str:
        role_counts: dict[str, int] = {}
        for slot in self.slots:
            r = slot.slot_role or "original"
            role_counts[r] = role_counts.get(r, 0) + 1
        mix_summary = ", ".join(f"{k}: {v}" for k, v in role_counts.items()) if role_counts else "none"

        lines = [
            "# YouTube Shorts Upload Schedule & Player Market Plan",
            "",
            f"- **Pacing rule:** Max **{self.max_per_day} Short(s)/day** at local hour(s) "
            f"**{', '.join(f'{h:02d}:00' for h in self.daily_hours)}** (spaced to prevent feed cannibalization).",
            f"- **Total queued Shorts:** {len(self.slots)} ({mix_summary})",
            "- **48h Benchmark Targets:** Stayed to watch **>= 72%** (baseline 70.2%) · Avg % viewed **>= 100%** (baseline 97.8%).",
        ]
        if self.diversity_warnings:
            lines.append("")
            lines.append("## Diversity Warnings")
            for warn in self.diversity_warnings:
                lines.append(f"- ⚠️ {warn}")

        lines.extend(
            [
                "",
                "## Upload Queue",
                "",
                "| # | Publish Slot | File | Matchup | Role / RPM | Hook Style | Hits / Len | Recommended Title |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        for slot in self.slots:
            matchup = slot.matchup_display or slot.matchup_key
            role_tag = f"{slot.slot_role or 'custom'} ({slot.rpm_tier or 'General'})"
            safe_title = slot.recommended_title.replace("|", "\\|")
            lines.append(
                f"| {slot.slot_index} | `{slot.publish_at_local}` (Day {slot.day_number}) | `{slot.filename}` "
                f"| {matchup} | {role_tag} | `{slot.hook_style_id}` | {slot.total_hits} hits / {slot.duration_s:.1f}s | {safe_title} |"
            )

        if self.next_matchup_suggestions:
            lines.extend(
                [
                    "",
                    "## Next Recommended Player Tests (Week 4 Bridge & High-RPM Mix)",
                    "",
                    "| Role | Recommended Matchup | Target YouTube Markets | Why Test It |",
                    "|---|---|---|---|",
                ]
            )
            for sug in self.next_matchup_suggestions:
                lines.append(f"| **{sug.role}** | {sug.matchup} | {sug.target_markets} | {sug.why} |")

        lines.extend(["", "## Ready-to-Paste Copy Blocks", ""])
        for slot in self.slots:
            lines.append(f"### Slot {slot.slot_index} — `{slot.filename}` (`{slot.publish_at_local}`)")
            lines.append(f"- **Title:** {slot.recommended_title}")
            if slot.hashtags:
                lines.append(f"- **Hashtags:** {' '.join(slot.hashtags)}")
            if slot.target_markets:
                lines.append(f"- **Target Markets:** {slot.target_markets} ({slot.slot_role} · {slot.rpm_tier})")
            if slot.note:
                lines.append(f"- **Note:** {slot.note}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def format_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Slot",
                "Day",
                "Publish_At_Local",
                "Filename",
                "Matchup",
                "Slot_Role",
                "RPM_Tier",
                "Target_Markets",
                "Hook_Style",
                "Total_Hits",
                "Duration_Seconds",
                "Recommended_Title",
                "Hashtags",
                "Note",
            ]
        )
        for slot in self.slots:
            writer.writerow(
                [
                    slot.slot_index,
                    slot.day_number,
                    slot.publish_at_local,
                    slot.filename,
                    slot.matchup_display or slot.matchup_key,
                    slot.slot_role,
                    slot.rpm_tier,
                    slot.target_markets,
                    slot.hook_style_id,
                    slot.total_hits,
                    f"{slot.duration_s:.1f}",
                    slot.recommended_title,
                    " ".join(slot.hashtags),
                    slot.note,
                ]
            )
        return buf.getvalue()

    def save_to_directory(self, output_directory: Path) -> tuple[Path, Path, Path]:
        """Atomically save `publish_schedule.md`, `publish_schedule.csv`, and `publish_schedule.json`."""
        output_directory.mkdir(parents=True, exist_ok=True)
        md_path = output_directory / "publish_schedule.md"
        csv_path = output_directory / "publish_schedule.csv"
        json_path = output_directory / "publish_schedule.json"
        _atomic_write_text(md_path, self.format_markdown())
        # UTF-8 with BOM so Windows Excel opens emojis & Vietnamese text cleanly
        _atomic_write_text(csv_path, "\ufeff" + self.format_csv())
        _atomic_write_text(json_path, json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return md_path, csv_path, json_path


def _atomic_write_text(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".pubplan_", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _interleave_for_diversity(items: Sequence[PublishCandidateItem]) -> list[PublishCandidateItem]:
    """Greedily order clips to avoid back-to-back identical matchups and identical hook templates."""
    remaining = list(items)
    ordered: list[PublishCandidateItem] = []

    while remaining:
        if not ordered:
            # Start with the matchup that has the most queued clips so it spreads evenly across days
            counts: dict[str, int] = {}
            for it in remaining:
                counts[it.matchup_key] = counts.get(it.matchup_key, 0) + 1
            best_idx = max(range(len(remaining)), key=lambda i: (counts[remaining[i].matchup_key], -i))
            ordered.append(remaining.pop(best_idx))
            continue

        prev = ordered[-1]
        prev2 = ordered[-2] if len(ordered) >= 2 else None
        rem_counts: dict[str, int] = {}
        for it in remaining:
            rem_counts[it.matchup_key] = rem_counts.get(it.matchup_key, 0) + 1

        def score(idx: int) -> tuple[int, int, int, int]:
            cand = remaining[idx]
            diff_matchup = 1 if cand.matchup_key != prev.matchup_key else 0
            diff_hook = 1 if cand.hook_style_id != prev.hook_style_id else 0
            not_triple = 1 if (prev2 is None or cand.matchup_key != prev2.matchup_key) else 0
            return (diff_matchup, diff_hook, not_triple, rem_counts[cand.matchup_key])

        best_idx = max(range(len(remaining)), key=score)
        ordered.append(remaining.pop(best_idx))

    return ordered


def _generate_upload_timestamps(
    count: int,
    *,
    start_from: datetime | None = None,
    daily_hours: Sequence[int] = (11, 19),
    max_per_day: int = 2,
) -> list[tuple[int, datetime]]:
    """Produce spaced upload slots (max `max_per_day`, using sorted `daily_hours`)."""
    hours = sorted({max(0, min(23, int(h))) for h in daily_hours}) or [11, 19]
    active_hours = hours[: max(1, min(3, int(max_per_day)))]

    anchor = (start_from or datetime.now()).replace(minute=0, second=0, microsecond=0)
    earliest = anchor + timedelta(hours=1)
    first_day = earliest.date()

    slots: list[tuple[int, datetime]] = []
    day_offset = 0
    while len(slots) < count:
        cur_date = first_day + timedelta(days=day_offset)
        for hour in active_hours:
            candidate = datetime(cur_date.year, cur_date.month, cur_date.day, hour, 0)
            if candidate < earliest:
                continue
            slots.append((day_offset + 1, candidate))
            if len(slots) >= count:
                break
        day_offset += 1
    return slots


def build_publish_schedule(
    items: Sequence[PublishCandidateItem],
    *,
    start_from: datetime | None = None,
    max_per_day: int = 2,
    daily_hours: tuple[int, ...] | None = None,
) -> PublishSchedulePlan:
    """Interleave Shorts for variety and assign spaced YouTube Shorts upload slots."""
    clamped_max = max(1, min(3, int(max_per_day)))
    effective_hours = (
        daily_hours
        if daily_hours is not None
        else ((19,) if clamped_max == 1 else ((11, 19) if clamped_max == 2 else (9, 15, 21)))
    )
    ordered = _interleave_for_diversity(items)
    timestamps = _generate_upload_timestamps(
        len(ordered),
        start_from=start_from,
        daily_hours=effective_hours,
        max_per_day=clamped_max,
    )

    warnings: list[str] = []
    unique_matchups = {it.matchup_key for it in ordered if it.matchup_key}
    if len(ordered) >= 3 and len(unique_matchups) == 1:
        sample_name = ordered[0].matchup_display or ordered[0].matchup_key
        warnings.append(
            f"All {len(ordered)} queued Shorts feature the same matchup ({sample_name}). "
            "Mix in clips from 1–2 other players or matches between uploads so returning viewers don't think it's a repeat."
        )

    slots: list[ScheduledShortSlot] = []
    streak_matchup = ""
    streak_len = 0
    warned_streak = False
    for idx, (item, (day_num, dt)) in enumerate(zip(ordered, timestamps, strict=True), start=1):
        if item.matchup_key == streak_matchup:
            streak_len += 1
        else:
            streak_matchup = item.matchup_key
            streak_len = 1

        market_info = classify_matchup_market(item.matchup_display, item.matchup_key)
        note = market_info.strategy_note
        if streak_len > 2:
            note = "Consider swapping in a different player matchup before this slot."
            if not warned_streak and len(unique_matchups) > 1:
                warnings.append(
                    f"Slots contain {streak_len} consecutive uploads of '{item.matchup_display or item.matchup_key}'. "
                    "Add another match to keep consecutive Shorts distinct."
                )
                warned_streak = True

        slots.append(
            ScheduledShortSlot(
                slot_index=idx,
                day_number=day_num,
                publish_at_local=dt.strftime("%Y-%m-%d %H:%M"),
                filename=item.filename,
                matchup_key=item.matchup_key,
                matchup_display=item.matchup_display,
                hook_style_id=item.hook_style_id,
                recommended_title=item.recommended_title,
                duration_s=item.duration_s,
                total_hits=item.total_hits,
                hashtags=item.hashtags,
                note=note,
                slot_role=market_info.slot_role,
                rpm_tier=market_info.rpm_tier,
                target_markets=market_info.target_markets,
            )
        )

    next_suggestions = suggest_next_matchups([it.matchup_key for it in ordered], limit=4)
    return PublishSchedulePlan(
        slots=tuple(slots),
        diversity_warnings=tuple(dict.fromkeys(warnings)),
        max_per_day=clamped_max,
        daily_hours=tuple(sorted({max(0, min(23, int(h))) for h in effective_hours}) or (19,)),
        next_matchup_suggestions=next_suggestions,
    )


def merge_and_save_publish_schedule(
    output_directory: Path,
    new_items: Sequence[PublishCandidateItem],
    *,
    start_from: datetime | None = None,
    max_per_day: int = 2,
    daily_hours: tuple[int, ...] | None = None,
) -> tuple[PublishSchedulePlan, tuple[Path, Path, Path]]:
    """Merge new exported Shorts with any existing `publish_schedule.json` in `output_directory` and re-interleave."""
    existing_by_file: dict[str, PublishCandidateItem] = {}
    json_path = output_directory / "publish_schedule.json"
    if json_path.is_file():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            for slot_raw in raw.get("slots", ()):
                item = PublishCandidateItem.from_dict(slot_raw)
                if item.filename and (output_directory / item.filename).is_file():
                    existing_by_file[item.filename] = item
        except (OSError, ValueError, TypeError):
            pass

    for item in new_items:
        if item.filename:
            existing_by_file[item.filename] = item

    plan = build_publish_schedule(
        list(existing_by_file.values()),
        start_from=start_from,
        max_per_day=max_per_day,
        daily_hours=daily_hours,
    )
    saved_paths = plan.save_to_directory(output_directory)
    return plan, saved_paths
