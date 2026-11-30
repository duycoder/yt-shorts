"""Phase 7 offscreen Qt UI tests for ProductionStudioDialog."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sports_shorts.editing.models import (
    EditPlan,
    SlowMoFrequencyPreset,
    TransitionOperation,
    TransitionType,
)
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, SignalEvidence, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.production.batch_queue import BatchJobStatus, BatchQueueManager
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.ui.production_studio_dialog import ProductionStudioDialog
from tests.test_production import _StubClipService


class ProductionStudioUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.repo = ProjectRepository.create("Studio UI Test", self.tmp_path / "proj")
        self.source = MediaSource(
            source_id="src-ui-1",
            source_type=SourceType.LOCAL_FILE,
            display_name="badminton_clip.mp4",
            local_path=str(self.tmp_path / "nonexistent_mock.mp4"),
            source_uri=None,
            authorization_status=AuthorizationStatus.NOT_REQUIRED,
            import_status=ImportStatus.IMPORTED,
            created_at="2026-01-01T00:00:00+00:00",
            metadata=MediaMetadata(
                duration_ms=45_000,
                width=1920,
                height=1080,
                frame_rate_numerator=30,
                frame_rate_denominator=1,
                video_codec="h264",
                audio_codec="aac",
                audio_stream_count=1,
                pixel_format="yuv420p",
                bit_rate=4_000_000,
                file_size_bytes=1024,
                container_format="mp4",
            ),
        )
        self.c1 = HighlightCandidate(
            candidate_id="cand-ui-1",
            run_id="run-1",
            source_id="src-ui-1",
            start_ms=2_000,
            end_ms=9_000,
            sport=Sport.BADMINTON,
            overall_score=0.9,
            confidence_label="High",
            evidence=(SignalEvidence("motion", 0.9, "Smash"),),
            detector_versions={"motion": "1.0"},
            status=CandidateStatus.ACCEPTED,
        )
        self.c2 = HighlightCandidate(
            candidate_id="cand-ui-2",
            run_id="run-1",
            source_id="src-ui-1",
            start_ms=15_000,
            end_ms=24_000,
            sport=Sport.BADMINTON,
            overall_score=0.82,
            confidence_label="High",
            evidence=(SignalEvidence("audio", 0.8, "Cheer"),),
            detector_versions={"audio": "1.0"},
            status=CandidateStatus.EDITED,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_studio_timeline_editing_revisions_preview_and_batch_queue(self) -> None:
        stub = _StubClipService(delay_s=0.02)
        queue_mgr = BatchQueueManager(
            self.repo,
            {self.source.source_id: self.source},
            candidates_by_source={self.source.source_id: [self.c1, self.c2]},
            clip_service=stub,
            max_concurrency=1,
        )
        dialog = ProductionStudioDialog(
            self.repo,
            self.source,
            [self.c1, self.c2],
            initial_edit_plan=EditPlan(
                operations=(
                    TransitionOperation(
                        operation_id="tr-ui",
                        transition_type=TransitionType.CROSSFADE,
                        duration_ms=300,
                    ),
                ),
                slowmo_preset=SlowMoFrequencyPreset.SELECTIVE,
            ),
            queue_manager=queue_mgr,
        )
        try:
            self.assertEqual(dialog.segment_table.rowCount(), 2)
            self.assertIn("Preview quality", dialog.preview_canvas.badge_text)
            self.assertIn("crossfade", dialog.preview_warn_label.text().lower())
            self.assertIn("slow-motion", dialog.preview_warn_label.text().lower())

            # Trim segment 0
            dialog.segment_table.selectRow(0)
            dialog.trim_start_spin.setValue(3.0)
            dialog.trim_end_spin.setValue(8.0)
            dialog._apply_trim()
            self.assertEqual(dialog.editor.document.segments[0].source_start_ms, 3_000)
            self.assertTrue(dialog.undo_btn.isEnabled())

            # Split segment 0 -> 3 segments, then merge back -> 2 segments
            dialog._split_segment()
            self.assertEqual(dialog.segment_table.rowCount(), 3)
            dialog.segment_table.selectRow(0)
            dialog._merge_with_next()
            self.assertEqual(dialog.segment_table.rowCount(), 2)

            # Toggle effects checkbox on segment 1
            fx_item = dialog.segment_table.item(1, 4)
            fx_item.setCheckState(Qt.CheckState.Unchecked)
            self.assertFalse(dialog.editor.document.segments[1].effects_enabled)

            # Edit title
            dialog.title_input.setText("Smash Highlight Cut")
            dialog._apply_title_edit()
            self.assertEqual(dialog.editor.document.title, "Smash Highlight Cut")

            # Save revision 1, then move, undo, redo, and load rev 1
            with patch("sports_shorts.ui.production_studio_dialog.QInputDialog.getText", return_value=("Rev A", True)):
                dialog._save_revision()
            self.assertEqual(dialog.revision_combo.count(), 1)

            dialog.segment_table.selectRow(0)
            dialog._move_segment(1)
            dialog._undo()
            self.assertTrue(dialog.redo_btn.isEnabled())
            dialog._redo()

            dialog._load_revision()
            self.assertEqual(dialog.editor.document.segments[0].source_start_ms, 3_000)

            # Path preview rejects traversal and updates cleanly on valid template
            dialog.template_input.setText("../evil.mp4")
            self.assertIn("Invalid template", dialog.resolved_path_label.text())
            dialog.template_input.setText("{project}_{sport}_{style}_{sequence}.mp4")
            self.assertTrue(dialog.resolved_path_label.text().endswith(".mp4"))

            # Enqueue 2 jobs -> distinct collision-free filenames -> run batch queue
            dialog._enqueue_current()
            dialog._enqueue_current()
            self.assertEqual(dialog.queue_table.rowCount(), 2)
            out0 = dialog.queue_table.item(0, 2).text()
            out1 = dialog.queue_table.item(1, 2).text()
            self.assertNotEqual(out0, out1)

            dialog.queue_manager.start_queue()
            dialog.queue_manager.wait_until_idle(timeout_seconds=10.0)
            self.app.processEvents()
            dialog._refresh_queue_table()

            jobs = dialog.queue_manager.list_jobs()
            self.assertTrue(all(j.status is BatchJobStatus.COMPLETED for j in jobs))
            self.assertEqual(dialog.queue_table.item(0, 3).text(), "completed")
            self.assertEqual(dialog.queue_table.item(0, 4).text(), "100%")
        finally:
            dialog.accept()
            dialog.deleteLater()
            self.app.processEvents()
            queue_mgr.shutdown()


if __name__ == "__main__":
    unittest.main()
