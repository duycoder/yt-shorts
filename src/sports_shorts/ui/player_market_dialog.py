"""In-app Badminton Player Market Matrix & Weekly Core/Bridge/Wildcard Rotation Advisor."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.clips.player_market import (
    PLAYER_MARKET_CATALOG,
    PlayerMarketProfile,
    suggest_next_matchups,
)
from sports_shorts.core.i18n import tr, translate_widget_tree


class PlayerMarketDialog(QDialog):
    """Display curated badminton player market tiers, RPM markets, and next recommended matchup tests."""

    def __init__(
        self,
        output_directory: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.output_directory = output_directory
        self.setWindowTitle("Badminton Player Market & Weekly Rotation Strategy")
        self.resize(980, 660)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        header = QLabel(
            "Use this market guide for Week 4 expansion: keep your proven Core matchup 3–4×/week "
            "and test 1–2 Bridge or High-RPM Wildcard Shorts/week. Compare after 48h against "
            "Stayed to watch >= 72% and Avg % viewed >= 100%."
        )
        header.setWordWrap(True)
        header.setStyleSheet(
            "background: #eff6ff; color: #1e3a8a; border: 1px solid #bfdbfe;"
            " border-radius: 6px; padding: 8px 12px; font-size: 12px;"
        )
        root.addWidget(header)

        # Top section: Queue summary + Recommended Next Matchups
        queued_keys, role_counts = self._read_queued_summary()
        self.queue_summary_label = QLabel(self._format_queue_summary(len(queued_keys), role_counts))
        self.queue_summary_label.setWordWrap(True)
        self.queue_summary_label.setStyleSheet("font-weight: 600; color: #0f172a; padding: 2px 4px;")
        root.addWidget(self.queue_summary_label)

        sug_frame = QFrame()
        sug_frame.setStyleSheet(
            "QFrame { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; }"
        )
        sug_layout = QVBoxLayout(sug_frame)
        sug_layout.setContentsMargins(10, 8, 10, 8)
        sug_title = QLabel("Recommended Next Matchup Tests (Bridge & High-RPM Wildcards)")
        sug_title.setStyleSheet("font-weight: 700; color: #0f172a; border: none;")
        sug_layout.addWidget(sug_title)

        self.suggestions_table = QTableWidget(0, 4)
        self.suggestions_table.setHorizontalHeaderLabels(["Role", "Recommended Matchup", "Target Markets", "Why Test It"])
        self.suggestions_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.suggestions_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.suggestions_table.verticalHeader().setVisible(False)
        self.suggestions_table.setMaximumHeight(165)
        self.suggestions_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.suggestions_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.suggestions_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.suggestions_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for sug in suggest_next_matchups(queued_keys, limit=4):
            row = self.suggestions_table.rowCount()
            self.suggestions_table.insertRow(row)
            self.suggestions_table.setItem(row, 0, QTableWidgetItem(sug.role))
            self.suggestions_table.setItem(row, 1, QTableWidgetItem(sug.matchup))
            self.suggestions_table.setItem(row, 2, QTableWidgetItem(sug.target_markets))
            self.suggestions_table.setItem(row, 3, QTableWidgetItem(sug.why))
        sug_layout.addWidget(self.suggestions_table)
        root.addWidget(sug_frame)

        # Filter bar for the full Player Market Matrix
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Player Market Matrix — Filter by tier:"))
        self.tier_filter_combo = QComboBox()
        self.tier_filter_combo.addItem("All Tiers", "all")
        self.tier_filter_combo.addItem("High-RPM Crossover (KR / JP / EU)", "high_rpm")
        self.tier_filter_combo.addItem("Viral Volume Engines (INA / IND / MAS)", "viral_volume")
        self.tier_filter_combo.addItem("Explosive Men's Doubles (Reflex Loops)", "explosive_doubles")
        self.tier_filter_combo.addItem("Current #1 & Evergreen Search Legends", "search_legend")
        self.tier_filter_combo.currentIndexChanged.connect(self._populate_catalog)
        filter_row.addWidget(self.tier_filter_combo)

        filter_row.addWidget(QLabel("Discipline:"))
        self.disc_filter_combo = QComboBox()
        self.disc_filter_combo.addItem("All", "all")
        self.disc_filter_combo.addItem("Men's Singles (MS)", "MS")
        self.disc_filter_combo.addItem("Women's Singles (WS)", "WS")
        self.disc_filter_combo.addItem("Men's Doubles (MD)", "MD")
        self.disc_filter_combo.currentIndexChanged.connect(self._populate_catalog)
        filter_row.addWidget(self.disc_filter_combo)
        filter_row.addStretch(1)
        root.addLayout(filter_row)

        self.catalog_table = QTableWidget(0, 6)
        self.catalog_table.setHorizontalHeaderLabels(
            ["Player / Pair", "Nation", "Disc.", "RPM Band", "Primary YouTube Markets", "Shorts Hook & Style Fit"]
        )
        self.catalog_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.catalog_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.catalog_table.verticalHeader().setVisible(False)
        self.catalog_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.catalog_table, 1)

        footer = QHBoxLayout()
        rights_note = QLabel(
            "Reminder: Verify clip licensing/rights or use authorized/original footage before publishing."
        )
        rights_note.setStyleSheet("color: #64748b; font-size: 11px;")
        footer.addWidget(rights_note, 1)
        self.open_plan_button = QPushButton("Open Upload Plan")
        plan_exists = bool(output_directory is not None and (output_directory / "publish_schedule.md").is_file())
        self.open_plan_button.setEnabled(plan_exists)
        self.open_plan_button.clicked.connect(self._open_plan)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.open_plan_button)
        footer.addWidget(self.close_button)
        root.addLayout(footer)

        self._populate_catalog()
        translate_widget_tree(self)

    def _read_queued_summary(self) -> tuple[list[str], dict[str, int]]:
        keys: list[str] = []
        counts: dict[str, int] = {}
        if self.output_directory is None:
            return keys, counts
        plan_json = self.output_directory / "publish_schedule.json"
        if not plan_json.is_file():
            return keys, counts
        try:
            raw = json.loads(plan_json.read_text(encoding="utf-8"))
            for slot in raw.get("slots", ()):
                mk = str(slot.get("matchup_key", "")).strip()
                if mk:
                    keys.append(mk)
                role = str(slot.get("slot_role", "") or "original")
                counts[role] = counts.get(role, 0) + 1
        except (OSError, ValueError, TypeError):
            pass
        return keys, counts

    @staticmethod
    def _format_queue_summary(total_queued: int, role_counts: dict[str, int]) -> str:
        if total_queued == 0:
            return tr(
                "Current upload queue: 0 Shorts scheduled yet. Enable 'YT Titles & Plan' on export to track your Core/Bridge/Test mix."
            )
        parts = ", ".join(f"{role}: {cnt}" for role, cnt in role_counts.items())
        return tr(f"Current upload queue: {total_queued} Short(s) ({parts}).")

    def _populate_catalog(self) -> None:
        tier_val = str(self.tier_filter_combo.currentData() or "all")
        disc_val = str(self.disc_filter_combo.currentData() or "all")
        rows: list[PlayerMarketProfile] = [
            p
            for p in PLAYER_MARKET_CATALOG
            if (tier_val == "all" or p.tier_id == tier_val)
            and (disc_val == "all" or p.discipline == disc_val)
        ]
        self.catalog_table.setRowCount(0)
        for prof in rows:
            row = self.catalog_table.rowCount()
            self.catalog_table.insertRow(row)
            self.catalog_table.setItem(row, 0, QTableWidgetItem(prof.name))
            nation_item = QTableWidgetItem(prof.country)
            nation_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.catalog_table.setItem(row, 1, nation_item)
            disc_item = QTableWidgetItem(prof.discipline)
            disc_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.catalog_table.setItem(row, 2, disc_item)
            rpm_item = QTableWidgetItem(prof.rpm_band)
            rpm_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.catalog_table.setItem(row, 3, rpm_item)
            self.catalog_table.setItem(row, 4, QTableWidgetItem(prof.primary_markets))
            self.catalog_table.setItem(row, 5, QTableWidgetItem(prof.shorts_hook_strength))

    def _open_plan(self) -> None:
        if self.output_directory is None:
            return
        plan_md = self.output_directory / "publish_schedule.md"
        if plan_md.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(plan_md)))
