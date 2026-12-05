"""Badminton player market intelligence & Core/Bridge/Wildcard rotation advisor for YouTube Shorts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True, slots=True)
class PlayerMarketProfile:
    """Market profile of a prominent badminton player or doubles pair."""

    name: str
    aliases: tuple[str, ...]
    country: str
    discipline: str  # "MS" | "WS" | "MD"
    tier_id: str     # "high_rpm" | "viral_volume" | "explosive_doubles" | "search_legend"
    tier_label: str
    primary_markets: str
    rpm_band: str    # "High" | "Medium-High" | "Volume"
    shorts_hook_strength: str


@dataclass(frozen=True, slots=True)
class MatchupMarketClassification:
    """Audience, RPM, and rotation-role classification for one exported Short's matchup."""

    matchup_key: str
    matchup_display: str
    slot_role: str          # "core" | "bridge" | "wildcard_test" | "original"
    rpm_tier: str
    target_markets: str
    matched_players: tuple[str, ...]
    strategy_note: str


@dataclass(frozen=True, slots=True)
class MatchupTestSuggestion:
    """Actionable next matchup recommendation to expand reach without shocking the algorithm."""

    role: str               # "Bridge" | "High-RPM Test" | "Doubles Reflex Test"
    matchup: str
    target_markets: str
    why: str


DEFAULT_CORE_ANCHOR_PLAYERS: tuple[str, ...] = (
    "viktor axelsen",
    "axelsen",
    "shi yu qi",
    "shi yuqi",
)

