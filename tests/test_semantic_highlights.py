"""Tests for V1.2 Multi-Sport Semantic Highlights foundation, registry, selector, persistence & dynamic UI.

Covers `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` §9.1 (Foundation & Scalability Gate)
and deterministic contract checks for §9.2 and §9.3.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QSpinBox

from sports_shorts.clips.models import OutputMode, RenderConfig, RenderJob, RenderOutput
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.core.contracts import MediaTime
from sports_shorts.core.errors import AnalysisError
from sports_shorts.core.i18n import set_language
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.highlights.models import (
    AnalysisConfig,
    AnalysisRun,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
    Sport,
)
from sports_shorts.highlights.registry import (
    SportRegistry,
    create_test_volleyball_profile,
    default_sport_registry,
)
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import (
    ClipOrdering,
    EventEvidence,
    EventReviewStatus,
    EvidenceProvenance,
    GenerationUiState,
    HighlightRequest,
    IdentityProvenance,
    ModeAvailabilityStatus,
    Participant,
    ParticipantAssociation,
    ParticipantRoleRef,
    ParticipantType,
    SegmentCompleteness,
    SemanticCacheEntry,
    SemanticEvent,
    SubjectType,
    TemporalEventSegment,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.highlights.semantic_selector import (
    persist_semantic_selection_run,
    select_and_build_candidates,
    validate_highlight_request,
)
from sports_shorts.highlights.service import AnalysisResult
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.production.batch_queue import BatchQueueManager
from sports_shorts.production.timeline import TimelineDocument
from sports_shorts.projects.project_service import ProjectService
from sports_shorts.projects.repository import SCHEMA_VERSION, ProjectRepository
from sports_shorts.ui.main_window import MainWindow
from sports_shorts.ui.participants_dialog import ParticipantsAndTaggingDialog
from sports_shorts.ui.production_studio_dialog import ProductionStudioDialog


def _make_source(root: Path, source_id: str = "src_badminton_1", duration_ms: int = 120_000) -> MediaSource:
    video_path = root / "match.mp4"
    if not video_path.exists():
        video_path.write_bytes(b"synthetic-match-bytes-v12")
    return MediaSource(
        source_id=source_id,
        source_type=SourceType.LOCAL_FILE,
        display_name="badminton_match.mp4",
        local_path=str(video_path),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-11-28T00:00:00+00:00",
        sha256="abc123fingerprint",
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=1920,
            height=1080,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=4_000_000,
            file_size_bytes=50_000,
            container_format="mp4",
        ),
    )


class SemanticRegistryAndSelectorTests(unittest.TestCase):
    def test_default_registry_badminton_first_and_truthful_capabilities(self) -> None:
        reg = default_sport_registry()
        sports = reg.list_sports()
        self.assertEqual(sports[0].sport_id, "badminton")
        self.assertNotIn("test_volleyball", [s.sport_id for s in sports])
        self.assertIsNone(reg.get_sport("test_volleyball"))

        # Badminton registers heuristic general + 3 primary semantic modes + manual
        mode_ids = [m.mode_id for m in reg.list_modes("badminton")]
        self.assertEqual(
            mode_ids,
            [
                "badminton.general",
                "badminton.smash",
                "badminton.rally",
                "badminton.defense",
                "badminton.manual",
            ],
        )

        # Heuristic mode is ready
        gen_assess = reg.assess_mode("badminton.general")
        self.assertEqual(gen_assess.status, ModeAvailabilityStatus.HEURISTIC)
        self.assertTrue(gen_assess.automatic_analysis_enabled)
        self.assertTrue(gen_assess.manual_workflow_enabled)

        # Best Rallies (Milestone 2) is now implemented & locally runnable (EXPERIMENTAL),
        # while optional missing capabilities (player tracking / replay grouping) are disclosed without blocking it
        rally_assess = reg.assess_mode("badminton.rally")
        self.assertEqual(rally_assess.status, ModeAvailabilityStatus.EXPERIMENTAL)
        self.assertTrue(rally_assess.automatic_analysis_enabled)
        self.assertTrue(rally_assess.manual_workflow_enabled)
        self.assertTrue(rally_assess.optional_limitations)

        for semantic_mode in ("badminton.smash", "badminton.defense"):
            assess = reg.assess_mode(semantic_mode)
            self.assertEqual(assess.status, ModeAvailabilityStatus.UNAVAILABLE)
            self.assertFalse(assess.automatic_analysis_enabled)
            self.assertTrue(assess.manual_workflow_enabled)
            self.assertTrue(assess.missing_required_reasons)

        # Manual mode is MANUAL_ONLY
        manual_assess = reg.assess_mode("badminton.manual")
        self.assertEqual(manual_assess.status, ModeAvailabilityStatus.MANUAL_ONLY)
        self.assertFalse(manual_assess.automatic_analysis_enabled)
        self.assertTrue(manual_assess.manual_workflow_enabled)

        # Unrecognized future mode returns UNAVAILABLE without remapping
        unknown = reg.assess_mode("badminton.net_play_v99")
        self.assertEqual(unknown.status, ModeAvailabilityStatus.UNAVAILABLE)
        self.assertFalse(unknown.automatic_analysis_enabled)
        self.assertFalse(unknown.manual_workflow_enabled)

    def test_request_validation_rejects_invalid_subject_options_and_unavailable_auto(self) -> None:
        reg = default_sport_registry()
        lcw = Participant(
            participant_id="p_lcw",
            project_id="proj1",
            sport_id="badminton",
            participant_type=ParticipantType.PLAYER,
            display_name="Lee Chong Wei",
        )

        # Specific player requested without participant_id -> rejected (never silently reset to ALL)
        req_missing_pid = HighlightRequest(
            request_id="r1",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.smash",
            subject_type=SubjectType.PLAYER,
            participant_id=None,
        )
        res = validate_highlight_request(reg, req_missing_pid, [lcw])
        self.assertFalse(res.is_valid)
        self.assertTrue(any("never silently reset to All" in e for e in res.errors))

        # Out-of-range option and unknown option rejected
        req_bad_opts = HighlightRequest(
            request_id="r2",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.smash",
            subject_type=SubjectType.PLAYER,
            participant_id="p_lcw",
            mode_options={"setup_context_ms": 99_999, "bogus_opt": True},
        )
        res_opts = validate_highlight_request(reg, req_bad_opts, [lcw])
        self.assertFalse(res_opts.is_valid)
        self.assertGreaterEqual(len(res_opts.errors), 2)

        # Requiring automatic detector for unavailable semantic mode fails truthfully
        req_valid_manual = HighlightRequest(
            request_id="r3",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.smash",
            subject_type=SubjectType.PLAYER,
            participant_id="p_lcw",
        )
        self.assertTrue(validate_highlight_request(reg, req_valid_manual, [lcw], require_automatic_detector=False).is_valid)
        self.assertFalse(validate_highlight_request(reg, req_valid_manual, [lcw], require_automatic_detector=True).is_valid)

    def test_badminton_smash_rally_defense_filtering_replays_and_shortages(self) -> None:
        reg = default_sport_registry()
        lcw = Participant(
            participant_id="p_lcw",
            project_id="proj1",
            sport_id="badminton",
            participant_type=ParticipantType.PLAYER,
            display_name="Lee Chong Wei",
        )
        momota = Participant(
            participant_id="p_momota",
            project_id="proj1",
            sport_id="badminton",
            participant_type=ParticipantType.PLAYER,
            display_name="Kento Momota",
        )
        participants = [lcw, momota]

        # Context rallies: one complete, one partial, one long (> target duration)
        rally_full = TemporalEventSegment(
            segment_id="ctx_rally_1",
            source_id="src1",
            sport_id="badminton",
            context_type="badminton.context.rally",
            start_time=MediaTime.from_ms(10_000),
            end_time=MediaTime.from_ms(28_000),
            completeness=SegmentCompleteness.COMPLETE,
            participant_ids=("p_lcw", "p_momota"),
        )
        rally_partial = TemporalEventSegment(
            segment_id="ctx_rally_2",
            source_id="src1",
            sport_id="badminton",
            context_type="badminton.context.rally",
            start_time=MediaTime.from_ms(40_000),
            end_time=MediaTime.from_ms(48_000),
            completeness=SegmentCompleteness.PARTIAL,
            participant_ids=("p_lcw", "p_momota"),
        )

        ev_lcw_smash_live = SemanticEvent(
            event_id="ev_smash_lcw_live",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.smash",
            start_time=MediaTime.from_ms(14_000),
            end_time=MediaTime.from_ms(15_200),
            participant_roles=(
                ParticipantRoleRef("p_lcw", "actor", 1.0, IdentityProvenance.USER_CONFIRMED),
                ParticipantRoleRef("p_momota", "opponent", 1.0, IdentityProvenance.USER_CONFIRMED),
            ),
            context_segment_ids=("ctx_rally_1",),
            evidence=(
                EventEvidence("manual_smash", "manual-v1", EvidenceProvenance.MANUAL, "Jump smash cross-court after side swap."),
            ),
            detection_confidence=0.92,
            provenance=EvidenceProvenance.MANUAL,
            review_status=EventReviewStatus.CONFIRMED,
            duplicate_group_id="dup_smash_1",
            is_replay=False,
        )
        ev_lcw_smash_replay = SemanticEvent(
            event_id="ev_smash_lcw_replay",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.smash",
            start_time=MediaTime.from_ms(31_000),
            end_time=MediaTime.from_ms(32_200),
            participant_roles=(
                ParticipantRoleRef("p_lcw", "actor", 1.0, IdentityProvenance.USER_CONFIRMED),
            ),
            evidence=(
                EventEvidence("manual_smash", "manual-v1", EvidenceProvenance.MANUAL, "Slow-mo TV replay of smash 1."),
            ),
            duplicate_group_id="dup_smash_1",
            is_replay=True,
        )
        ev_momota_smash = SemanticEvent(
            event_id="ev_smash_momota",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.smash",
            start_time=MediaTime.from_ms(50_000),
            end_time=MediaTime.from_ms(51_000),
            participant_roles=(
                ParticipantRoleRef("p_momota", "actor", 1.0, IdentityProvenance.USER_CONFIRMED),
                ParticipantRoleRef("p_lcw", "opponent", 1.0, IdentityProvenance.USER_CONFIRMED),
            ),
            evidence=(EventEvidence("manual_smash", "manual-v1", EvidenceProvenance.MANUAL, "Opponent smash."),),
        )
        ev_unknown_smash = SemanticEvent(
            event_id="ev_smash_unknown",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.smash",
            start_time=MediaTime.from_ms(60_000),
            end_time=MediaTime.from_ms(61_000),
            participant_roles=(ParticipantRoleRef(None, "actor", None, IdentityProvenance.UNKNOWN),),
            evidence=(EventEvidence("manual_smash", "manual-v1", EvidenceProvenance.MANUAL, "Identity unknown."),),
        )
        ev_low_conf_smash = SemanticEvent(
            event_id="ev_smash_low_conf",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.smash",
            start_time=MediaTime.from_ms(65_000),
            end_time=MediaTime.from_ms(66_000),
            participant_roles=(ParticipantRoleRef("p_lcw", "actor", 0.35, IdentityProvenance.DETECTOR_INFERRED),),
            evidence=(EventEvidence("inferred_smash", "det-v0", EvidenceProvenance.INFERRED, "Uncertain actor."),),
        )
        ev_rally_complete = SemanticEvent(
            event_id="ev_rally_1",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.rally",
            start_time=MediaTime.from_ms(10_000),
            end_time=MediaTime.from_ms(28_000),
            participant_roles=(
                ParticipantRoleRef("p_lcw", "involved", 1.0, IdentityProvenance.USER_CONFIRMED),
                ParticipantRoleRef("p_momota", "involved", 1.0, IdentityProvenance.USER_CONFIRMED),
            ),
            context_segment_ids=("ctx_rally_1",),
            evidence=(EventEvidence("manual_rally", "manual-v1", EvidenceProvenance.MANUAL, "18s sustained rally."),),
        )
        ev_rally_partial = SemanticEvent(
            event_id="ev_rally_partial",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.rally",
            start_time=MediaTime.from_ms(40_000),
            end_time=MediaTime.from_ms(48_000),
            participant_roles=(ParticipantRoleRef("p_lcw", "involved", 1.0, IdentityProvenance.USER_CONFIRMED),),
            context_segment_ids=("ctx_rally_2",),
            completeness=SegmentCompleteness.PARTIAL,
            evidence=(EventEvidence("manual_rally", "manual-v1", EvidenceProvenance.MANUAL, "Camera cut mid-rally."),),
        )
        ev_lcw_defense = SemanticEvent(
            event_id="ev_defense_lcw",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.defense",
            start_time=MediaTime.from_ms(20_000),
            end_time=MediaTime.from_ms(22_500),
            participant_roles=(
                ParticipantRoleRef("p_lcw", "defender", 1.0, IdentityProvenance.USER_CONFIRMED),
                ParticipantRoleRef("p_momota", "attacker", 1.0, IdentityProvenance.USER_CONFIRMED),
            ),
            context_segment_ids=("ctx_rally_1",),
            evidence=(
                EventEvidence("manual_defense", "manual-v1", EvidenceProvenance.MANUAL, "Diving block off cross smash + counter."),
            ),
        )
        ev_empty_defense = SemanticEvent(
            event_id="ev_defense_no_evidence",
            source_id="src1",
            sport_id="badminton",
            event_type="badminton.event.defense",
            start_time=MediaTime.from_ms(70_000),
            end_time=MediaTime.from_ms(72_000),
            participant_roles=(ParticipantRoleRef("p_lcw", "defender", 1.0, IdentityProvenance.USER_CONFIRMED),),
            evidence=(),
        )

        all_events = [
            ev_lcw_smash_live,
            ev_lcw_smash_replay,
            ev_momota_smash,
            ev_unknown_smash,
            ev_low_conf_smash,
            ev_rally_complete,
            ev_rally_partial,
            ev_lcw_defense,
            ev_empty_defense,
        ]

        # 1) Smash highlights for Lee Chong Wei: strictly 1 confirmed live smash; opponent-only excluded;
        # replay deduplicated; unknown & low-confidence held in uncertain_review_events; shortage reported!
        smash_req = HighlightRequest(
            request_id="req_smash",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.smash",
            subject_type=SubjectType.PLAYER,
            participant_id="p_lcw",
            participant_role="actor",
            desired_count=4,
            mode_options={"setup_context_ms": 1_000, "outcome_context_ms": 1_500, "deduplicate_replays": True},
        )
        smash_out = select_and_build_candidates(
            reg,
            smash_req,
            all_events,
            [rally_full, rally_partial],
            participants,
            source_duration_ms=120_000,
            run_id="run_smash",
        )
        self.assertEqual(len(smash_out.candidates), 1)
        self.assertEqual(smash_out.candidates[0].linked_event_ids, ("ev_smash_lcw_live",))
        self.assertEqual((smash_out.candidates[0].start_ms, smash_out.candidates[0].end_ms), (13_000, 16_700))
        self.assertEqual(len(smash_out.excluded_replays), 1)
        self.assertEqual(smash_out.excluded_replays[0].event_id, "ev_smash_lcw_replay")
        self.assertEqual(
            {e.event_id for e in smash_out.uncertain_review_events},
            {"ev_smash_unknown", "ev_smash_low_conf"},
        )
        self.assertIsNotNone(smash_out.shortage_notice)
        self.assertIn("only 1 met the criteria", smash_out.shortage_notice or "")

        # 2) Best Rallies: preserves full rally bounds even when > target_duration_ms; excludes partial by default
        rally_req = HighlightRequest(
            request_id="req_rally",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.rally",
            subject_type=SubjectType.PLAYER,
            participant_id="p_lcw",
            target_duration_ms=12_000,
            mode_options={"include_partial_rallies": False},
        )
        rally_out = select_and_build_candidates(
            reg,
            rally_req,
            all_events,
            [rally_full, rally_partial],
            participants,
            source_duration_ms=120_000,
            run_id="run_rally",
        )
        self.assertEqual(len(rally_out.candidates), 1)
        self.assertEqual((rally_out.candidates[0].start_ms, rally_out.candidates[0].end_ms), (10_000, 28_000))
        self.assertIn("rally winner is not inferred", rally_out.candidates[0].selection_explanation)
        self.assertTrue(any("preserved without chopping" in w for w in rally_out.warnings))

        # Including partial rallies labels them honestly
        rally_partial_out = select_and_build_candidates(
            reg,
            HighlightRequest(
                request_id="req_rally_p",
                project_id="proj1",
                source_id="src1",
                sport_id="badminton",
                mode_id="badminton.rally",
                ordering=ClipOrdering.CHRONOLOGICAL,
                mode_options={"include_partial_rallies": True, "clip_ordering": "chronological"},
            ),
            all_events,
            [rally_full, rally_partial],
            participants,
            source_duration_ms=120_000,
            run_id="run_rally_p",
        )
        self.assertEqual(len(rally_partial_out.candidates), 2)
        self.assertIn("partial", rally_partial_out.candidates[1].confidence_label.lower())
        self.assertIn("not a complete rally", rally_partial_out.candidates[1].selection_explanation.lower())

        # 3) Defense Highlights: excludes ordinary rallies & evidence-less defense; expands to full rally context
        defense_req = HighlightRequest(
            request_id="req_def",
            project_id="proj1",
            source_id="src1",
            sport_id="badminton",
            mode_id="badminton.defense",
            subject_type=SubjectType.PLAYER,
            participant_id="p_lcw",
            participant_role="defender",
            mode_options={"prefer_full_rally_context": True},
        )
        def_out = select_and_build_candidates(
            reg,
            defense_req,
            all_events,
            [rally_full, rally_partial],
            participants,
            source_duration_ms=120_000,
            run_id="run_def",
        )
        self.assertEqual(len(def_out.candidates), 1)
        self.assertEqual(def_out.candidates[0].linked_event_ids, ("ev_defense_lcw",))
        self.assertEqual((def_out.candidates[0].start_ms, def_out.candidates[0].end_ms), (10_000, 28_000))

    def test_cache_reuse_across_modes_and_targeted_identity_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj_repo = ProjectRepository.create("Cache Test", root / "proj")
            sem_repo = SemanticHighlightRepository(proj_repo)

            sem_repo.record_cache_entry(
                SemanticCacheEntry(
                    cache_key="rally_src1_v1",
                    source_id="src1",
                    source_fingerprint="sha_abc",
                    sport_id="badminton",
                    capability_id="badminton.rally.segmentation",
                    detector_version="rally-v1",
                    preprocessing_signature="128x72@2fps",
                    produced_context_ids=("ctx1",),
                )
            )
            sem_repo.record_cache_entry(
                SemanticCacheEntry(
                    cache_key="id_src1_v1",
                    source_id="src1",
                    source_fingerprint="sha_abc",
                    sport_id="badminton",
                    capability_id="badminton.player.identity_tracking",
                    detector_version="track-v1",
                    preprocessing_signature="640x360@5fps",
                    produced_association_ids=("assoc_1",),
                )
            )

            # Switching mode from Rally to Defense reuses rally segmentation & schedules ONLY missing defense
            reused, missing = sem_repo.plan_missing_capabilities(
                source_id="src1",
                source_fingerprint="sha_abc",
                sport_id="badminton",
                required_capability_versions={
                    "badminton.rally.segmentation": ("rally-v1", "128x72@2fps"),
                    "badminton.action.defense": ("def-v1", "640x360@5fps"),
                },
            )
            self.assertEqual(reused, ("badminton.rally.segmentation",))
            self.assertEqual(missing, ("badminton.action.defense",))

            # User correcting a ParticipantAssociation invalidates ONLY identity tracking, NOT rally segmentation!
            sem_repo.upsert_association(
                ParticipantAssociation(
                    association_id="assoc_1",
                    source_id="src1",
                    track_id="trk_a",
                    participant_id="p_lcw",
                    start_time=MediaTime.from_ms(0),
                    end_time=MediaTime.from_ms(30_000),
                    provenance=IdentityProvenance.USER_CONFIRMED,
                    court_side="far",
                )
            )
            self.assertIsNotNone(
                sem_repo.find_reusable_cache(
                    source_id="src1",
                    source_fingerprint="sha_abc",
                    sport_id="badminton",
                    capability_id="badminton.rally.segmentation",
                    detector_version="rally-v1",
                    preprocessing_signature="128x72@2fps",
                )
            )
            self.assertIsNone(
                sem_repo.find_reusable_cache(
                    source_id="src1",
                    source_fingerprint="sha_abc",
                    sport_id="badminton",
                    capability_id="badminton.player.identity_tracking",
                    detector_version="track-v1",
                    preprocessing_signature="640x360@5fps",
                )
            )

            # Source fingerprint change invalidates remaining entries
            invalidated = sem_repo.invalidate_source_fingerprint("src1", "sha_modified")
            self.assertEqual(invalidated, 1)


class DynamicMultiSportUiAndCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        set_language("en")

    def test_only_volleyball_proves_dynamic_ui_and_edl_without_shared_rewrites(self) -> None:
        reg = default_sport_registry()
        v_profile, v_caps = create_test_volleyball_profile()
        for cap in v_caps:
            reg.register_capability(cap)
        reg.register_sport(v_profile)

        # Default registry remains clean without test fixture
        self.assertIsNone(default_sport_registry().get_sport("test_volleyball"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            session = ProjectService().create("Volleyball Extensibility", root / "proj")
            source = _make_source(root, source_id="src_vb", duration_ms=60_000)
            session.repository.add_source(source)
            sem_repo = SemanticHighlightRepository(session.repository)
            team_a = sem_repo.upsert_participant(
                Participant(
                    participant_id="team_alpha",
                    project_id=session.project.project_id,
                    sport_id="test_volleyball",
                    participant_type=ParticipantType.TEAM,
                    display_name="Team Alpha",
                )
            )

            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow(sport_registry=reg, include_test_sports=True)
                try:
                    win._set_session(session)
                    vb_idx = win.sport_combo.findData("test_volleyball")
                    self.assertGreaterEqual(vb_idx, 0)
                    win.sport_combo.setCurrentIndex(vb_idx)

                    # Shared UI dynamically populated Volleyball modes, subjects, and data-only option controls
                    mode_ids = [win.mode_combo.itemData(i) for i in range(win.mode_combo.count())]
                    self.assertEqual(mode_ids, ["test_volleyball.spike", "test_volleyball.block"])
                    subj_vals = [win.subject_combo.itemData(i) for i in range(win.subject_combo.count())]
                    self.assertEqual(subj_vals, ["all", "player", "team"])
                    self.assertEqual(win.subject_combo.currentData(), "team")

                    # Mode options dynamically rendered with dependency visibility rule
                    self.assertIn("include_setter_setup", win._option_widgets)
                    self.assertIn("attack_zone", win._option_widgets)
                    self.assertIn("min_rally_touches", win._option_widgets)
                    self.assertIsInstance(win._option_widgets["include_setter_setup"], QCheckBox)
                    self.assertIsInstance(win._option_widgets["attack_zone"], QComboBox)
                    self.assertIsInstance(win._option_widgets["min_rally_touches"], QSpinBox)
                    self.assertFalse(win._option_containers["min_rally_touches"].isHidden())
                    win._option_widgets["include_setter_setup"].setChecked(False)
                    self.assertTrue(win._option_containers["min_rally_touches"].isHidden())

                    # Spike mode capability is UNAVAILABLE -> Analyze button disabled
                    self.assertFalse(win.analyze_button.isEnabled())

                    # Switching to Blocks & Digs (READY experimental fixture) enables Analyze button
                    block_idx = win.mode_combo.findData("test_volleyball.block")
                    win.mode_combo.setCurrentIndex(block_idx)
                    win.subject_combo.setCurrentIndex(win.subject_combo.findData("all"))
                    self.assertTrue(win.analyze_button.isEnabled())
                    self.assertIn("require_point_won", win._option_widgets)

                    # Tagged Volleyball spike flows cleanly into Phase 3 ShortComposition EDL without renderer changes
                    sem_repo.upsert_event(
                        SemanticEvent(
                            event_id="ev_vb_spike_1",
                            source_id=source.source_id,
                            sport_id="test_volleyball",
                            event_type="test_volleyball.event.spike",
                            start_time=MediaTime.from_ms(10_000),
                            end_time=MediaTime.from_ms(12_000),
                            participant_roles=(
                                ParticipantRoleRef(team_a.participant_id, "attacker", 1.0, IdentityProvenance.USER_ASSIGNED),
                            ),
                            evidence=(EventEvidence("manual", "manual-v1", EvidenceProvenance.MANUAL, "Quick middle spike."),),
                            review_status=EventReviewStatus.CONFIRMED,
                        )
                    )
                    run_res = persist_semantic_selection_run(
                        session.repository,
                        reg,
                        source,
                        HighlightRequest(
                            request_id="req_vb_1",
                            project_id=session.project.project_id,
                            source_id=source.source_id,
                            sport_id="test_volleyball",
                            mode_id="test_volleyball.spike",
                            subject_type=SubjectType.TEAM,
                            participant_id=team_a.participant_id,
                            participant_role="attacker",
                        ),
                    )
                    self.assertEqual(len(run_res.outcome.candidates), 1)
                    edl_comps = plan_compositions(
                        source,
                        list(run_res.outcome.candidates),
                        RenderConfig(output_directory=root / "exports", mode=OutputMode.COMBINED, pre_roll_ms=0, post_roll_ms=0),
                    )
                    self.assertEqual(len(edl_comps), 1)
                    self.assertEqual(edl_comps[0].segments[0].source_start_ms, 9_000)
                    self.assertEqual(edl_comps[0].segments[0].source_end_ms, 13_500)
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

    def test_ui_switching_vi_localization_persistence_unsupported_ids_and_snapshot_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            session = ProjectService().create("Badminton Multi-Mode", root / "proj")
            source = _make_source(root, source_id="src_b1", duration_ms=90_000)
            session.repository.add_source(source)

            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow()
                try:
                    win._set_session(session)
                    # Badminton General (Heuristic) is enabled for automatic analysis
                    self.assertEqual(win._current_sport_id(), "badminton")
                    self.assertEqual(win._current_mode_id(), "badminton.general")
                    self.assertTrue(win.analyze_button.isEnabled())

                    # Switching to Smash disables automatic analysis truthfully & exposes Smash options
                    win.mode_combo.setCurrentIndex(win.mode_combo.findData("badminton.smash"))
                    self.assertFalse(win.analyze_button.isEnabled())
                    self.assertTrue(win.build_semantic_button.isEnabled())
                    self.assertIn("setup_context_ms", win._option_widgets)
                    win._option_widgets["setup_context_ms"].setValue(2_000)

                    # Selecting Player without an assigned player does NOT silently reset to All
                    win.subject_combo.setCurrentIndex(win.subject_combo.findData("player"))
                    self.assertEqual(win._current_subject_type(), SubjectType.PLAYER)
                    self.assertFalse(win.build_semantic_button.isEnabled())
                    self.assertIn("never silently reset to All", win.profile_capabilities_label.text())

                    # Switch back to All so persisted valid state can be verified
                    win.subject_combo.setCurrentIndex(win.subject_combo.findData("all"))

                    # Switch live to Tiếng Việt and confirm localized V1.2 labels
                    win.language_combo.setCurrentIndex(win.language_combo.findData("vi"))
                    mode_texts = [win.mode_combo.itemText(i) for i in range(win.mode_combo.count())]
                    self.assertTrue(any("Cú đập cầu (Smash)" in t for t in mode_texts))
                    self.assertTrue(any("Pha cầu hay (Rally)" in t for t in mode_texts))
                    self.assertTrue(any("Phòng thủ (Defense)" in t for t in mode_texts))
                    self.assertEqual(win.participants_button.text(), "VĐV · Gắn thẻ…")

                    # Running analysis snapshot protection: mid-run UI switch must NEVER relabel completed run
                    win._active_analysis_snapshot = (source.source_id, "badminton", "badminton.general")
                    win.sport_combo.setCurrentIndex(win.sport_combo.findData("football"))
                    fake_run = AnalysisRun(
                        run_id="run_snap_1",
                        source_id=source.source_id,
                        sport=Sport.BADMINTON,
                        sensitivity=Sensitivity.BALANCED,
                        source_duration_ms=source.metadata.duration_ms,
                    )
                    fake_cand = HighlightCandidate(
                        candidate_id="cand_snap_1",
                        run_id="run_snap_1",
                        source_id=source.source_id,
                        start_ms=5_000,
                        end_ms=11_000,
                        sport=Sport.BADMINTON,
                        overall_score=77.0,
                        confidence_label="Heuristic review aid",
                        evidence=(SignalEvidence("motion", 0.8, "High motion"),),
                        detector_versions={"analysis_engine": "heuristic-ranking-v2"},
                    )
                    win._analysis_succeeded(AnalysisResult(fake_run, (fake_cand,)))
                    stored = win._analysis_candidates["cand_snap_1"]
                    self.assertEqual(stored.sport_id, "badminton")
                    self.assertEqual(stored.mode_id, "badminton.general")
                    self.assertIn("badminton.general", win.status_label.text())

                    # Restore Badminton Smash state explicitly for reload check
                    win.sport_combo.setCurrentIndex(win.sport_combo.findData("badminton"))
                    win.mode_combo.setCurrentIndex(win.mode_combo.findData("badminton.smash"))
                    win._option_widgets["setup_context_ms"].setValue(2_200)
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

                # Restart MainWindow and reopen project -> restores persisted Badminton Smash & option value
                win2 = MainWindow()
                try:
                    win2._set_session(ProjectService().open(root / "proj"))
                    self.assertEqual(win2._current_sport_id(), "badminton")
                    self.assertEqual(win2._current_mode_id(), "badminton.smash")
                    self.assertEqual(win2._current_mode_options().get("setup_context_ms"), 2_200)
                    self.assertFalse(win2.analyze_button.isEnabled())
                finally:
                    win2.close()
                    win2.deleteLater()
                    self.app.processEvents()

                # Unrecognized future ID in saved state -> explicit unsupported warning & analysis disabled
                sem_repo = SemanticHighlightRepository(ProjectRepository.open(root / "proj"))
                sem_repo.save_generation_state(
                    GenerationUiState(sport_id="future_cricket", mode_id="future_cricket.sixes")
                )
                win3 = MainWindow()
                try:
                    win3._set_session(ProjectService().open(root / "proj"))
                    self.assertIsNotNone(win3._unsupported_saved_state)
                    self.assertFalse(win3.analyze_button.isEnabled())
                    self.assertIn("future_cricket", win3.profile_capabilities_label.text())
                finally:
                    win3.close()
                    win3.deleteLater()
                    self.app.processEvents()

    def test_backward_compatibility_v1_project_and_backup_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            session = ProjectService().create("Legacy V1 Project", root / "v1_proj")
            source = _make_source(root, source_id="src_legacy", duration_ms=60_000)
            session.repository.add_source(source)

            # Seed V1 accepted candidate + export history WITHOUT semantic_highlights.json
            run = AnalysisRun(
                run_id="legacy_run",
                source_id=source.source_id,
                sport=Sport.BADMINTON,
                sensitivity=Sensitivity.BALANCED,
                source_duration_ms=60_000,
            )
            accepted_cand = HighlightCandidate(
                candidate_id="legacy_cand_1",
                run_id="legacy_run",
                source_id=source.source_id,
                start_ms=4_000,
                end_ms=12_000,
                sport=Sport.BADMINTON,
                overall_score=85.0,
                confidence_label="High activity",
                evidence=(SignalEvidence("motion", 0.9, "Rally peak"),),
                detector_versions={"analysis_engine": "heuristic-ranking-v2"},
                status=CandidateStatus.ACCEPTED,
                user_notes="User reviewed interval",
            )
            AnalysisRepository(session.repository).save_run_and_candidates(run, [accepted_cand])
            export_file = root / "v1_proj" / "exports" / "short_001.mp4"
            export_file.parent.mkdir(parents=True, exist_ok=True)
            export_file.write_bytes(b"existing-export")
            render_repo = RenderRepository(session.repository)
            render_repo.create_job(
                RenderJob(
                    job_id="legacy_job",
                    project_id=session.project.project_id,
                    source_id=source.source_id,
                    status="running",
                    output_directory=export_file.parent,
                    configuration={"style_metadata": {"style_id": "viral_highlights", "version": "1.0.0"}},
                    created_at="2026-11-28T00:00:00+00:00",
                )
            )
            render_repo.complete_job(
                "legacy_job",
                (
                    RenderOutput(
                        output_id="legacy_out",
                        job_id="legacy_job",
                        output_order=0,
                        file_path=export_file,
                        duration_ms=8_000,
                        width=1080,
                        height=1920,
                        frame_rate=30.0,
                        video_codec="h264",
                        audio_codec="aac",
                        file_size_bytes=15,
                        segment_mapping=(),
                        created_at="2026-11-28T00:00:10+00:00",
                    ),
                ),
                completed_at="2026-11-28T00:00:10+00:00",
            )
            self.assertFalse((root / "v1_proj" / "semantic_highlights.json").exists())

            # Open legacy project in MainWindow: accepted interval, SQLite schema v3, and history stay intact
            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow()
                try:
                    win._set_session(ProjectService().open(root / "v1_proj"))
                    loaded = win._analysis_candidates["legacy_cand_1"]
                    self.assertEqual((loaded.start_ms, loaded.end_ms), (4_000, 12_000))
                    self.assertEqual(loaded.status, CandidateStatus.ACCEPTED)
                    self.assertEqual(loaded.user_notes, "User reviewed interval")
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

            conn = sqlite3.connect(session.repository.database_path)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            finally:
                conn.close()
            self.assertEqual(len(RenderRepository(session.repository).list_outputs(source.source_id)), 1)

            # Verify backup & rollback on semantic_highlights.json + unsupported future schema rejection
            sem_repo = SemanticHighlightRepository(session.repository)
            sem_repo.save_generation_state(GenerationUiState(sport_id="badminton", mode_id="badminton.smash"))
            sem_repo.save_generation_state(GenerationUiState(sport_id="badminton", mode_id="badminton.defense"))
            self.assertTrue(sem_repo.backup_path.is_file())
            self.assertTrue(sem_repo.rollback_from_backup())
            self.assertEqual(sem_repo.load_generation_state().mode_id, "badminton.smash")

            sem_repo.store_path.write_text('{"schema_version": 99}', encoding="utf-8")
            with self.assertRaises(AnalysisError):
                sem_repo.load()

    def test_manual_tagging_dialog_to_batch_queue_mode_subject_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = ProjectService().create("Tagging To Batch", root / "proj")
            source = _make_source(root, source_id="src_tag", duration_ms=60_000)
            session.repository.add_source(source)
            reg = default_sport_registry()
            badminton = reg.get_sport("badminton")
            smash_mode = reg.get_mode("badminton.smash")
            assert badminton and smash_mode

            dlg = ParticipantsAndTaggingDialog(
                session.repository,
                reg,
                badminton,
                smash_mode,
                source,
                playhead_ms=15_000,
                active_subject_type=SubjectType.ALL,
            )
            try:
                dlg.part_name_input.setText("Lee Chong Wei")
                dlg._add_participant()
                self.assertEqual(dlg.participant_list.count(), 1)
                pid = str(dlg.participant_list.item(0).data(256))  # Qt.ItemDataRole.UserRole == 256

                dlg.ev_participant_combo.setCurrentIndex(dlg.ev_participant_combo.findData(pid))
                dlg.ev_start_spin.setValue(12.0)
                dlg.ev_end_spin.setValue(14.0)
                dlg.ev_note_input.setText("Steep jump smash")
                dlg._add_event()
                self.assertEqual(dlg.event_list.count(), 1)

                dlg.active_subject_type = SubjectType.PLAYER
                dlg.active_participant_id = pid
                dlg._build_candidates()
                self.assertIsNotNone(dlg.generated_result)
                assert dlg.generated_result is not None
                cands = list(dlg.generated_result.outcome.candidates)
                self.assertEqual(len(cands), 1)
                self.assertEqual(cands[0].mode_id, "badminton.smash")
                self.assertEqual(cands[0].provenance, "manual")
            finally:
                dlg.accept()
                dlg.deleteLater()
                self.app.processEvents()

            # Enqueue into Batch Production Studio and verify Mode & Subject persist in job + immutable manifest
            settings_store = RuntimeSettingsStore(root / "settings.json")
            qm = BatchQueueManager(
                session.repository,
                {source.source_id: source},
                candidates_by_source={source.source_id: cands},
            )
            with patch("sports_shorts.ui.production_studio_dialog.RuntimeSettingsStore", return_value=settings_store):
                studio = ProductionStudioDialog(
                    session.repository,
                    source,
                    cands,
                    queue_manager=qm,
                    highlight_mode_id="badminton.smash",
                    subject_label="Lee Chong Wei",
                    request_id=cands[0].request_id,
                )
            try:
                studio._enqueue_current()
                jobs = qm.list_jobs()
                self.assertEqual(len(jobs), 1)
                self.assertEqual(jobs[0].highlight_mode_id, "badminton.smash")
                self.assertEqual(jobs[0].subject_label, "Lee Chong Wei")
                self.assertIsNotNone(jobs[0].manifest)
                assert jobs[0].manifest is not None
                self.assertEqual(jobs[0].manifest["render_settings"]["highlight_mode_id"], "badminton.smash")
                self.assertEqual(jobs[0].manifest["render_settings"]["subject_label"], "Lee Chong Wei")
                # Columns 0..5 untouched; column 6 displays Mode & Subject
                self.assertEqual(studio.queue_table.columnCount(), 7)
                self.assertIn("badminton.smash", studio.queue_table.item(0, 6).text())
                self.assertIn("Lee Chong Wei", studio.queue_table.item(0, 6).text())
            finally:
                studio.accept()
                studio.deleteLater()
                qm.shutdown()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
