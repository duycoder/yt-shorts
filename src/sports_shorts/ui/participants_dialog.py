"""Registry-driven Participants & Manual Semantic Tagging dialog (V1.2)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.core.contracts import MediaTime
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import tr, translate_widget_tree
from sports_shorts.highlights.registry import SportRegistry
from sports_shorts.highlights.semantic_models import (
    EventEvidence,
    EventReviewStatus,
    EvidenceProvenance,
    HighlightModeDescriptor,
    HighlightRequest,
    IdentityProvenance,
    Participant,
    ParticipantRoleRef,
    ParticipantType,
    RegisteredSportProfile,
    SegmentCompleteness,
    SemanticEvent,
    SubjectType,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.highlights.semantic_selector import SemanticRunResult, persist_semantic_selection_run
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository


class ParticipantsAndTaggingDialog(QDialog):
    """Manage user-assigned participants and manually tag semantic events for any registered sport."""

    def __init__(
        self,
        project_repository: ProjectRepository,
        registry: SportRegistry,
        sport_profile: RegisteredSportProfile,
        mode: HighlightModeDescriptor,
        source: MediaSource | None,
        *,
        playhead_ms: int = 0,
        active_subject_type: SubjectType = SubjectType.ALL,
        active_participant_id: str | None = None,
        active_mode_options: dict | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_repository = project_repository
        self.semantic_repo = SemanticHighlightRepository(project_repository)
        self.registry = registry
        self.sport_profile = sport_profile
        self.mode = mode
        self.source = source
        self.playhead_ms = max(0, playhead_ms)
        self.active_subject_type = active_subject_type
        self.active_participant_id = active_participant_id
        self.active_mode_options = dict(active_mode_options or {})
        self.generated_result: SemanticRunResult | None = None

        self.setWindowTitle("Participants & Manual Semantic Tagging")
        self.resize(760, 560)

        root = QVBoxLayout(self)
        header = QLabel(f"{tr(sport_profile.display_name)} · {tr(mode.display_name)}")
        header.setProperty("_i18n_skip", True)
        header.setStyleSheet("font-size: 15px; font-weight: 600;")
        root.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_participants_tab(), "Participants")
        self.tabs.addTab(self._build_tagging_tab(), "Manual Semantic Tagging")
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #374151;")
        footer.addWidget(self.status_label, 1)

        self.build_candidates_btn = QPushButton("Build Candidates for Current Mode")
        self.build_candidates_btn.setEnabled(bool(source and source.metadata))
        self.build_candidates_btn.clicked.connect(self._build_candidates)
        footer.addWidget(self.build_candidates_btn)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self._refresh_participants()
        self._refresh_events()
        translate_widget_tree(self)

    def _build_participants_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        form = QFormLayout()
        self.part_name_input = QLineEdit()
        self.part_name_input.setPlaceholderText("e.g. Lee Chong Wei / Kento Momota")
        form.addRow("Name", self.part_name_input)

        self.part_type_combo = QComboBox()
        self.part_type_combo.setProperty("_i18n_skip", True)
        allowed_types = [
            ParticipantType(st.value)
            for st in self.sport_profile.supported_subject_types
            if st is not SubjectType.ALL
        ] or [ParticipantType.PLAYER]
        for ptype in allowed_types:
            self.part_type_combo.addItem(tr(ptype.value.title()), ptype.value)
        form.addRow("Type", self.part_type_combo)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.add_part_btn = QPushButton("Add / Update Participant")
        self.add_part_btn.clicked.connect(self._add_participant)
        self.remove_part_btn = QPushButton("Remove Selected")
        self.remove_part_btn.clicked.connect(self._remove_participant)
        btn_row.addWidget(self.add_part_btn)
        btn_row.addWidget(self.remove_part_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self.participant_list = QListWidget()
        layout.addWidget(self.participant_list, 1)
        return page

    def _build_tagging_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        duration_s = (
            self.source.metadata.duration_ms / 1_000.0
            if self.source and self.source.metadata
            else 86_400.0
        )

        form = QFormLayout()
        self.event_type_combo = QComboBox()
        self.event_type_combo.setProperty("_i18n_skip", True)
        seen_types: set[str] = set()
        for m in self.sport_profile.modes:
            for ev_type in m.qualifying_event_types:
                if ev_type not in seen_types and not m.is_heuristic_legacy:
                    seen_types.add(ev_type)
                    self.event_type_combo.addItem(f"{tr(m.display_name)} ({ev_type})", ev_type)
        if self.event_type_combo.count() == 0:
            self.event_type_combo.addItem("Manual event (core.event.manual)", "core.event.manual")
        for idx in range(self.event_type_combo.count()):
            if self.event_type_combo.itemData(idx) in self.mode.qualifying_event_types:
                self.event_type_combo.setCurrentIndex(idx)
                break
        form.addRow("Event type", self.event_type_combo)

        time_row = QHBoxLayout()
        self.ev_start_spin = QDoubleSpinBox()
        self.ev_start_spin.setRange(0.0, max(0.5, duration_s))
        self.ev_start_spin.setDecimals(2)
        self.ev_start_spin.setSuffix(" s")
        self.ev_end_spin = QDoubleSpinBox()
        self.ev_end_spin.setRange(0.0, max(0.5, duration_s))
        self.ev_end_spin.setDecimals(2)
        self.ev_end_spin.setSuffix(" s")
        default_start = max(0.0, (self.playhead_ms - 1_500) / 1_000.0)
        default_end = min(duration_s, max(default_start + 2.0, (self.playhead_ms + 2_500) / 1_000.0))
        self.ev_start_spin.setValue(default_start)
        self.ev_end_spin.setValue(default_end)
        self.use_playhead_btn = QPushButton("Use Playhead")
        self.use_playhead_btn.clicked.connect(self._fill_from_playhead)
        time_row.addWidget(QLabel("Start"))
        time_row.addWidget(self.ev_start_spin)
        time_row.addWidget(QLabel("End"))
        time_row.addWidget(self.ev_end_spin)
        time_row.addWidget(self.use_playhead_btn)
        form.addRow("Window", time_row)

        part_row = QHBoxLayout()
        self.ev_participant_combo = QComboBox()
        self.ev_participant_combo.setProperty("_i18n_skip", True)
        self.ev_role_combo = QComboBox()
        self.ev_role_combo.setProperty("_i18n_skip", True)
        roles = list(dict.fromkeys((*self.mode.allowed_participant_roles, "actor", "defender", "involved", "opponent")))
        for role in roles:
            self.ev_role_combo.addItem(role, role)
        role_idx = self.ev_role_combo.findData(self.mode.default_participant_role)
        if role_idx >= 0:
            self.ev_role_combo.setCurrentIndex(role_idx)
        part_row.addWidget(self.ev_participant_combo, 2)
        part_row.addWidget(QLabel("Role"))
        part_row.addWidget(self.ev_role_combo, 1)
        form.addRow("Participant", part_row)

        meta_row = QHBoxLayout()
        self.ev_completeness_combo = QComboBox()
        self.ev_completeness_combo.addItem("Complete", SegmentCompleteness.COMPLETE.value)
        self.ev_completeness_combo.addItem("Partial", SegmentCompleteness.PARTIAL.value)
        self.ev_completeness_combo.addItem("Ambiguous", SegmentCompleteness.AMBIGUOUS.value)
        self.ev_replay_check = QCheckBox("Broadcast replay")
        self.ev_replay_group_input = QLineEdit()
        self.ev_replay_group_input.setPlaceholderText("Replay group ID (optional)")
        meta_row.addWidget(self.ev_completeness_combo)
        meta_row.addWidget(self.ev_replay_check)
        meta_row.addWidget(self.ev_replay_group_input, 1)
        form.addRow("Completeness", meta_row)

        self.ev_note_input = QLineEdit()
        self.ev_note_input.setPlaceholderText("e.g. Cross-court jump smash / diving smash defense")
        form.addRow("Evidence note", self.ev_note_input)
        layout.addLayout(form)

        tag_btns = QHBoxLayout()
        self.add_event_btn = QPushButton("Add Tagged Event")
        self.add_event_btn.setEnabled(bool(self.source and self.source.metadata))
        self.add_event_btn.clicked.connect(self._add_event)
        self.delete_event_btn = QPushButton("Delete Event")
        self.delete_event_btn.clicked.connect(self._delete_event)
        tag_btns.addWidget(self.add_event_btn)
        tag_btns.addWidget(self.delete_event_btn)
        tag_btns.addStretch(1)
        layout.addLayout(tag_btns)

        self.event_list = QListWidget()
        layout.addWidget(self.event_list, 1)
        return page

    def _fill_from_playhead(self) -> None:
        dur = self.source.metadata.duration_ms / 1_000.0 if self.source and self.source.metadata else 60.0
        start = max(0.0, (self.playhead_ms - 1_500) / 1_000.0)
        end = min(dur, max(start + 1.0, (self.playhead_ms + 2_500) / 1_000.0))
        self.ev_start_spin.setValue(start)
        self.ev_end_spin.setValue(end)

    def _refresh_participants(self) -> None:
        source_id = self.source.source_id if self.source else None
        participants = self.semantic_repo.list_participants(
            sport_id=self.sport_profile.sport_id,
            source_id=source_id,
        )
        self.participant_list.clear()
        self.ev_participant_combo.clear()
        self.ev_participant_combo.addItem(tr("Unknown participant"), None)
        for p in participants:
            item = QListWidgetItem(
                f"{p.label}  ·  {tr(p.participant_type.value.title())}  ·  [{p.identity_provenance.value}]"
            )
            item.setData(Qt.ItemDataRole.UserRole, p.participant_id)
            self.participant_list.addItem(item)
            self.ev_participant_combo.addItem(f"{p.label} ({tr(p.participant_type.value.title())})", p.participant_id)

        if self.active_participant_id:
            idx = self.ev_participant_combo.findData(self.active_participant_id)
            if idx >= 0:
                self.ev_participant_combo.setCurrentIndex(idx)

    def _refresh_events(self) -> None:
        self.event_list.clear()
        if not self.source:
            return
        events = self.semantic_repo.list_events(self.source.source_id, sport_id=self.sport_profile.sport_id)
        parts = {p.participant_id: p.label for p in self.semantic_repo.list_participants(sport_id=self.sport_profile.sport_id)}
        for ev in events:
            roles_txt = ", ".join(
                f"{parts.get(ref.participant_id or '', tr('Unknown participant'))} ({ref.role})"
                for ref in ev.participant_roles
            ) or tr("Unknown participant")
            replay_txt = " · REPLAY" if ev.is_replay else ""
            group_txt = f" · grp:{ev.duplicate_group_id}" if ev.duplicate_group_id else ""
            item = QListWidgetItem(
                f"{ev.event_type}  ·  {ev.start_ms / 1000:.2f}s–{ev.end_ms / 1000:.2f}s  ·  "
                f"{roles_txt}  ·  {ev.completeness.value}{replay_txt}{group_txt}"
            )
            item.setData(Qt.ItemDataRole.UserRole, ev.event_id)
            self.event_list.addItem(item)

    def _add_participant(self) -> None:
        name = self.part_name_input.text().strip()
        if not name:
            QMessageBox.warning(self, tr("Participants"), tr("Enter a participant display name first."))
            return
        ptype = ParticipantType(str(self.part_type_combo.currentData()))
        participant = Participant(
            participant_id=f"p_{uuid.uuid4().hex[:10]}",
            project_id=self.project_repository.project.project_id,
            sport_id=self.sport_profile.sport_id,
            participant_type=ptype,
            display_name=name,
            identity_provenance=IdentityProvenance.USER_ASSIGNED,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self.semantic_repo.upsert_participant(participant)
        self.part_name_input.clear()
        self._refresh_participants()
        self.status_label.setText(f"Saved participant '{participant.label}' (user assigned).")
        self.status_label.setStyleSheet("color: #166534;")

    def _remove_participant(self) -> None:
        item = self.participant_list.currentItem()
        if item is None:
            return
        pid = str(item.data(Qt.ItemDataRole.UserRole))
        self.semantic_repo.delete_participant(pid)
        self._refresh_participants()
        self._refresh_events()

    def _add_event(self) -> None:
        if not self.source or not self.source.metadata:
            return
        start_ms = round(self.ev_start_spin.value() * 1_000)
        end_ms = round(self.ev_end_spin.value() * 1_000)
        if end_ms <= start_ms or end_ms > self.source.metadata.duration_ms:
            QMessageBox.warning(
                self,
                tr("Manual Semantic Tagging"),
                tr("Enter boundaries with 0 ≤ start < end ≤ source duration."),
            )
            return
        ev_type = str(self.event_type_combo.currentData())
        pid = self.ev_participant_combo.currentData()
        role = str(self.ev_role_combo.currentData() or "involved")
        completeness = SegmentCompleteness(str(self.ev_completeness_combo.currentData()))
        note = self.ev_note_input.text().strip() or f"Manually tagged {ev_type}."
        dup_group = self.ev_replay_group_input.text().strip() or None

        event = SemanticEvent(
            event_id=f"ev_{uuid.uuid4().hex[:10]}",
            source_id=self.source.source_id,
            sport_id=self.sport_profile.sport_id,
            event_type=ev_type,
            start_time=MediaTime.from_ms(start_ms),
            end_time=MediaTime.from_ms(end_ms),
            participant_roles=(
                ParticipantRoleRef(
                    participant_id=str(pid) if pid else None,
                    role=role,
                    association_confidence=1.0 if pid else None,
                    identity_provenance=(
                        IdentityProvenance.USER_ASSIGNED if pid else IdentityProvenance.UNKNOWN
                    ),
                ),
            ),
            evidence=(
                EventEvidence(
                    signal_id="manual_semantic_tag",
                    detector_version="manual-semantic-v1",
                    provenance=EvidenceProvenance.MANUAL,
                    explanation=note,
                    start_time=MediaTime.from_ms(start_ms),
                    end_time=MediaTime.from_ms(end_ms),
                ),
            ),
            detection_confidence=None,
            detector_version="manual-semantic-v1",
            provenance=EvidenceProvenance.MANUAL,
            review_status=EventReviewStatus.CONFIRMED,
            duplicate_group_id=dup_group,
            is_replay=self.ev_replay_check.isChecked(),
            completeness=completeness,
            notes=note,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self.semantic_repo.upsert_event(event)
        self.ev_note_input.clear()
        self._refresh_events()
        self.status_label.setText(f"Saved manual tag '{ev_type}' ({start_ms / 1000:.2f}s–{end_ms / 1000:.2f}s).")
        self.status_label.setStyleSheet("color: #166534;")

    def _delete_event(self) -> None:
        item = self.event_list.currentItem()
        if item is None:
            return
        eid = str(item.data(Qt.ItemDataRole.UserRole))
        self.semantic_repo.delete_event(eid)
        self._refresh_events()

    def _build_candidates(self) -> None:
        if not self.source or not self.source.metadata:
            return
        request = HighlightRequest(
            request_id=f"req_{uuid.uuid4().hex[:10]}",
            project_id=self.project_repository.project.project_id,
            source_id=self.source.source_id,
            sport_id=self.sport_profile.sport_id,
            mode_id=self.mode.mode_id,
            subject_type=self.active_subject_type,
            participant_id=self.active_participant_id,
            participant_role=self.mode.default_participant_role,
            mode_options=self.active_mode_options,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        try:
            result = persist_semantic_selection_run(
                self.project_repository,
                self.registry,
                self.source,
                request,
            )
        except SportsShortsError as exc:
            QMessageBox.warning(self, tr("Could not build semantic candidates"), tr(str(exc)))
            return
        self.generated_result = result
        count = len(result.outcome.candidates)
        uncertain = len(result.outcome.uncertain_review_events)
        msg = f"Built {count} candidate(s) for {tr(self.mode.display_name)}."
        if uncertain:
            msg += f" ({uncertain} uncertain-identity event(s) held separately.)"
        if result.outcome.shortage_notice:
            msg += f" {result.outcome.shortage_notice}"
        self.status_label.setText(msg)
        self.status_label.setStyleSheet("color: #166534;" if count else "color: #92400e;")