PLAYER_MARKET_CATALOG: tuple[PlayerMarketProfile, ...] = (
    # Tier A: High-RPM & Global Crossover
    PlayerMarketProfile(
        name="Viktor Axelsen",
        aliases=("viktor axelsen", "axelsen"),
        country="DEN",
        discipline="MS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="Europe (DK/UK/DE), China, Global",
        rpm_band="High",
        shorts_hook_strength="Global star + steep jump smashes & Mandarin crossover fanbase.",
    ),
    PlayerMarketProfile(
        name="Anders Antonsen",
        aliases=("anders antonsen", "antonsen"),
        country="DEN",
        discipline="MS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="Europe (DK/EU), Global",
        rpm_band="High",
        shorts_hook_strength="Expressive reactions & tactical net deception that hook casual scrollers.",
    ),
    PlayerMarketProfile(
        name="An Se Young",
        aliases=("an se young", "an seyoung"),
        country="KOR",
        discipline="WS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="South Korea, Japan, Global",
        rpm_band="High",
        shorts_hook_strength="World #1 iron defense; 35–50+ shot marathons push Hit Counter into red (>= 30).",
    ),
    PlayerMarketProfile(
        name="Akane Yamaguchi",
        aliases=("akane yamaguchi", "yamaguchi"),
        country="JPN",
        discipline="WS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="Japan, South Korea, Global",
        rpm_band="High",
        shorts_hook_strength="Blistering court coverage & impossible diving retrievals in long rallies.",
    ),
    PlayerMarketProfile(
        name="Christo Popov",
        aliases=("christo popov", "toma junior popov", "popov"),
        country="FRA",
        discipline="MS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="France, Europe, Global",
        rpm_band="High",
        shorts_hook_strength="2025–2026 European surge; flashy left-handed angles with underserved EU search.",
    ),
    PlayerMarketProfile(
        name="Alex Lanier",
        aliases=("alex lanier", "lanier"),
        country="FRA",
        discipline="MS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="France, Europe, Global",
        rpm_band="High",
        shorts_hook_strength="Explosive rising European prodigy attracting fresh Western badminton viewers.",
    ),
    PlayerMarketProfile(
        name="Kodai Naraoka",
        aliases=("kodai naraoka", "naraoka"),
        country="JPN",
        discipline="MS",
        tier_id="high_rpm",
        tier_label="High-RPM Crossover",
        primary_markets="Japan, Global",
        rpm_band="High",
        shorts_hook_strength="Marathon defensive battles ideal for 30+ hit counter clips.",
    ),
    # Tier B: Massive Viral Volume & Comment Engines
    PlayerMarketProfile(
        name="Jonatan Christie",
        aliases=("jonatan christie", "christie", "jojo"),
        country="INA",
        discipline="MS",
        tier_id="viral_volume",
        tier_label="Viral Volume Engine",
        primary_markets="Indonesia, SEA, Global",
        rpm_band="Volume",
        shorts_hook_strength="Massive Indonesian fanbase & dramatic high-emotion rallies driving comments.",
    ),
    PlayerMarketProfile(
        name="Anthony Sinisuka Ginting",
        aliases=("anthony sinisuka ginting", "anthony ginting", "ginting"),
        country="INA",
        discipline="MS",
        tier_id="viral_volume",
        tier_label="Viral Volume Engine",
        primary_markets="Indonesia, SEA, Global",
        rpm_band="Volume",
        shorts_hook_strength="Electric footwork & razor-sharp net tumbling that pops in Frame 1.",
    ),
    PlayerMarketProfile(
        name="Lee Zii Jia",
        aliases=("lee zii jia", "lzj"),
        country="MAS",
        discipline="MS",
        tier_id="viral_volume",
        tier_label="Viral Volume Engine",
        primary_markets="Malaysia, SEA, Global",
        rpm_band="Volume",
        shorts_hook_strength="Iconic backhand smashes & huge Malaysian highlight search volume.",
    ),
    PlayerMarketProfile(
        name="Lakshya Sen",
        aliases=("lakshya sen", "lakshya"),
        country="IND",
        discipline="MS",
        tier_id="viral_volume",
        tier_label="Viral Volume Engine",
        primary_markets="India, Global",
        rpm_band="Volume",
        shorts_hook_strength="Acrobatic behind-the-back saves & massive Indian mobile Shorts reach.",
    ),
    PlayerMarketProfile(
        name="P.V. Sindhu",
        aliases=("p.v. sindhu", "pv sindhu", "sindhu"),
        country="IND",
        discipline="WS",
        tier_id="viral_volume",
        tier_label="Viral Volume Engine",
        primary_markets="India, Global",
        rpm_band="Volume",
        shorts_hook_strength="India's biggest badminton household name with massive mainstream search demand.",
    ),
    # Tier C: Explosive Men's Doubles (Ultra-fast reflex loops)
    PlayerMarketProfile(
        name="Satwik Rankireddy / Chirag Shetty",
        aliases=("satwik", "rankireddy", "chirag", "shetty"),
        country="IND",
        discipline="MD",
        tier_id="explosive_doubles",
        tier_label="Explosive Doubles",
        primary_markets="India, SEA, Global",
        rpm_band="Volume",
        shorts_hook_strength="400+ km/h jump smashes & crowd-roaring net kills built for Smash SFX.",
    ),
    PlayerMarketProfile(
        name="Liang Wei Keng / Wang Chang",
        aliases=("liang wei keng", "liang weikeng", "wang chang"),
        country="CHN",
        discipline="MD",
        tier_id="explosive_doubles",
        tier_label="Explosive Doubles",
        primary_markets="China, Malaysia, Global",
        rpm_band="Medium-High",
        shorts_hook_strength="Chaotic unorthodox angles & diving counter-attacks with high replay rate.",
    ),
    PlayerMarketProfile(
        name="Kim Won Ho / Seo Seung Jae",
        aliases=("seo seung jae", "kim won ho", "kang min hyuk"),
        country="KOR",
        discipline="MD",
        tier_id="explosive_doubles",
        tier_label="Explosive Doubles",
        primary_markets="South Korea, Japan, Global",
        rpm_band="High",
        shorts_hook_strength="Unbreakable defensive walls surviving 5+ consecutive full-power smashes.",
    ),
    PlayerMarketProfile(
        name="Aaron Chia / Soh Wooi Yik",
        aliases=("aaron chia", "soh wooi yik"),
        country="MAS",
        discipline="MD",
        tier_id="explosive_doubles",
        tier_label="Explosive Doubles",
        primary_markets="Malaysia, SEA, Global",
        rpm_band="Volume",
        shorts_hook_strength="Relentless flat-drive exchanges with massive Malaysian engagement.",
    ),
    # Tier D: Current #1 Narrative & Evergreen Search Legends
    PlayerMarketProfile(
        name="Shi Yu Qi",
        aliases=("shi yu qi", "shi yuqi"),
        country="CHN",
        discipline="MS",
        tier_id="search_legend",
        tier_label="Current Top Contender",
        primary_markets="China, SEA, Global",
        rpm_band="Medium-High",
        shorts_hook_strength="Proven channel anchor; crisp attacking pace & deceptive late flicks.",
    ),
    PlayerMarketProfile(
        name="Kunlavut Vitidsarn",
        aliases=("kunlavut vitidsarn", "kunlavut", "vitidsarn"),
        country="THA",
        discipline="MS",
        tier_id="search_legend",
        tier_label="Current #1 Contender",
        primary_markets="Thailand, SEA, Global",
        rpm_band="Medium-High",
        shorts_hook_strength="Top-ranked tactical genius; high 2025–2026 tournament search momentum.",
    ),
    PlayerMarketProfile(
        name="Chen Yu Fei",
        aliases=("chen yu fei", "chen yufei"),
        country="CHN",
        discipline="WS",
        tier_id="search_legend",
        tier_label="Current Top Contender",
        primary_markets="China, Japan, South Korea",
        rpm_band="Medium-High",
        shorts_hook_strength="Clutch finals rallies against An Se Young & Akane Yamaguchi.",
    ),
    PlayerMarketProfile(
        name="Wang Zhi Yi",
        aliases=("wang zhi yi", "wang zhiyi"),
        country="CHN",
        discipline="WS",
        tier_id="search_legend",
        tier_label="Current Top Contender",
        primary_markets="China, SEA, Global",
        rpm_band="Medium-High",
        shorts_hook_strength="Consistent 2025–2026 Super 500–1000 finalist with sharp rallies.",
    ),
    PlayerMarketProfile(
        name="Lin Dan",
        aliases=("lin dan", "super dan"),
        country="CHN",
        discipline="MS",
        tier_id="search_legend",
        tier_label="Evergreen Search Legend",
        primary_markets="Global, China, Malaysia",
        rpm_band="Medium-High",
        shorts_hook_strength="Highest evergreen badminton YouTube search demand of all time.",
    ),
    PlayerMarketProfile(
        name="Lee Chong Wei",
        aliases=("lee chong wei", "lcw"),
        country="MAS",
        discipline="MS",
        tier_id="search_legend",
        tier_label="Evergreen Search Legend",
        primary_markets="Malaysia, Global, SEA",
        rpm_band="Medium-High",
        shorts_hook_strength="Iconic footwork & evergreen Lin Dan rivalry search traffic.",
    ),
    PlayerMarketProfile(
        name="Kento Momota",
        aliases=("kento momota", "momota"),
        country="JPN",
        discipline="MS",
        tier_id="search_legend",
        tier_label="Evergreen Search Legend",
        primary_markets="Japan, Global",
        rpm_band="High",
        shorts_hook_strength="Surgical net control with loyal high-RPM Japanese YouTube following.",
    ),
)

