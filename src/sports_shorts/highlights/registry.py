"""Extensible SportRegistry, HighlightMode catalog, and truthful capability assessment.

Implements a Badminton-first, Multi-sport by design local registry per
`specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` (§2, §4.1, §6.2, §9.1).

Unimplemented semantic detectors are truthfully declared `UNAVAILABLE` and NEVER
silently backed by generic motion/audio scoring.
"""

from __future__ import annotations

from typing import Any, Mapping

from sports_shorts.highlights.models import Sport
from sports_shorts.highlights.semantic_models import (
    ClipContextPolicy,
    DetectorCapability,
    EvaluationState,
    HighlightModeDescriptor,
    ModeAvailabilityStatus,
    ModeCapabilityAssessment,
    OptionChoice,
    OptionDependencyRule,
    OptionDescriptor,
    OptionType,
    RegisteredSportProfile,
    RuntimeReadiness,
    SubjectType,
)


class SportRegistry:
    """Local typed registry of sports, highlight modes, and runtime detector capabilities."""

    def __init__(self) -> None:
        self._capabilities: dict[str, DetectorCapability] = {}
        self._sports: dict[str, RegisteredSportProfile] = {}
        self._modes: dict[str, HighlightModeDescriptor] = {}

    def register_capability(self, capability: DetectorCapability) -> None:
        self._capabilities[capability.capability_id] = capability

    def get_capability(self, capability_id: str) -> DetectorCapability | None:
        return self._capabilities.get(capability_id)

    def list_capabilities(self) -> tuple[DetectorCapability, ...]:
        return tuple(self._capabilities.values())

    def register_sport(self, profile: RegisteredSportProfile) -> None:
        self._sports[profile.sport_id] = profile
        for mode in profile.modes:
            self._modes[mode.mode_id] = mode

    def get_sport(self, sport_id: str) -> RegisteredSportProfile | None:
        return self._sports.get(sport_id)

    def list_sports(self, *, include_test_only: bool = False) -> tuple[RegisteredSportProfile, ...]:
        return tuple(
            sport
            for sport in self._sports.values()
            if include_test_only or not sport.is_test_only
        )

    def get_mode(self, mode_id: str) -> HighlightModeDescriptor | None:
        return self._modes.get(mode_id)

    def list_modes(self, sport_id: str) -> tuple[HighlightModeDescriptor, ...]:
        sport = self._sports.get(sport_id)
        return sport.modes if sport is not None else ()

    def resolve_legacy_sport(self, sport_id: str) -> Sport:
        sport = self._sports.get(sport_id)
        if sport is not None and sport.legacy_sport is not None:
            return sport.legacy_sport
        try:
            return Sport(sport_id)
        except ValueError:
            return Sport.GENERAL

    def assess_mode(self, mode_id: str) -> ModeCapabilityAssessment:
        """Compute truthful capability status for a mode without hiding missing detectors."""
        mode = self._modes.get(mode_id)
        if mode is None:
            return ModeCapabilityAssessment(
                mode_id=mode_id,
                status=ModeAvailabilityStatus.UNAVAILABLE,
                automatic_analysis_enabled=False,
                manual_workflow_enabled=False,
                required_capabilities=(),
                optional_capabilities=(),
                missing_required_reasons=(f"Highlight mode '{mode_id}' is not registered in this version.",),
                optional_limitations=(),
                summary_text=f"Unsupported highlight mode '{mode_id}'.",
            )

        required_caps: list[DetectorCapability] = []
        missing_reasons: list[str] = []
        for cap_id in mode.required_capabilities:
            cap = self._capabilities.get(cap_id)
            if cap is None:
                missing_cap = DetectorCapability(
                    capability_id=cap_id,
                    implementation_version="unregistered",
                    supported_inputs=(),
                    runtime_readiness=RuntimeReadiness.UNAVAILABLE,
                    evaluation_state=EvaluationState.UNAVAILABLE,
                    failure_reason=f"Required capability '{cap_id}' is not registered.",
                )
                required_caps.append(missing_cap)
                missing_reasons.append(missing_cap.failure_reason)
            else:
                required_caps.append(cap)
                if cap.runtime_readiness is not RuntimeReadiness.READY or cap.evaluation_state is EvaluationState.UNAVAILABLE:
                    reason = cap.failure_reason or f"Required capability '{cap.capability_id}' is unavailable."
                    missing_reasons.append(reason)

        optional_caps: list[DetectorCapability] = []
        optional_limits: list[str] = []
        for cap_id in mode.optional_capabilities:
            cap = self._capabilities.get(cap_id)
            if cap is None:
                optional_limits.append(f"Optional capability '{cap_id}' is not installed.")
                continue
            optional_caps.append(cap)
            if not cap.is_automatic_ready and not cap.is_manual_ready:
                optional_limits.append(
                    cap.failure_reason or f"Optional capability '{cap.capability_id}' is unavailable."
                )

        manual_cap = self._capabilities.get("core.manual.review")
        manual_enabled = bool(
            mode.supports_manual_tagging
            and (manual_cap is None or manual_cap.runtime_readiness is RuntimeReadiness.READY)
        )

        if missing_reasons:
            status = ModeAvailabilityStatus.UNAVAILABLE
            auto_enabled = False
            summary = (
                f"Automatic detection unavailable ({len(missing_reasons)} missing capability). "
                + (
                    "Manual semantic tagging and review remain available."
                    if manual_enabled
                    else "Mode cannot run in this build."
                )
            )
        elif mode.is_manual_only or all(cap.evaluation_state is EvaluationState.MANUAL_ONLY for cap in required_caps):
            status = ModeAvailabilityStatus.MANUAL_ONLY
            auto_enabled = False
            summary = "Manual selection workflow: mark or tag moments directly for review and compilation."
        elif any(cap.evaluation_state is EvaluationState.HEURISTIC for cap in required_caps):
            status = ModeAvailabilityStatus.HEURISTIC
            auto_enabled = True
            summary = "Heuristic local analysis ready (motion/audio ranking aid, not semantic action recognition)."
        elif any(cap.evaluation_state is EvaluationState.IMPLEMENTED_NOT_YET_EVALUATED for cap in required_caps):
            status = ModeAvailabilityStatus.EXPERIMENTAL
            auto_enabled = True
            summary = "Experimental automatic detector ready (not yet evaluated on a held-out benchmark)."
        else:
            status = ModeAvailabilityStatus.AVAILABLE
            auto_enabled = True
            summary = "Evaluated automatic detector ready."

        return ModeCapabilityAssessment(
            mode_id=mode_id,
            status=status,
            automatic_analysis_enabled=auto_enabled,
            manual_workflow_enabled=manual_enabled,
            required_capabilities=tuple(required_caps),
            optional_capabilities=tuple(optional_caps),
            missing_required_reasons=tuple(missing_reasons),
            optional_limitations=tuple(optional_limits),
            summary_text=summary,
        )

    def validate_mode_options(
        self,
        mode_id: str,
        raw_options: Mapping[str, Any] | None,
    ) -> tuple[dict[str, Any], tuple[str, ...]]:
        """Validate mode-specific option values against the mode's data-only OptionDescriptors."""
        mode = self._modes.get(mode_id)
        if mode is None:
            return {}, (f"Highlight mode '{mode_id}' is not registered.",)
        provided = dict(raw_options or {})
        cleaned: dict[str, Any] = {}
        errors: list[str] = []
        known_keys = {opt.key for opt in mode.options}

        for unknown_key in sorted(set(provided.keys()) - known_keys):
            errors.append(f"Unsupported option '{unknown_key}' for mode '{mode.display_name}'.")

        for opt in mode.options:
            value = provided.get(opt.key, opt.default)
            err = opt.validate_value(value)
            if err:
                errors.append(err)
            else:
                cleaned[opt.key] = value
        return cleaned, tuple(errors)


