"""Interactive animated Stick-Man Visual Guide explaining Framing, Output Modes, Slow-Mo & Zoom."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.core.i18n import get_language, translate_widget_tree


@dataclass(frozen=True, slots=True)
class FeatureDemoSpec:
    demo_id: str
    category: str  # "framing" | "pacing" | "motion"
    title_en: str
    title_vi: str
    what_en: str
    what_vi: str
    best_for_en: str
    best_for_vi: str

    def title(self) -> str:
        return self.title_vi if get_language() == "vi" else self.title_en

    def what(self) -> str:
        return self.what_vi if get_language() == "vi" else self.what_en

    def best_for(self) -> str:
        return self.best_for_vi if get_language() == "vi" else self.best_for_en


FEATURE_DEMOS: tuple[FeatureDemoSpec, ...] = (
    # Framing modes (Screenshot 1)
    FeatureDemoSpec(
        demo_id="smart_track",
        category="framing",
        title_en="Smart Track",
        title_vi="Theo dõi thông minh (Smart Track)",
        what_en="Automatically pans a 9:16 vertical crop window to follow the main moving player/action across the horizontal court.",
        what_vi="Tự động lia khung cắt dọc 9:16 bám theo vận động viên / cụm chuyển động chính trên sân ngang, có chống rung mượt.",
        best_for_en="Single-player smashes, drives, goals, or close-up rallies where action moves left and right.",
        best_for_vi="Các pha đập cầu, dứt điểm, đột phá di chuyển trái–phải cần cận cảnh rõ người chơi.",
    ),
    FeatureDemoSpec(
        demo_id="center_crop",
        category="framing",
        title_en="Center Crop",
        title_vi="Cắt chính giữa (Center Crop)",
        what_en="Locks the 9:16 vertical crop strictly at the horizontal center of the video with zero camera panning.",
        what_vi="Khóa cố định khung cắt dọc 9:16 ngay chính giữa khung hình ngang, hoàn toàn không lia khung.",
        best_for_en="Fixed center-court shots (free throws, serves, penalties). Warning: players near the edges will be cropped out!",
        best_for_vi="Góc máy cố định giữa sân (ném phạt, giao bóng, phạt đền). Lưu ý: VĐV chạy ra mép sẽ bị cắt khỏi khung!",
    ),
    FeatureDemoSpec(
        demo_id="fit_background",
        category="framing",
        title_en="Fit Background",
        title_vi="Giữ toàn khung + Nền mờ (Fit Background)",
        what_en="Keeps 100% of the wide horizontal 16:9 court visible in the middle of the 9:16 frame, filling top & bottom with blurred video.",
        what_vi="Giữ nguyên 100% sân ngang ở giữa khung dọc 9:16 (không cắt mất ai), tự làm mờ hình để lấp đầy phần trên và dưới.",
        best_for_en="Badminton/tennis full-court rallies or wide football passes where seeing BOTH sides of the court matters.",
        best_for_vi="Rất đẹp cho cầu lông / quần vợt / bóng đá góc rộng cần nhìn thấy cả hai bên sân cùng lúc.",
    ),
    FeatureDemoSpec(
        demo_id="broadcast_aware",
        category="framing",
        title_en="Broadcast Aware",
        title_vi="Bảo vệ bảng điểm (Broadcast Aware)",
        what_en="Tracks the action like Smart Track while detecting & keeping static corner/banner scoreboards inside the visible crop.",
        what_vi="Vừa bám chuyển động như Smart Track, vừa phát hiện và giữ vùng bảng điểm cố định ở góc màn hình không bị cắt mất tỉ số.",
        best_for_en="TV/livestream sports footage that has a scoreboard overlay in the top or bottom corner.",
        best_for_vi="Video quay trận đấu / livestream có bảng tỉ số cố định ở góc trên hoặc góc dưới.",
    ),
    FeatureDemoSpec(
        demo_id="manual",
        category="framing",
        title_en="Manual (Keyframes)",
        title_vi="Tự chỉnh thủ công (Manual)",
        what_en="You click/drag the exact crop focus point and set keyframes at timestamps; the crop glides smoothly between your points.",
        what_vi="Bạn tự nhấp/kéo chọn tâm khung cắt và đặt các điểm khóa (keyframe) theo mốc thời gian; khung sẽ lia mượt theo ý bạn.",
        best_for_en="Precision edits when you want to focus on a specific player even when other people move nearby.",
        best_for_vi="Khi muốn tự kiểm soát 100% góc cắt vào đúng 1 VĐV cụ thể dù xung quanh có nhiều người chuyển động.",
    ),
    # Output modes / Pacing (Screenshot 2)
    FeatureDemoSpec(
        demo_id="combined",
        category="pacing",
        title_en="Combined",
        title_vi="Gộp thành 1 video (Combined)",
        what_en="Stitches ALL your selected highlights in order into ONE single compilation Short MP4 file.",
        what_vi="Ghép nối TẤT CẢ các pha bạn đã chọn theo đúng thứ tự thành 1 tệp Video Ngắn tổng hợp duy nhất.",
        best_for_en="Match highlight reels (e.g. 'Top 5 Smashes of the Match' in one 30–45s video).",
        best_for_vi="Làm video tổng hợp 'Top pha hay nhất trận' trong 1 video duy nhất 25–45 giây.",
    ),
    FeatureDemoSpec(
        demo_id="per_candidate",
        category="pacing",
        title_en="Per Candidate",
        title_vi="Mỗi pha 1 video riêng (Per Candidate)",
        what_en="Exports each selected highlight as its own separate MP4 file (Short #1, Short #2, Short #3…).",
        what_vi="Xuất mỗi pha nổi bật bạn đã tích chọn thành 1 tệp MP4 độc lập (Video #1, Video #2, Video #3…).",
        best_for_en="Batch posting individual 6–15s highlight clips across multiple days on TikTok / Shorts / Reels.",
        best_for_vi="Tạo hàng loạt clip ngắn 6–15 giây để đăng dần từng pha lên TikTok / Shorts / Reels.",
    ),
    FeatureDemoSpec(
        demo_id="multiple_shorts",
        category="pacing",
        title_en="Multiple Shorts",
        title_vi="Chia nhiều Video Ngắn (Multiple Shorts)",
        what_en="Automatically packs your highlights into multiple Shorts near your Target Duration (e.g. 25–30s each) without cutting mid-rally.",
        what_vi="Tự động gom các pha thành nhiều Video Ngắn sát với 'Thời lượng mục tiêu' (vd 25–30s/video) mà không cắt ngang pha bóng.",
        best_for_en="Long 60-minute matches with 15+ highlights: turn one full match into 3–5 well-paced Shorts automatically!",
        best_for_vi="Trận dài 60 phút có 15+ pha hay: tự chia thành 3–5 Video Ngắn đều nhịp, tối ưu thời lượng đăng Shorts!",
    ),
    # Slow-mo & Zoom (Screenshot 3)
    FeatureDemoSpec(
        demo_id="slowmo_off",
        category="motion",
        title_en="Slow-mo: off",
        title_vi="Quay chậm: Tắt (Slow-mo: off)",
        what_en="Plays every clip at natural 1.0x real-time speed with zero speed changes.",
        what_vi="Giữ nguyên tốc độ thực 1.0x cho toàn bộ video, không làm chậm bất kỳ đoạn nào.",
        best_for_en="Clean documentary/broadcast clips or fast hyper-edit reels where constant tempo is desired.",
        best_for_vi="Video phong cách truyền hình gọn sạch hoặc dựng nhịp nhanh dứt khoát không cần làm chậm.",
    ),
    FeatureDemoSpec(
        demo_id="slowmo_peak_only",
        category="motion",
        title_en="Slow-mo: peak_only",
        title_vi="Quay chậm: Chỉ pha đỉnh nhất (peak_only)",
        what_en="Applies smooth slow motion ONLY to the single highest-ranked impact moment in the Short, keeping all other clips at 1.0x.",
        what_vi="Chỉ làm chậm mượt đúng 1 khoảnh khắc đỉnh cao nhất (điểm cao nhất) trong Video Ngắn; mọi đoạn còn lại chạy 1.0x bình thường.",
        best_for_en="Highlighting ONE epic smash, dunk, or goal without making the whole video feel sluggish.",
        best_for_vi="Nhấn mạnh duy nhất 1 cú đập cầu / ghi bàn đẹp nhất mà không làm toàn bộ video bị lê thê.",
    ),
    FeatureDemoSpec(
        demo_id="slowmo_selective",
        category="motion",
        title_en="Slow-mo: selective",
        title_vi="Quay chậm: Chọn lọc pha nổi bật (selective)",
        what_en="Selectively slows down the top 1–2 highest-scoring peak windows (never every single clip) with matched audio tempo.",
        what_vi="Chọn lọc làm chậm 1–2 pha điểm cao nhất (không áp dụng tràn lan lên mọi đoạn), đồng bộ tốc độ âm thanh đi kèm.",
        best_for_en="Cinematic sports compilations with 2–3 dramatic hero moments.",
        best_for_vi="Video tổng hợp phong cách điện ảnh có 2–3 khoảnh khắc cao trào nổi bật.",
    ),
    FeatureDemoSpec(
        demo_id="zoom_demo",
        category="motion",
        title_en="Zoom: off / subtle / moderate / strong",
        title_vi="Phóng cận (Zoom): Tắt / Nhẹ / Vừa / Mạnh",
        what_en="Smoothly punches in (1.08x subtle, 1.15x moderate, 1.24x strong) during top peak moments to add impact, then eases back out.",
        what_vi="Phóng cận mượt vào chủ thể đúng lúc cao trào (Nhẹ 1.08x, Vừa 1.15x, Mạnh 1.24x) để tăng độ kịch tính rồi trả khung về lại.",
        best_for_en="Adding viral energy to smashes, celebrations, or key shots without obstructing the court.",
        best_for_vi="Tạo điểm nhấn bắt mắt kiểu Viral cho cú đánh quyết định hoặc pha ăn mừng mà không che khuất sân.",
    ),
)


def short_hint_for(key: str) -> str:
    """Return a concise one-line localized definition for inline UI helper banners."""
    for spec in FEATURE_DEMOS:
        if spec.demo_id == key:
            return f"{spec.title()}: {spec.what()}"
    return ""


class StickManDemoCanvas(QWidget):
    """30fps QPainter stick-man simulator showing 16:9 Source -> 9:16 Short live."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(560, 290)
        self._demo_id = "smart_track"
        self._phase = 0.0  # 0.0 .. 1.0 looping animation clock
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def set_demo(self, demo_id: str) -> None:
        self._demo_id = demo_id
        self._phase = 0.0
        self.update()

    def _tick(self) -> None:
        step = 0.008
        if self._demo_id == "slowmo_peak_only" and 0.42 <= self._phase <= 0.68:
            step = 0.003  # genuinely slows the stick-man mid-smash!
        elif self._demo_id == "slowmo_selective" and (0.28 <= self._phase <= 0.46 or 0.66 <= self._phase <= 0.84):
            step = 0.0035
        self._phase = (self._phase + step) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#0f172a"))

        if self._demo_id in {"smart_track", "center_crop", "fit_background", "broadcast_aware", "manual"}:
            self._paint_framing_demo(p)
        elif self._demo_id in {"combined", "per_candidate", "multiple_shorts"}:
            self._paint_pacing_demo(p)
        else:
            self._paint_motion_demo(p)
        p.end()

    # ------------------------------------------------------------------
    # Stick-man drawing primitives
    # ------------------------------------------------------------------
    @staticmethod
    def _draw_court(p: QPainter, rect: QRectF) -> None:
        p.fillRect(rect, QColor("#134e4a"))
        # Court floor
        floor_y = rect.bottom() - rect.height() * 0.22
        p.fillRect(QRectF(rect.left(), floor_y, rect.width(), rect.bottom() - floor_y), QColor("#0f766e"))
        p.setPen(QPen(QColor("#99f6e4"), 1.5))
        p.drawLine(QPointF(rect.left() + 8, floor_y + 12), QPointF(rect.right() - 8, floor_y + 12))
        # Net in center
        net_x = rect.center().x()
        p.setPen(QPen(QColor("#e2e8f0"), 2.0))
        p.drawLine(QPointF(net_x, floor_y - rect.height() * 0.25), QPointF(net_x, floor_y + 12))

    @staticmethod
    def _draw_stick_man(
        p: QPainter,
        x: float,
        foot_y: float,
        scale: float,
        *,
        color: str = "#f8fafc",
        smash_pose: float = 0.0,
        facing: float = 1.0,
        run_cycle: float = 0.0,
    ) -> None:
        """Draw an expressive animated stick-man athlete with racket."""
        p.setPen(QPen(QColor(color), max(2.0, 2.6 * scale), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        jump_lift = math.sin(max(0.0, min(1.0, smash_pose)) * math.pi) * 26.0 * scale
        hip_y = foot_y - 26.0 * scale - jump_lift
        shoulder_y = hip_y - 24.0 * scale
        head_r = 7.5 * scale

        # Head
        p.drawEllipse(QPointF(x, shoulder_y - head_r - 2.0 * scale), head_r, head_r)
        # Torso
        p.drawLine(QPointF(x, shoulder_y), QPointF(x, hip_y))
        # Legs (animated stride)
        stride = math.sin(run_cycle * math.pi * 6.0) * 11.0 * scale
        p.drawLine(QPointF(x, hip_y), QPointF(x - stride, foot_y - jump_lift * 0.85))
        p.drawLine(QPointF(x, hip_y), QPointF(x + stride, foot_y - jump_lift * 0.7))
        # Back balance arm
        p.drawLine(QPointF(x, shoulder_y + 3 * scale), QPointF(x - facing * 13 * scale, shoulder_y + 13 * scale))
        # Racket arm (swings overhead during smash)
        swing_angle = -0.3 - smash_pose * 1.4
        hand_x = x + facing * math.cos(swing_angle) * 18 * scale
        hand_y = shoulder_y + math.sin(swing_angle) * 18 * scale
        p.drawLine(QPointF(x, shoulder_y + 2 * scale), QPointF(hand_x, hand_y))
        # Racket shaft + oval head
        p.setPen(QPen(QColor("#facc15"), max(1.5, 2.0 * scale)))
        tip_x = hand_x + facing * math.cos(swing_angle - 0.35) * 15 * scale
        tip_y = hand_y + math.sin(swing_angle - 0.35) * 15 * scale
        p.drawLine(QPointF(hand_x, hand_y), QPointF(tip_x, tip_y))
        p.drawEllipse(QPointF(tip_x, tip_y), 5.0 * scale, 7.0 * scale)

    @staticmethod
    def _draw_shuttle(p: QPainter, x: float, y: float, scale: float = 1.0) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#fef08a"))
        p.drawEllipse(QPointF(x, y), 4.5 * scale, 4.5 * scale)

    # ------------------------------------------------------------------
    # Tab 1: Framing Modes (16:9 Source -> 9:16 Vertical Short)
    # ------------------------------------------------------------------
    def _paint_framing_demo(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        vi = get_language() == "vi"

        src_rect = QRectF(18, 34, w * 0.56, h - 54)
        out_h = h - 54
        out_w = out_h * 9.0 / 16.0
        out_rect = QRectF(w - out_w - 26, 34, out_w, out_h)

        # Headers
        p.setPen(QColor("#cbd5e1"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(QRectF(src_rect.left(), 8, src_rect.width(), 20), Qt.AlignmentFlag.AlignCenter,
                   "Video gốc 16:9 (Sân ngang)" if vi else "Original 16:9 Source")
        p.drawText(QRectF(out_rect.left() - 20, 8, out_rect.width() + 40, 20), Qt.AlignmentFlag.AlignCenter,
                   "Short 9:16 xuất ra" if vi else "Exported 9:16 Short")

        # Animated stick-man actor position (normalized 0.16 .. 0.84)
        t = self._phase
        actor_nx = 0.18 + 0.64 * (0.5 - 0.5 * math.cos(t * 2.0 * math.pi))
        smash = max(0.0, math.sin(t * 4.0 * math.pi))
        opp_nx = 0.82 - 0.12 * math.sin(t * 2.0 * math.pi)
        shuttle_nx = actor_nx + (opp_nx - actor_nx) * ((t * 2.0) % 1.0)
        shuttle_ny = 0.42 - 0.24 * math.sin(((t * 2.0) % 1.0) * math.pi)

        # Draw 16:9 source court + 2 stick-men + scoreboard
        p.save()
        p.setClipRect(src_rect)
        self._draw_court(p, src_rect)
        foot_y = src_rect.bottom() - src_rect.height() * 0.16
        self._draw_stick_man(p, src_rect.left() + actor_nx * src_rect.width(), foot_y, 0.95, color="#38bdf8", smash_pose=smash, facing=1.0, run_cycle=t)
        self._draw_stick_man(p, src_rect.left() + opp_nx * src_rect.width(), foot_y, 0.88, color="#f472b6", smash_pose=0.2, facing=-1.0, run_cycle=t + 0.3)
        self._draw_shuttle(p, src_rect.left() + shuttle_nx * src_rect.width(), src_rect.top() + shuttle_ny * src_rect.height())

        # Corner scoreboard (visible for Broadcast Aware)
        sb_rect = QRectF(src_rect.left() + 8, src_rect.top() + 8, 86, 22)
        if self._demo_id == "broadcast_aware":
            p.fillRect(sb_rect, QColor("#020617"))
            p.setPen(QPen(QColor("#22c55e"), 1.5, Qt.PenStyle.DotLine))
            p.drawRect(sb_rect)
            p.setPen(QColor("#facc15"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.drawText(sb_rect, Qt.AlignmentFlag.AlignCenter, "SCORE 21-19")

        # Compute crop window center_x in normalized 0..1
        crop_w = src_rect.height() * (9.0 / 16.0)
        half_nw = (crop_w / src_rect.width()) / 2.0
        if self._demo_id == "smart_track":
            crop_cx = max(half_nw, min(1.0 - half_nw, actor_nx))
        elif self._demo_id == "center_crop":
            crop_cx = 0.5
        elif self._demo_id == "broadcast_aware":
            # Keep corner scoreboard inside the yellow crop!
            max_cx_for_sb = half_nw + 0.04
            crop_cx = max(half_nw, min(max_cx_for_sb, actor_nx))
        elif self._demo_id == "manual":
            # Smooth linear glide between 2 user keyframes (0.28 -> 0.72)
            kf_t = 0.5 - 0.5 * math.cos(t * 2.0 * math.pi)
            crop_cx = 0.28 + 0.44 * kf_t
        else:
            crop_cx = 0.5

        if self._demo_id != "fit_background":
            crop_left = src_rect.left() + (crop_cx - half_nw) * src_rect.width()
            crop_box_rect = QRectF(crop_left, src_rect.top(), crop_w, src_rect.height())
            # Dim outside crop
            p.fillRect(QRectF(src_rect.left(), src_rect.top(), max(0.0, crop_box_rect.left() - src_rect.left()), src_rect.height()), QColor(0, 0, 0, 120))
            p.fillRect(QRectF(crop_box_rect.right(), src_rect.top(), max(0.0, src_rect.right() - crop_box_rect.right()), src_rect.height()), QColor(0, 0, 0, 120))
            p.setPen(QPen(QColor("#facc15"), 2.5))
            p.drawRect(crop_box_rect)
            if self._demo_id == "manual":
                # Draw keyframe path and diamonds
                p.setPen(QPen(QColor("#38bdf8"), 1.5, Qt.PenStyle.DashLine))
                ky = src_rect.center().y()
                p.drawLine(QPointF(src_rect.left() + 0.28 * src_rect.width(), ky), QPointF(src_rect.left() + 0.72 * src_rect.width(), ky))
                p.setBrush(QColor("#38bdf8"))
                for knx in (0.28, 0.72):
                    kx = src_rect.left() + knx * src_rect.width()
                    p.drawEllipse(QPointF(kx, ky), 5, 5)
        else:
            p.setPen(QPen(QColor("#facc15"), 2.0))
            p.drawRect(src_rect.adjusted(1, 1, -1, -1))
        p.restore()

        # Arrow from Source -> Output
        arrow_x1 = src_rect.right() + 10
        arrow_x2 = out_rect.left() - 10
        ay = src_rect.center().y()
        p.setPen(QPen(QColor("#94a3b8"), 2.5))
        p.drawLine(QPointF(arrow_x1, ay), QPointF(arrow_x2, ay))
        p.drawLine(QPointF(arrow_x2 - 8, ay - 6), QPointF(arrow_x2, ay))
        p.drawLine(QPointF(arrow_x2 - 8, ay + 6), QPointF(arrow_x2, ay))

        # Draw 9:16 Exported Short preview!
        p.save()
        p.setClipRect(out_rect)
        if self._demo_id == "fit_background":
            # Blurred background bars + full horizontal court centered!
            p.fillRect(out_rect, QColor("#115e59"))
            p.setPen(QColor("#5eead4"))
            p.setFont(QFont("Segoe UI", 7))
            p.drawText(QRectF(out_rect.left(), out_rect.top() + 10, out_rect.width(), 18), Qt.AlignmentFlag.AlignCenter,
                       "Nền mờ" if vi else "Blur fill")
            p.drawText(QRectF(out_rect.left(), out_rect.bottom() - 28, out_rect.width(), 18), Qt.AlignmentFlag.AlignCenter,
                       "Nền mờ" if vi else "Blur fill")
            mid_h = out_rect.width() * 9.0 / 16.0
            mid_rect = QRectF(out_rect.left(), out_rect.center().y() - mid_h / 2.0, out_rect.width(), mid_h)
            self._draw_court(p, mid_rect)
            mfy = mid_rect.bottom() - mid_rect.height() * 0.18
            self._draw_stick_man(p, mid_rect.left() + actor_nx * mid_rect.width(), mfy, 0.44, color="#38bdf8", smash_pose=smash, facing=1.0, run_cycle=t)
            self._draw_stick_man(p, mid_rect.left() + opp_nx * mid_rect.width(), mfy, 0.42, color="#f472b6", smash_pose=0.2, facing=-1.0, run_cycle=t + 0.3)
            self._draw_shuttle(p, mid_rect.left() + shuttle_nx * mid_rect.width(), mid_rect.top() + shuttle_ny * mid_rect.height(), 0.6)
        else:
            # Project the exact cropped slice into the 9:16 box!
            self._draw_court(p, out_rect)
            foot_y_out = out_rect.bottom() - out_rect.height() * 0.16
            rel_actor = (actor_nx - (crop_cx - half_nw)) / max(0.01, 2.0 * half_nw)
            rel_opp = (opp_nx - (crop_cx - half_nw)) / max(0.01, 2.0 * half_nw)
            rel_sh = (shuttle_nx - (crop_cx - half_nw)) / max(0.01, 2.0 * half_nw)
            self._draw_stick_man(p, out_rect.left() + rel_actor * out_rect.width(), foot_y_out, 0.95, color="#38bdf8", smash_pose=smash, facing=1.0, run_cycle=t)
            self._draw_stick_man(p, out_rect.left() + rel_opp * out_rect.width(), foot_y_out, 0.88, color="#f472b6", smash_pose=0.2, facing=-1.0, run_cycle=t + 0.3)
            self._draw_shuttle(p, out_rect.left() + rel_sh * out_rect.width(), out_rect.top() + shuttle_ny * out_rect.height())
            if self._demo_id == "broadcast_aware":
                sb_out = QRectF(out_rect.left() + 6, out_rect.top() + 8, 78, 20)
                p.fillRect(sb_out, QColor("#020617"))
                p.setPen(QPen(QColor("#22c55e"), 1.5))
                p.drawRect(sb_out)
                p.setPen(QColor("#facc15"))
                p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
                p.drawText(sb_out, Qt.AlignmentFlag.AlignCenter, "SCORE 21-19")
        p.restore()
        p.setPen(QPen(QColor("#64748b"), 2))
        p.drawRect(out_rect)

    # ------------------------------------------------------------------
    # Tab 2: Output Modes / Pacing
    # ------------------------------------------------------------------
    def _paint_pacing_demo(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        vi = get_language() == "vi"
        t = self._phase
        slide = min(1.0, t * 1.6)

        p.setPen(QColor("#e2e8f0"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(QRectF(16, 10, w - 32, 20), Qt.AlignmentFlag.AlignLeft,
                   "Các pha nổi bật bạn đã chọn từ trận đấu:" if vi else "Your selected highlight clips:")

        # Draw 4 source clip blocks at top
        clip_colors = ("#38bdf8", "#a78bfa", "#34d399", "#fb923c")
        clip_labels = ("Pha 1 (9s)", "Pha 2 (11s)", "Pha 3 (8s)", "Pha 4 (12s)") if vi else ("Clip 1 (9s)", "Clip 2 (11s)", "Clip 3 (8s)", "Clip 4 (12s)")
        cw = (w - 80) / 4.0
        for idx in range(4):
            r = QRectF(20 + idx * (cw + 12), 38, cw, 54)
            p.fillRect(r, QColor(clip_colors[idx]))
            p.setPen(QColor("#0f172a"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.drawText(r.adjusted(4, 4, -4, -22), Qt.AlignmentFlag.AlignCenter, clip_labels[idx])
            # Mini stick-man icon inside each clip!
            self._draw_stick_man(p, r.center().x(), r.bottom() - 4, 0.36, color="#0f172a", smash_pose=(idx % 2) * 0.6, run_cycle=t + idx * 0.2)

        # Animated flow arrow
        p.setPen(QPen(QColor("#facc15"), 2.5))
        p.drawLine(QPointF(w / 2, 100), QPointF(w / 2, 128))
        p.drawLine(QPointF(w / 2 - 7, 120), QPointF(w / 2, 128))
        p.drawLine(QPointF(w / 2 + 7, 120), QPointF(w / 2, 128))

        # Draw output MP4 files based on mode
        out_y = 142
        if self._demo_id == "combined":
            box = QRectF(w * 0.14, out_y, w * 0.72, 118)
            p.fillRect(box, QColor("#1e293b"))
            p.setPen(QPen(QColor("#facc15"), 2.2))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(QColor("#f8fafc"))
            p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            p.drawText(QRectF(box.left(), box.top() + 8, box.width(), 22), Qt.AlignmentFlag.AlignCenter,
                       "short_001.mp4 — 1 Video Ngắn duy nhất (40 giây)" if vi else "short_001.mp4 — 1 Combined Short (40s)")
            seg_w = (box.width() - 32) / 4.0
            for idx in range(4):
                sr = QRectF(box.left() + 16 + idx * seg_w, box.top() + 44 + (1.0 - slide) * 18, seg_w - 4, 52)
                p.fillRect(sr, QColor(clip_colors[idx]))
                p.setPen(QColor("#0f172a"))
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                p.drawText(sr, Qt.AlignmentFlag.AlignCenter, f"#{idx + 1}")
        elif self._demo_id == "per_candidate":
            bw = (w - 84) / 4.0
            for idx in range(4):
                box = QRectF(20 + idx * (bw + 14), out_y + (1.0 - slide) * 14, bw, 118)
                p.fillRect(box, QColor("#1e293b"))
                p.setPen(QPen(QColor(clip_colors[idx]), 2.2))
                p.drawRoundedRect(box, 8, 8)
                p.setPen(QColor("#f8fafc"))
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                p.drawText(QRectF(box.left(), box.top() + 8, box.width(), 22), Qt.AlignmentFlag.AlignCenter, f"short_00{idx + 1}.mp4")
                inner = box.adjusted(10, 38, -10, -14)
                p.fillRect(inner, QColor(clip_colors[idx]))
                p.setPen(QColor("#0f172a"))
                p.drawText(inner, Qt.AlignmentFlag.AlignCenter, clip_labels[idx])
        else:  # multiple_shorts
            groups = (
                ("short_001.mp4 (~20s)", [0, 1]),
                ("short_002.mp4 (~20s)", [2, 3]),
            )
            bw = (w - 70) / 2.0
            for g_idx, (title, idxs) in enumerate(groups):
                box = QRectF(22 + g_idx * (bw + 26), out_y + (1.0 - slide) * 14, bw, 118)
                p.fillRect(box, QColor("#1e293b"))
                p.setPen(QPen(QColor("#34d399"), 2.2))
                p.drawRoundedRect(box, 10, 10)
                p.setPen(QColor("#f8fafc"))
                p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                p.drawText(QRectF(box.left(), box.top() + 8, box.width(), 22), Qt.AlignmentFlag.AlignCenter, title)
                sw = (box.width() - 28) / len(idxs)
                for k, c_idx in enumerate(idxs):
                    sr = QRectF(box.left() + 12 + k * (sw + 4), box.top() + 42, sw - 2, 58)
                    p.fillRect(sr, QColor(clip_colors[c_idx]))
                    p.setPen(QColor("#0f172a"))
                    p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                    p.drawText(sr, Qt.AlignmentFlag.AlignCenter, clip_labels[c_idx])

    # ------------------------------------------------------------------
    # Tab 3: Slow-Mo & Zoom
    # ------------------------------------------------------------------
    def _paint_motion_demo(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        vi = get_language() == "vi"
        t = self._phase

        stage = QRectF(20, 34, w - 40, h - 86)
        in_peak = 0.42 <= t <= 0.68
        in_sel = (0.28 <= t <= 0.46) or (0.66 <= t <= 0.84)

        zoom_factor = 1.0
        if self._demo_id == "zoom_demo" and in_peak:
            prog = (t - 0.42) / 0.26
            zoom_factor = 1.0 + 0.24 * (1.0 - abs(2.0 * prog - 1.0))

        p.save()
        p.setClipRect(stage)
        if zoom_factor > 1.001:
            cx, cy = stage.center().x(), stage.center().y()
            p.translate(cx, cy)
            p.scale(zoom_factor, zoom_factor)
            p.translate(-cx, -cy)

        self._draw_court(p, stage)
        foot_y = stage.bottom() - stage.height() * 0.16
        # Stick-man runs in and jumps for a dramatic smash right at t=0.55!
        smash_pose = max(0.0, math.sin(max(0.0, min(1.0, (t - 0.35) / 0.35)) * math.pi))
        actor_x = stage.left() + (0.22 + 0.50 * t) * stage.width()
        self._draw_stick_man(p, actor_x, foot_y, 1.25, color="#38bdf8", smash_pose=smash_pose, facing=1.0, run_cycle=t)
        sh_x = actor_x + 34 + (t - 0.55) * 160 if t > 0.55 else actor_x + 26
        sh_y = foot_y - 78 - smash_pose * 25 + max(0.0, (t - 0.55) * 180)
        self._draw_shuttle(p, sh_x, sh_y, 1.25)

        # Impact starburst during peak
        if 0.48 <= t <= 0.62:
            p.setPen(QPen(QColor("#facc15"), 2.0))
            for ang in range(0, 360, 45):
                rad = math.radians(ang)
                p.drawLine(
                    QPointF(sh_x + math.cos(rad) * 8, sh_y + math.sin(rad) * 8),
                    QPointF(sh_x + math.cos(rad) * 20, sh_y + math.sin(rad) * 20),
                )
        p.restore()
        p.setPen(QPen(QColor("#475569"), 2))
        p.drawRect(stage)

        # Speed / Zoom badge at top
        badge = "1.0x"
        badge_color = "#94a3b8"
        if self._demo_id == "slowmo_peak_only" and in_peak:
            badge = "0.5x QUAY CHẬM PHA ĐỈNH!" if vi else "0.5x PEAK SLOW-MO!"
            badge_color = "#facc15"
        elif self._demo_id == "slowmo_selective" and in_sel:
            badge = "0.65x QUAY CHẬM CHỌN LỌC" if vi else "0.65x SELECTIVE SLOW-MO"
            badge_color = "#38bdf8"
        elif self._demo_id == "zoom_demo":
            badge = f"ZOOM {zoom_factor:.2f}x"
            badge_color = "#facc15" if zoom_factor > 1.03 else "#94a3b8"

        p.setPen(QColor(badge_color))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        p.drawText(QRectF(20, 8, w - 40, 22), Qt.AlignmentFlag.AlignCenter, badge)

        # Timeline progress bar showing where Slow-mo / Zoom triggers
        bar = QRectF(20, h - 38, w - 40, 22)
        p.fillRect(bar, QColor("#1e293b"))
        if self._demo_id in {"slowmo_peak_only", "zoom_demo"}:
            hl = QRectF(bar.left() + 0.42 * bar.width(), bar.top(), 0.26 * bar.width(), bar.height())
            p.fillRect(hl, QColor("#ca8a04"))
        elif self._demo_id == "slowmo_selective":
            for s0, s1 in ((0.28, 0.46), (0.66, 0.84)):
                hl = QRectF(bar.left() + s0 * bar.width(), bar.top(), (s1 - s0) * bar.width(), bar.height())
                p.fillRect(hl, QColor("#0284c7"))
        playhead_x = bar.left() + t * bar.width()
        p.setPen(QPen(QColor("#f8fafc"), 2.5))
        p.drawLine(QPointF(playhead_x, bar.top() - 2), QPointF(playhead_x, bar.bottom() + 2))
        p.setPen(QColor("#cbd5e1"))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(bar, Qt.AlignmentFlag.AlignCenter,
                   "Vùng màu = nơi hiệu ứng kích hoạt" if vi else "Highlighted zone = where the effect triggers")


class VisualGuideDialog(QDialog):
    """Bilingual interactive Stick-Man Visual Guide explaining Framing, Output Modes, Slow-Mo & Zoom."""

    def __init__(self, initial_tab: str = "framing", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Visual Guide — How Each Setting Works")
        self.resize(860, 560)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self._lists: dict[str, QListWidget] = {}
        self._specs_by_id = {spec.demo_id: spec for spec in FEATURE_DEMOS}

        self.canvas = StickManDemoCanvas(self)
        self.what_label = QLabel("")
        self.what_label.setWordWrap(True)
        self.what_label.setStyleSheet("font-size: 13px; color: #111827;")
        self.best_label = QLabel("")
        self.best_label.setWordWrap(True)
        self.best_label.setStyleSheet("font-size: 12px; color: #0f766e;")

        body = QHBoxLayout()
        for cat, label in (
            ("framing", "Framing Modes"),
            ("pacing", "Output Modes & Pacing"),
            ("motion", "Slow-Mo & Zoom"),
        ):
            lst = QListWidget()
            lst.setProperty("_i18n_skip", True)
            for spec in FEATURE_DEMOS:
                if spec.category == cat:
                    item = QListWidgetItem(spec.title())
                    item.setData(Qt.ItemDataRole.UserRole, spec.demo_id)
                    lst.addItem(item)
            lst.currentItemChanged.connect(self._demo_selected)
            self._lists[cat] = lst
            self.tabs.addTab(lst, label)
        self.tabs.currentChanged.connect(self._tab_changed)
        body.addWidget(self.tabs, 2)

        right = QVBoxLayout()
        right.addWidget(self.canvas, 3)
        right.addWidget(self.what_label)
        right.addWidget(self.best_label)
        body.addLayout(right, 4)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        translate_widget_tree(self)
        tab_order = ("framing", "pacing", "motion")
        idx = tab_order.index(initial_tab) if initial_tab in tab_order else 0
        self.tabs.setCurrentIndex(idx)
        self._tab_changed(idx)
        self.canvas.start()

    def _tab_changed(self, idx: int) -> None:
        cat = ("framing", "pacing", "motion")[max(0, min(2, idx))]
        lst = self._lists[cat]
        if lst.currentRow() < 0 and lst.count() > 0:
            lst.setCurrentRow(0)
        else:
            self._demo_selected(lst.currentItem(), None)

    def _demo_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        spec = self._specs_by_id.get(str(current.data(Qt.ItemDataRole.UserRole)))
        if spec is None:
            return
        self.canvas.set_demo(spec.demo_id)
        vi = get_language() == "vi"
        what_hdr = "Nó là gì:" if vi else "What it is:"
        best_hdr = "Khi nào nên dùng:" if vi else "Best for:"
        self.what_label.setText(f"<b>{what_hdr}</b> {spec.what()}")
        self.best_label.setText(f"<b>{best_hdr}</b> {spec.best_for()}")

    def accept(self) -> None:
        self.canvas.stop()
        super().accept()

    def reject(self) -> None:
        self.canvas.stop()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.canvas.stop()
        event.accept()