_CURATED_SUGGESTIONS: tuple[MatchupTestSuggestion, ...] = (
    MatchupTestSuggestion(
        role="Core Bridge",
        matchup="Shi Yu Qi vs Kunlavut Vitidsarn",
        target_markets="Thailand + China + Global Search",
        why="Keeps your proven anchor (Shi Yu Qi) while tapping current World #1 search spikes.",
    ),
    MatchupTestSuggestion(
        role="Core Bridge",
        matchup="Viktor Axelsen vs Jonatan Christie",
        target_markets="Indonesia + Europe (DK/EU)",
        why="Bridges your Axelsen audience into Indonesia's #1 comment-velocity fanbase.",
    ),
    MatchupTestSuggestion(
        role="Core Bridge",
        matchup="Viktor Axelsen vs Lee Zii Jia",
        target_markets="Malaysia + Europe (DK/EU)",
        why="Explosive jump/backhand smashes grab attention in Frame 1 + huge Malaysian fanbase.",
    ),
    MatchupTestSuggestion(
        role="High-RPM Test",
        matchup="An Se Young vs Akane Yamaguchi",
        target_markets="South Korea + Japan (High-RPM)",
        why="35–50+ shot marathons push your Hit Counter into red (>= 30) for higher-RPM markets.",
    ),
    MatchupTestSuggestion(
        role="Doubles Reflex Test",
        matchup="Satwik/Chirag vs Liang/Wang",
        target_markets="India + China + SEA",
        why="400+ km/h flat drives & diving saves maximize replay loops and Smash SFX punch.",
    ),
    MatchupTestSuggestion(
        role="High-RPM Test",
        matchup="Kim Won Ho / Seo Seung Jae (Men's Doubles)",
        target_markets="South Korea + Japan + Global",
        why="5-smash defensive walls create viral 'how did they save that?!' retention spikes.",
    ),
)