def _builtin_capabilities() -> tuple[DetectorCapability, ...]:
    return (
        DetectorCapability(
            capability_id="core.heuristic.motion_audio",
            implementation_version="heuristic-ranking-v2",
            supported_inputs=("local_video", "audio_optional"),
            runtime_readiness=RuntimeReadiness.READY,
            evaluation_state=EvaluationState.HEURISTIC,
            dependencies=("ffmpeg",),
            limitations=(
                "Uses low-resolution frame motion, motion delta, scene cuts, and relative audio peaks only.",
                "Does not recognize sport-specific actions, rally boundaries, or player identities.",
            ),
        ),
        DetectorCapability(
            capability_id="core.manual.review",
            implementation_version="manual-semantic-v1",
            supported_inputs=("local_video", "user_tags"),
            runtime_readiness=RuntimeReadiness.READY,
            evaluation_state=EvaluationState.MANUAL_ONLY,
            limitations=("Requires human tagging or boundary confirmation; no automatic detection is claimed.",),
        ),
        # Badminton Rally Segmentation — IMPLEMENTED (Milestone 2), local audio-visual segmentation
        DetectorCapability(
            capability_id="badminton.rally.segmentation",
            implementation_version="badminton-rally-seg-v1",
            supported_inputs=("local_video", "badminton_singles", "badminton_doubles", "audio_optional"),
            runtime_readiness=RuntimeReadiness.READY,
            evaluation_state=EvaluationState.IMPLEMENTED_NOT_YET_EVALUATED,
            dependencies=("ffmpeg",),
            limitations=(
                "Uses local canonical static-court discovery, dual-half player motion, and acoustic shuttle-hit transients.",
                "Not yet evaluated on a multi-match held-out annotated benchmark; inspect uncertain/partial boundaries in preview.",
                "Heavy camera shake, rapid camera cuts, or missing audio can reduce rally start/end precision.",
            ),
        ),
        DetectorCapability(
            capability_id="badminton.player.identity_tracking",
            implementation_version="planned-milestone-2",
            supported_inputs=("local_video", "badminton_singles"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            limitations=(
                "Automatic player tracking across side swaps is not implemented yet.",
                "Use Participants & Manual Tagging to assign verified player identities today.",
            ),
            failure_reason="Badminton player tracking & identity association is not implemented yet (Milestone 2).",
        ),
        DetectorCapability(
            capability_id="badminton.action.smash",
            implementation_version="planned-milestone-3",
            supported_inputs=("local_video", "badminton_singles"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            limitations=(
                "Automatic smash recognition is scheduled for Milestone 3.",
                "Motion peaks are never relabelled as confirmed smashes.",
            ),
            failure_reason="Badminton smash action detector is not implemented yet (Milestone 3).",
        ),
        DetectorCapability(
            capability_id="badminton.action.defense",
            implementation_version="planned-milestone-4",
            supported_inputs=("local_video", "badminton_singles"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            limitations=(
                "Automatic defensive return and recovery recognition is scheduled for Milestone 4.",
                "Ordinary rallies without defensive evidence are never labelled as Defense.",
            ),
            failure_reason="Badminton defense recognition detector is not implemented yet (Milestone 4).",
        ),
        DetectorCapability(
            capability_id="badminton.replay.grouping",
            implementation_version="planned-milestone-2",
            supported_inputs=("local_video",),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            limitations=("Automatic broadcast replay detection is not yet implemented; manual replay group IDs are supported.",),
            failure_reason="Automatic broadcast replay grouping is not implemented yet.",
        ),
        # Future sport example capabilities — honestly UNAVAILABLE (not built for Badminton MVP)
        DetectorCapability(
            capability_id="football.action.goals",
            implementation_version="future",
            supported_inputs=("local_video", "football"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            failure_reason="Football goal semantic detector is not implemented yet.",
        ),
        DetectorCapability(
            capability_id="basketball.action.dunks",
            implementation_version="future",
            supported_inputs=("local_video", "basketball"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            failure_reason="Basketball dunk semantic detector is not implemented yet.",
        ),
        DetectorCapability(
            capability_id="tennis.action.winners",
            implementation_version="future",
            supported_inputs=("local_video", "tennis"),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            failure_reason="Tennis winner semantic detector is not implemented yet.",
        ),
    )


def _badminton_profile() -> RegisteredSportProfile:
    ordering_option = OptionDescriptor(
        key="clip_ordering",
        label="Clip ordering",
        localization_key="option.clip_ordering",
        option_type=OptionType.CHOICE,
        default="ranked",
        choices=(
            OptionChoice("ranked", "Best ranked first", "option.clip_ordering.ranked"),
            OptionChoice("chronological", "Match chronological order", "option.clip_ordering.chronological"),
        ),
        description="Order qualifying highlights by editorial rank or original match timestamp.",
    )
    dedup_replays_option = OptionDescriptor(
        key="deduplicate_replays",
        label="Exclude duplicate broadcast replays",
        localization_key="option.deduplicate_replays",
        option_type=OptionType.BOOLEAN,
        default=True,
        description="Keep at most one live instance per replay group when selecting highlights.",
    )
    return RegisteredSportProfile(
        sport_id="badminton",
        display_name="Badminton",
        localization_key="sport.badminton",
        supported_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
        context_unit_types=("badminton.context.rally", "badminton.context.point"),
        framing_policy_id="badminton",
        legacy_sport=Sport.BADMINTON,
        modes=(
            HighlightModeDescriptor(
                mode_id="badminton.general",
                sport_id="badminton",
                display_name="General Highlights (Heuristic)",
                localization_key="mode.badminton.general",
                description="Existing local motion/audio heuristic ranking aid for badminton footage.",
                qualifying_event_types=("badminton.event.heuristic",),
                context_segment_types=(),
                required_capabilities=("core.heuristic.motion_audio",),
                optional_capabilities=("badminton.rally.segmentation",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL,),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved",),
                default_participant_role="involved",
                options=(),
                ranking_policy_id="heuristic_v2",
                clip_context_policy=ClipContextPolicy(
                    policy_id="badminton_general_window",
                    context_priority="candidate_window",
                    default_pre_roll_ms=1_500,
                    default_post_roll_ms=2_500,
                    framing_recommendation="Use full-court fit when both sides are active, or smart track on clear focus.",
                ),
                is_heuristic_legacy=True,
            ),
            HighlightModeDescriptor(
                mode_id="badminton.smash",
                sport_id="badminton",
                display_name="Smash Highlights",
                localization_key="mode.badminton.smash",
                description="Action-focused smash highlights performed by the selected player or all players.",
                qualifying_event_types=("badminton.event.smash",),
                context_segment_types=("badminton.context.rally",),
                required_capabilities=("badminton.action.smash",),
                optional_capabilities=("badminton.player.identity_tracking", "badminton.rally.segmentation", "badminton.replay.grouping"),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("actor", "involved"),
                default_participant_role="actor",
                options=(
                    OptionDescriptor(
                        key="setup_context_ms",
                        label="Setup before smash (ms)",
                        localization_key="option.badminton.smash.setup_ms",
                        option_type=OptionType.INTEGER,
                        default=1_200,
                        min_value=0,
                        max_value=5_000,
                        step=200,
                        description="Keep setup motion before the smash contact.",
                    ),
                    OptionDescriptor(
                        key="outcome_context_ms",
                        label="Outcome after smash (ms)",
                        localization_key="option.badminton.smash.outcome_ms",
                        option_type=OptionType.INTEGER,
                        default=1_800,
                        min_value=200,
                        max_value=6_000,
                        step=200,
                        description="Keep shuttle landing or defensive return after smash contact.",
                    ),
                    dedup_replays_option,
                    ordering_option,
                ),
                ranking_policy_id="badminton_smash_v1",
                clip_context_policy=ClipContextPolicy(
                    policy_id="badminton_smash_context",
                    context_priority="setup_action_outcome",
                    default_pre_roll_ms=1_200,
                    default_post_roll_ms=1_800,
                    preserve_context_segment=False,
                    framing_recommendation="Preserve smash actor and shuttle trajectory across the court.",
                    editing_recommendation="Optional impact zoom or restrained slow motion via shared editing operations.",
                ),
            ),
            HighlightModeDescriptor(
                mode_id="badminton.rally",
                sport_id="badminton",
                display_name="Best Rallies",
                localization_key="mode.badminton.rally",
                description="Complete continuous rallies ranked for exchange quality without cutting mid-rally.",
                qualifying_event_types=("badminton.event.rally",),
                context_segment_types=("badminton.context.rally",),
                required_capabilities=("badminton.rally.segmentation",),
                optional_capabilities=("badminton.player.identity_tracking", "badminton.replay.grouping"),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved",),
                default_participant_role="involved",
                options=(
                    OptionDescriptor(
                        key="min_rally_duration_s",
                        label="Minimum rally duration (s)",
                        localization_key="option.badminton.rally.min_duration",
                        option_type=OptionType.INTEGER,
                        default=4,
                        min_value=1,
                        max_value=60,
                        step=1,
                        description="Filter out very short points when compiling best rallies.",
                    ),
                    OptionDescriptor(
                        key="include_partial_rallies",
                        label="Include explicitly marked partial rallies",
                        localization_key="option.badminton.rally.include_partial",
                        option_type=OptionType.BOOLEAN,
                        default=False,
                        description="Allow partial or camera-cut rallies with explicit partial completeness labels.",
                    ),
                    dedup_replays_option,
                    OptionDescriptor(
                        key="clip_ordering",
                        label="Clip ordering",
                        localization_key="option.clip_ordering",
                        option_type=OptionType.CHOICE,
                        default="chronological",
                        choices=(
                            OptionChoice("chronological", "Match chronological order", "option.clip_ordering.chronological"),
                            OptionChoice("ranked", "Best ranked first", "option.clip_ordering.ranked"),
                        ),
                        description="Preserve match chronological order by default, or sort highest-ranked rallies first.",
                    ),
                ),
                ranking_policy_id="badminton_rally_v1",
                clip_context_policy=ClipContextPolicy(
                    policy_id="badminton_full_rally",
                    context_priority="continuous_full_rally",
                    default_pre_roll_ms=500,
                    default_post_roll_ms=1_000,
                    preserve_context_segment=True,
                    allow_partial_context_excerpt=False,
                    framing_recommendation="Preserve both sides of the court; prefer fit-with-background over tight crop.",
                    editing_recommendation="Clean cuts between rallies; avoid speed effects that obscure rally flow.",
                ),
            ),
            HighlightModeDescriptor(
                mode_id="badminton.defense",
                sport_id="badminton",
                display_name="Defense Highlights",
                localization_key="mode.badminton.defense",
                description="Defensive returns, smash defenses, recoveries, and defense-to-attack transitions.",
                qualifying_event_types=("badminton.event.defense",),
                context_segment_types=("badminton.context.rally",),
                required_capabilities=("badminton.action.defense", "badminton.rally.segmentation"),
                optional_capabilities=("badminton.player.identity_tracking", "badminton.replay.grouping"),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("defender", "involved"),
                default_participant_role="defender",
                options=(
                    OptionDescriptor(
                        key="prefer_full_rally_context",
                        label="Prefer full rally context when available",
                        localization_key="option.badminton.defense.full_rally",
                        option_type=OptionType.BOOLEAN,
                        default=True,
                        description="Expand clip bounds to the enclosing rally when it explains the defensive sequence.",
                    ),
                    OptionDescriptor(
                        key="incoming_attack_lead_ms",
                        label="Incoming attack lead-in (ms)",
                        localization_key="option.badminton.defense.lead_ms",
                        option_type=OptionType.INTEGER,
                        default=1_800,
                        min_value=400,
                        max_value=6_000,
                        step=200,
                        description="Keep the opponent's incoming attack before the defensive return.",
                    ),
                    dedup_replays_option,
                    ordering_option,
                ),
                ranking_policy_id="badminton_defense_v1",
                clip_context_policy=ClipContextPolicy(
                    policy_id="badminton_defense_context",
                    context_priority="incoming_attack_defense_recovery",
                    default_pre_roll_ms=1_800,
                    default_post_roll_ms=2_200,
                    preserve_context_segment=True,
                    framing_recommendation="Keep both incoming attack and defender recovery visible.",
                    editing_recommendation="Selective emphasis on the key defensive return without cutting the incoming attack.",
                ),
            ),
            HighlightModeDescriptor(
                mode_id="badminton.manual",
                sport_id="badminton",
                display_name="Manual Selection",
                localization_key="mode.badminton.manual",
                description="Mark moments or tag badminton smash, rally, and defense events manually.",
                qualifying_event_types=("badminton.event.smash", "badminton.event.rally", "badminton.event.defense", "core.event.manual"),
                context_segment_types=("badminton.context.rally",),
                required_capabilities=("core.manual.review",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved", "actor", "defender"),
                default_participant_role="involved",
                options=(ordering_option,),
                ranking_policy_id="manual_v1",
                is_manual_only=True,
            ),
        ),
    )


def _general_profile() -> RegisteredSportProfile:
    return RegisteredSportProfile(
        sport_id="general",
        display_name="General Sports",
        localization_key="sport.general",
        supported_subject_types=(SubjectType.ALL,),
        context_unit_types=("general.context.window",),
        framing_policy_id="general",
        legacy_sport=Sport.GENERAL,
        modes=(
            HighlightModeDescriptor(
                mode_id="general.highlights",
                sport_id="general",
                display_name="General Highlights (Heuristic)",
                localization_key="mode.general.highlights",
                description="Motion, motion change, scene cuts, and relative audio energy ranking aid.",
                qualifying_event_types=("general.event.heuristic",),
                context_segment_types=(),
                required_capabilities=("core.heuristic.motion_audio",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL,),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved",),
                default_participant_role="involved",
                is_heuristic_legacy=True,
            ),
            HighlightModeDescriptor(
                mode_id="general.manual",
                sport_id="general",
                display_name="Manual Selection",
                localization_key="mode.general.manual",
                description="Mark and compile user-defined intervals manually without automatic detection.",
                qualifying_event_types=("core.event.manual",),
                context_segment_types=(),
                required_capabilities=("core.manual.review",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL,),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved",),
                default_participant_role="involved",
                is_manual_only=True,
            ),
        ),
    )


def _future_sport_profile(
    *,
    sport_id: str,
    display_name: str,
    legacy_sport: Sport,
    subject_types: tuple[SubjectType, ...],
    context_units: tuple[str, ...],
    future_mode_id: str,
    future_mode_name: str,
    future_cap_id: str,
    future_event_type: str,
) -> RegisteredSportProfile:
    return RegisteredSportProfile(
        sport_id=sport_id,
        display_name=display_name,
        localization_key=f"sport.{sport_id}",
        supported_subject_types=subject_types,
        context_unit_types=context_units,
        framing_policy_id=sport_id,
        legacy_sport=legacy_sport,
        modes=(
            HighlightModeDescriptor(
                mode_id=f"{sport_id}.general",
                sport_id=sport_id,
                display_name="General Highlights (Heuristic)",
                localization_key=f"mode.{sport_id}.general",
                description=f"Existing local motion/audio heuristic ranking aid for {display_name.lower()}.",
                qualifying_event_types=(f"{sport_id}.event.heuristic",),
                context_segment_types=(),
                required_capabilities=("core.heuristic.motion_audio",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL,),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("involved",),
                default_participant_role="involved",
                is_heuristic_legacy=True,
            ),
            HighlightModeDescriptor(
                mode_id=future_mode_id,
                sport_id=sport_id,
                display_name=future_mode_name,
                localization_key=f"mode.{future_mode_id}",
                description=f"Future semantic mode for {display_name.lower()} (automatic detector unavailable in Badminton-first MVP).",
                qualifying_event_types=(future_event_type,),
                context_segment_types=context_units,
                required_capabilities=(future_cap_id,),
                supports_manual_tagging=True,
                allowed_subject_types=subject_types,
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("actor", "involved"),
                default_participant_role="actor",
            ),
        ),
    )


def default_sport_registry() -> SportRegistry:
    """Create the default production SportRegistry (Badminton-first, Multi-sport by design).

    Never registers test-only fixtures.
    """
    registry = SportRegistry()
    for cap in _builtin_capabilities():
        registry.register_capability(cap)

    registry.register_sport(_badminton_profile())
    registry.register_sport(_general_profile())
    registry.register_sport(
        _future_sport_profile(
            sport_id="football",
            display_name="Football / Soccer",
            legacy_sport=Sport.FOOTBALL,
            subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.TEAM),
            context_units=("football.context.play_sequence", "football.context.possession"),
            future_mode_id="football.goals",
            future_mode_name="Goals (Future)",
            future_cap_id="football.action.goals",
            future_event_type="football.event.goal",
        )
    )
    registry.register_sport(
        _future_sport_profile(
            sport_id="basketball",
            display_name="Basketball",
            legacy_sport=Sport.BASKETBALL,
            subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.TEAM),
            context_units=("basketball.context.possession",),
            future_mode_id="basketball.dunks",
            future_mode_name="Dunks (Future)",
            future_cap_id="basketball.action.dunks",
            future_event_type="basketball.event.dunk",
        )
    )
    registry.register_sport(
        _future_sport_profile(
            sport_id="tennis",
            display_name="Tennis",
            legacy_sport=Sport.TENNIS,
            subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.PAIR),
            context_units=("tennis.context.point", "tennis.context.rally"),
            future_mode_id="tennis.winners",
            future_mode_name="Winners (Future)",
            future_cap_id="tennis.action.winners",
            future_event_type="tennis.event.winner",
        )
    )
    return registry


def create_test_volleyball_profile() -> tuple[RegisteredSportProfile, tuple[DetectorCapability, ...]]:
    """Create a clearly labelled TEST-ONLY sport profile to prove UI & pipeline extensibility.

    Per Spec §9.1: MUST NOT be exposed in `default_sport_registry()` or treated as a production detector.
    """
    capabilities = (
        DetectorCapability(
            capability_id="test_volleyball.action.spike",
            implementation_version="test-fixture-v1",
            supported_inputs=("synthetic_test_fixture",),
            runtime_readiness=RuntimeReadiness.UNAVAILABLE,
            evaluation_state=EvaluationState.UNAVAILABLE,
            failure_reason="Test-only volleyball spike fixture; no production detector installed.",
        ),
        DetectorCapability(
            capability_id="test_volleyball.action.block",
            implementation_version="test-fixture-v1",
            supported_inputs=("synthetic_test_fixture",),
            runtime_readiness=RuntimeReadiness.READY,
            evaluation_state=EvaluationState.IMPLEMENTED_NOT_YET_EVALUATED,
            limitations=("Test-only capability fixture for UI gating tests.",),
        ),
    )
    profile = RegisteredSportProfile(
        sport_id="test_volleyball",
        display_name="Volleyball (Test Fixture)",
        localization_key="sport.test_volleyball",
        supported_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.TEAM),
        context_unit_types=("test_volleyball.context.rally",),
        framing_policy_id="general",
        legacy_sport=None,
        is_test_only=True,
        modes=(
            HighlightModeDescriptor(
                mode_id="test_volleyball.spike",
                sport_id="test_volleyball",
                display_name="Spikes (Test)",
                localization_key="mode.test_volleyball.spike",
                description="Test-only spike highlight mode with team/player filtering and custom options.",
                qualifying_event_types=("test_volleyball.event.spike",),
                context_segment_types=("test_volleyball.context.rally",),
                required_capabilities=("test_volleyball.action.spike",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.TEAM),
                default_subject_type=SubjectType.TEAM,
                allowed_participant_roles=("attacker", "involved"),
                default_participant_role="attacker",
                options=(
                    OptionDescriptor(
                        key="include_setter_setup",
                        label="Include setter setup",
                        localization_key="option.test_volleyball.setter_setup",
                        option_type=OptionType.BOOLEAN,
                        default=True,
                    ),
                    OptionDescriptor(
                        key="attack_zone",
                        label="Attack zone",
                        localization_key="option.test_volleyball.attack_zone",
                        option_type=OptionType.CHOICE,
                        default="any",
                        choices=(
                            OptionChoice("any", "Any zone"),
                            OptionChoice("front_row", "Front row"),
                            OptionChoice("back_row", "Back row"),
                        ),
                    ),
                    OptionDescriptor(
                        key="min_rally_touches",
                        label="Minimum rally touches",
                        localization_key="option.test_volleyball.min_touches",
                        option_type=OptionType.INTEGER,
                        default=3,
                        min_value=1,
                        max_value=20,
                        step=1,
                        visible_when=(OptionDependencyRule("include_setter_setup", (True,)),),
                    ),
                ),
                ranking_policy_id="test_volleyball_spike",
                clip_context_policy=ClipContextPolicy(
                    policy_id="test_volleyball_spike_policy",
                    context_priority="setter_spike_outcome",
                    default_pre_roll_ms=1_000,
                    default_post_roll_ms=1_500,
                ),
            ),
            HighlightModeDescriptor(
                mode_id="test_volleyball.block",
                sport_id="test_volleyball",
                display_name="Blocks & Digs (Test)",
                localization_key="mode.test_volleyball.block",
                description="Test-only experimental block mode proving live capability toggle in shared UI.",
                qualifying_event_types=("test_volleyball.event.block",),
                context_segment_types=("test_volleyball.context.rally",),
                required_capabilities=("test_volleyball.action.block",),
                supports_manual_tagging=True,
                allowed_subject_types=(SubjectType.ALL, SubjectType.PLAYER, SubjectType.TEAM),
                default_subject_type=SubjectType.ALL,
                allowed_participant_roles=("blocker", "involved"),
                default_participant_role="blocker",
                options=(
                    OptionDescriptor(
                        key="require_point_won",
                        label="Only blocks scoring a point",
                        localization_key="option.test_volleyball.require_point",
                        option_type=OptionType.BOOLEAN,
                        default=False,
                    ),
                ),
                ranking_policy_id="test_volleyball_block",
            ),
        ),
    )
    return profile, capabilities