def classify_matchup_market(
    matchup_display: str,
    matchup_key: str = "",
    *,
    core_players: Sequence[str] = DEFAULT_CORE_ANCHOR_PLAYERS,
) -> MatchupMarketClassification:
    """Classify a Short's matchup into Core / Bridge / Wildcard Test + target RPM markets."""
    haystack = f"{matchup_display} {matchup_key}".lower()
    matched_profiles: list[PlayerMarketProfile] = []
    for prof in PLAYER_MARKET_CATALOG:
        if any(alias in haystack for alias in prof.aliases):
            matched_profiles.append(prof)

    matched_names = tuple(dict.fromkeys(p.name for p in matched_profiles))
    core_tokens = tuple(tok.lower().strip() for tok in core_players if tok.strip())

    # Count distinct matched core anchors (group aliases like 'axelsen'/'viktor axelsen' via canonical profile name)
    core_matched = 0
    non_core_matched = 0
    for prof in matched_profiles:
        is_core = any(alias in core_tokens or any(ct in alias for ct in core_tokens) for alias in prof.aliases)
        if is_core:
            core_matched += 1
        else:
            non_core_matched += 1

    if not matched_profiles:
        return MatchupMarketClassification(
            matchup_key=matchup_key or "rally",
            matchup_display=matchup_display,
            slot_role="original",
            rpm_tier="Custom / Original",
            target_markets="General Badminton",
            matched_players=(),
            strategy_note="Original or custom matchup — track 48h Stayed-to-Watch % vs your 70.2% baseline.",
        )

    if core_matched >= 2 and non_core_matched == 0:
        slot_role = "core"
        note = "Proven core matchup (target 3–4×/week); vary Frame-1 hook & moment title."
    elif core_matched >= 1 and non_core_matched >= 1:
        slot_role = "bridge"
        note = "Bridge test: keeps 1 familiar anchor player while introducing a new fanbase."
    elif core_matched == 1 and "vs" not in haystack:
        slot_role = "core"
        note = "Core anchor clip."
    else:
        slot_role = "wildcard_test"
        note = "Wildcard expansion test (1–2×/week): compare 48h Stayed % (>= 72%) & Avg % (>= 100%)."

    rpm_priority = {"High": 3, "Medium-High": 2, "Volume": 1}
    best_rpm = max((p.rpm_band for p in matched_profiles), key=lambda r: rpm_priority.get(r, 0))
    markets = ", ".join(dict.fromkeys(p.primary_markets for p in matched_profiles))[:80]

    return MatchupMarketClassification(
        matchup_key=matchup_key or "rally",
        matchup_display=matchup_display,
        slot_role=slot_role,
        rpm_tier=best_rpm,
        target_markets=markets,
        matched_players=matched_names,
        strategy_note=note,
    )


def suggest_next_matchups(
    queued_matchup_keys: Sequence[str],
    *,
    limit: int = 4,
) -> tuple[MatchupTestSuggestion, ...]:
    """Recommend the best next player matchups not yet covered in the current upload queue."""
    lower_keys = " | ".join(k.lower() for k in queued_matchup_keys)
    fresh: list[MatchupTestSuggestion] = []
    fallback: list[MatchupTestSuggestion] = []
    for sug in _CURATED_SUGGESTIONS:
        # Check if the non-anchor player(s) in this suggestion are already queued
        tokens = [t.strip().lower() for t in sug.matchup.replace(" vs ", "/").split("/") if t.strip()]
        non_anchor = [t for t in tokens if not any(c in t for c in ("axelsen", "shi yu"))]
        already_tested = bool(non_anchor) and all(tok.split()[-1] in lower_keys for tok in non_anchor)
        if already_tested:
            fallback.append(sug)
        else:
            fresh.append(sug)
    picked = (fresh + fallback)[: max(1, limit)]
    return tuple(picked)
