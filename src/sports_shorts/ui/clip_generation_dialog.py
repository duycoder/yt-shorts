"""Candidate ordering, export settings, and in-app preview for Phase 3."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.app.clip_worker import ClipWorker
from sports_shorts.clips.models import (
    MotionInterpolationMode,
    OutputMode,
    OverlapHandling,
    RenderConfig,
    RenderOutput,
)
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.clips.service import RenderResult
from sports_shorts.composition.models import CompositionConfig
from sports_shorts.composition.policies import apply_policy_defaults
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import get_language, tr, translate_widget_tree
from sports_shorts.editing.models import EditPlan
from sports_shorts.editing.repository import EditPlanRepository
from sports_shorts.styles.applicator import apply_style_to_configs
from sports_shorts.styles.models import StyleProfile
from sports_shorts.styles.registry import StyleRegistry
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.rally_hud.config import ProgressBarMode, RallyHudConfig


_PROGRESS_BAR_STYLE = (
    "QProgressBar {"
    "  border: 1px solid #bae6fd;"
    "  border-radius: 8px;"
    "  background-color: #f0f9ff;"
    "  text-align: center;"
    "  color: #0f172a;"
    "  font-weight: 600;"
    "  min-height: 22px;"
    "}"
    "QProgressBar::chunk {"
    "  background-color: #0284c7;"
    "  border-radius: 7px;"
    "}"
)

_STATUS_STYLES: dict[str, str] = {
    "info": "color: #374151; padding: 4px 2px;",
    "working": (
        "color: #0369a1; background: #f0f9ff; border: 1px solid #bae6fd;"
        " border-radius: 6px; padding: 6px 10px; font-weight: 500;"
    ),
    "success": (
        "color: #166534; background: #f0fdf4; border: 1px solid #bbf7d0;"
        " border-radius: 6px; padding: 6px 10px; font-weight: 500;"
    ),
    "warning": (
        "color: #92400e; background: #fffbeb; border: 1px solid #fde68a;"
        " border-radius: 6px; padding: 6px 10px;"
    ),
    "error": (
        "color: #991b1b; background: #fef2f2; border: 1px solid #fecaca;"
        " border-radius: 6px; padding: 6px 10px;"
    ),
}

_HELP_BUTTON_STYLE = (
    "QPushButton {"
    "  border: 1px solid #93c5fd;"
    "  border-radius: 12px;"
    "  background-color: #eff6ff;"
    "  color: #1d4ed8;"
    "  font-weight: 700;"
    "  font-size: 12px;"
    "  padding: 0px;"
    "}"
    "QPushButton:hover {"
    "  background-color: #dbeafe;"
    "  border-color: #3b82f6;"
    "}"
    "QPushButton:pressed {"
    "  background-color: #bfdbfe;"
    "}"
)

_ADVANCED_TOGGLE_STYLE = (
    "QPushButton {"
    "  text-align: left;"
    "  border: 1px solid #e2e8f0;"
    "  border-radius: 6px;"
    "  background-color: #f8fafc;"
    "  color: #334155;"
    "  padding: 5px 10px;"
    "  font-weight: 600;"
    "}"
    "QPushButton:hover {"
    "  background-color: #f1f5f9;"
    "  border-color: #cbd5e1;"
    "}"
)

_ADVANCED_FRAME_STYLE = (
    "QFrame#advancedTimingContainer {"
    "  border: 1px solid #e2e8f0;"
    "  border-radius: 6px;"
    "  background-color: #f8fafc;"
    "}"
)

# Each entry maps setting_key -> {"en": (title, tooltip, details), "vi": (title, tooltip, details)}
SETTING_HELP_DOCS: dict[str, dict[str, tuple[str, str, str]]] = {
    "output_mode": {
        "en": (
            "Output mode",
            "Choose whether to merge selected highlights into 1 MP4, export 1 MP4 per highlight, or pack into multiple Shorts.",
            "Controls how your checked highlights become MP4 files:\n\n"
            "• Combine selected: joins all checked highlights in order into ONE single MP4 video.\n"
            "• One per highlight: exports each checked highlight as its own separate MP4 file (e.g., 8 rallies → 8 MP4s).\n"
            "• Multiple Shorts: automatically packs highlights into multiple Shorts near your 'Target duration' (e.g., 30s or 60s each).",
        ),
        "vi": (
            "Chế độ xuất",
            "Chọn xuất gộp thành 1 video, tách mỗi pha thành 1 file riêng, hoặc chia thành nhiều Video Ngắn theo thời lượng.",
            "Quyết định các pha bạn đã tích chọn sẽ được xuất thành bao nhiêu tệp MP4:\n\n"
            "• Gộp các đoạn đã chọn: ghép tất cả các pha đã chọn theo đúng thứ tự thành 1 tệp MP4 duy nhất.\n"
            "• Mỗi pha một video: xuất riêng từng pha thành từng tệp MP4 độc lập (ví dụ chọn 8 pha → ra 8 tệp MP4).\n"
            "• Chia nhiều Video Ngắn: tự gom các pha thành nhiều tệp Video Ngắn sao cho mỗi tệp gần mức 'Thời lượng mục tiêu' (ví dụ 30s hoặc 60s/video).",
        ),
    },
    "keep_exact_timings": {
        "en": (
            "Keep exact selected clips",
            "When checked, exports your checked highlights with their exact start/end times and hides advanced min/max/roll limits.",
            "What it does:\n"
            "• Keeps every checked highlight at its EXACT start and end timestamp — no automatic cutting to 30s, no automatic stretching, and no extra padding.\n"
            "• Hides advanced timing limits so you can focus purely on Style, Framing (9:16), and Effects.\n\n"
            "Recommended: Keep this ON when you have already picked the exact rallies/highlights you want to export. "
            "Turn it OFF only if you want the app to auto-trim long clips, expand short clips, or add Pre-roll / Post-roll seconds.",
        ),
        "vi": (
            "Giữ nguyên mốc pha đã chọn",
            "Khi bật, ứng dụng xuất đúng thời gian bắt đầu–kết thúc bạn đã chọn (không tự cắt/nới) để bạn chỉ cần tập trung vào Hiệu ứng.",
            "Tác dụng:\n"
            "• Giữ nguyên chính xác mốc Bắt đầu – Kết thúc của từng pha bạn đã chọn: KHÔNG bị tự cắt bớt khi pha dài hơn 30 giây, KHÔNG tự nới rộng, KHÔNG cộng thêm đệm.\n"
            "• Ẩn bớt các thông số thời lượng kỹ thuật để bạn chỉ tập trung chỉnh Phong cách dựng, Khung hình dọc (9:16) và Hiệu ứng · phụ đề.\n\n"
            "Khuyên dùng: Luôn bật tùy chọn này khi bạn đã duyệt xong các pha cần xuất. Chỉ cần tắt khi bạn muốn phần mềm tự cắt bớt pha quá dài hoặc tự cộng thêm giây đệm trước/sau.",
        ),
    },
    "target_duration": {
        "en": (
            "Target duration",
            "Used only in 'Multiple Shorts' mode: approximate target length for each packed Short MP4.",
            "What it is:\n"
            "Only applies when Output mode is 'Multiple Shorts'. It tells the app roughly how long each packed Short should be.\n\n"
            "Example:\n"
            "If you picked 10 highlights (5s each) and set Target duration to 15s, the app packs 3 highlights per file → 4 Short MP4s.\n\n"
            "Note: A single rally longer than the target is kept whole as its own Short (never chopped in half).",
        ),
        "vi": (
            "Thời lượng mục tiêu",
            "Chỉ dùng khi chọn 'Chia nhiều Video Ngắn': độ dài mong muốn cho mỗi tệp Video Ngắn sau khi gom pha.",
            "Nó là gì:\n"
            "Chỉ có tác dụng khi 'Chế độ xuất' là 'Chia nhiều Video Ngắn'. Phần mềm sẽ tự gom các pha liên tiếp sao cho mỗi tệp MP4 gần đạt độ dài này.\n\n"
            "Ví dụ:\n"
            "Bạn chọn 10 pha (mỗi pha ~5 giây) và đặt Thời lượng mục tiêu là 15 giây → phần mềm tự đóng gói thành 4 tệp Video Ngắn (~15s/video).\n\n"
            "Lưu ý: Nếu 1 pha cầu đơn lẻ đã dài hơn mức mục tiêu, pha đó vẫn được giữ nguyên thành 1 video riêng chứ không bị cắt đôi.",
        ),
    },
    "min_segment": {
        "en": (
            "Minimum segment",
            "Shortest allowed length per highlight: clips shorter than this are automatically expanded equally before and after.",
            "What it is:\n"
            "The minimum duration allowed for each selected highlight.\n\n"
            "Example:\n"
            "If you selected a quick 2-second smash, and 'Minimum segment' is set to 5.0 s, the app automatically expands the clip by 1.5s before and 1.5s after so the exported segment is 5.0 s long.\n\n"
            "When to change:\n"
            "Leave at 1.0 s (or keep 'Keep exact selected clips' checked) so your chosen timestamps are never expanded.",
        ),
        "vi": (
            "Đoạn tối thiểu",
            "Độ dài ngắn nhất cho phép của mỗi pha: nếu pha bạn chọn ngắn hơn mức này, phần mềm sẽ tự nới rộng thêm đầu và cuối cho đủ.",
            "Nó là gì:\n"
            "Là độ dài NGẮN NHẤT bắt buộc của từng pha trước khi xuất.\n\n"
            "Ví dụ thực tế:\n"
            "Bạn chọn một cú đập cầu nhanh chỉ dài 2 giây, nhưng 'Đoạn tối thiểu' đang để 5.0 s → phần mềm sẽ tự động nới thêm 1.5 giây trước và 1.5 giây sau để kéo pha đó thành đủ 5.0 giây.\n\n"
            "Nên để bao nhiêu:\n"
            "Nếu bạn đã tự chọn chuẩn từng pha rồi, hãy để 1.0 s (hoặc cứ bật 'Giữ nguyên mốc pha đã chọn') để phần mềm không tự ý kéo dài clip.",
        ),
    },
    "max_segment": {
        "en": (
            "Maximum segment",
            "Longest allowed length per highlight: clips longer than this are center-trimmed down to this ceiling.",
            "What it is:\n"
            "The maximum duration allowed for a single selected highlight.\n\n"
            "Example:\n"
            "If you selected a thrilling 42-second badminton rally, and 'Maximum segment' is set to 30.0 s, the app automatically trims 6s off the start and 6s off the end to force it down to 30.0 s.\n\n"
            "When to change:\n"
            "Keep 'Keep exact selected clips' ON (no trimming up to 10 min), or raise this value above your longest rally if editing manually.",
        ),
        "vi": (
            "Đoạn tối đa",
            "Độ dài dài nhất cho phép của mỗi pha: nếu pha bạn chọn dài hơn mức này, phần mềm sẽ tự cắt bớt đầu và cuối cho gọn lại.",
            "Nó là gì:\n"
            "Là độ dài DÀI NHẤT cho phép của một pha đơn lẻ trước khi xuất.\n\n"
            "Ví dụ thực tế:\n"
            "Bạn chọn một pha cầu giằng co cực hay dài 42 giây, nhưng 'Đoạn tối đa' đang để 30.0 s → phần mềm sẽ tự cắt bớt 6 giây đầu và 6 giây cuối (giữ phần giữa) để ép xuống còn đúng 30.0 giây!\n\n"
            "Khuyên dùng:\n"
            "Hãy bật 'Giữ nguyên mốc pha đã chọn' (tự động giữ trọn mọi pha dài tới 10 phút) để không bao giờ bị cắt mất đầu/cuối pha cầu hay.",
        ),
    },
    "max_outputs": {
        "en": (
            "Maximum Shorts",
            "Safety cap on the maximum number of MP4 files created in a single export run (1–100).",
            "What it is:\n"
            "Limits how many separate MP4 files can be rendered in one batch (prevents accidentally rendering dozens of files).\n\n"
            "Example:\n"
            "If you pick 12 highlights in 'One per highlight' mode, Maximum Shorts must be at least 12 (the app auto-raises it for you when you switch to 'One per highlight' or keep 'Keep exact selected clips' ON).",
        ),
        "vi": (
            "Số Video Ngắn tối đa",
            "Giới hạn an toàn số lượng tệp MP4 tối đa được phép xuất trong 1 lần bấm (từ 1 đến 100 tệp).",
            "Nó là gì:\n"
            "Giới hạn trần số tệp MP4 được tạo ra trong một lần bấm 'Tạo Video Ngắn' (tránh trường hợp bấm nhầm xuất hàng chục file).\n\n"
            "Ví dụ:\n"
            "Nếu bạn chọn 12 pha ở chế độ 'Mỗi pha một video', mức này cần tối thiểu là 12 (phần mềm sẽ tự động nâng giùm bạn khi bật 'Giữ nguyên mốc pha đã chọn' hoặc chuyển sang 'Mỗi pha một video').",
        ),
    },
    "pre_roll": {
        "en": (
            "Pre-roll",
            "Extra seconds added BEFORE the start of every selected highlight (e.g., +1.0s to show the serve).",
            "What it is:\n"
            "Automatically adds extra footage BEFORE every selected highlight's start timestamp.\n\n"
            "Example:\n"
            "A highlight starts at 01:10.0. With Pre-roll = 1.5 s, the exported clip starts earlier at 01:08.5 so viewers see the setup/serve.\n\n"
            "Leave at 0.0 s if your selected start times are already exact.",
        ),
        "vi": (
            "Đệm trước",
            "Số giây tự động lấy lùi thêm TRƯỚC mốc bắt đầu của mọi pha (ví dụ +1.0s để thấy lúc giao cầu).",
            "Nó là gì:\n"
            "Tự động cộng thêm một khoảng thời gian phía TRƯỚC điểm bắt đầu của tất cả các pha đã chọn.\n\n"
            "Ví dụ:\n"
            "Pha cầu bắt đầu lúc 01:10.0. Nếu đặt Đệm trước = 1.5 s, đoạn xuất sẽ bắt đầu sớm hơn từ 01:08.5 để người xem kịp thấy pha chuẩn bị / giao cầu.\n\n"
            "Để 0.0 s nếu mốc bắt đầu bạn chọn đã vừa ý.",
        ),
    },
    "post_roll": {
        "en": (
            "Post-roll",
            "Extra seconds added AFTER the end of every selected highlight (e.g., +1.5s to keep the celebration).",
            "What it is:\n"
            "Automatically adds extra footage AFTER every selected highlight's end timestamp.\n\n"
            "Example:\n"
            "A rally ends at 01:28.0. With Post-roll = 1.5 s, the clip continues until 01:29.5 so viewers see the shuttle hit the floor and player reaction.\n\n"
            "Leave at 0.0 s if your selected end times are already exact.",
        ),
        "vi": (
            "Đệm sau",
            "Số giây tự động lấy kéo dài thêm SAU mốc kết thúc của mọi pha (ví dụ +1.5s để giữ cảnh ăn mừng).",
            "Nó là gì:\n"
            "Tự động cộng thêm một khoảng thời gian phía SAU điểm kết thúc của tất cả các pha đã chọn.\n\n"
            "Ví dụ:\n"
            "Pha cầu kết thúc lúc 01:28.0. Nếu đặt Đệm sau = 1.5 s, đoạn xuất sẽ kéo thêm đến 01:29.5 để giữ trọn khoảnh khắc cầu chạm sàn và VĐV ăn mừng.\n\n"
            "Để 0.0 s nếu mốc kết thúc bạn chọn đã vừa ý.",
        ),
    },
    "overlap": {
        "en": (
            "Overlapping moments",
            "What to do if two selected highlights overlap in time on the source video.",
            "What it is:\n"
            "Chooses how to resolve two checked highlights whose timestamps overlap (for example 01:10–01:20 and 01:18–01:26):\n\n"
            "• Ask me to review: pauses and warns you before exporting so you can adjust or uncheck one.\n"
            "• Merge overlapping moments: joins overlapping clips into one continuous segment (01:10–01:26) without duplicating footage.\n"
            "• Trim overlap from later moment: trims the start of the second clip (01:20–01:26) so both stay separate without repeating frames.",
        ),
        "vi": (
            "Xử lý đoạn trùng nhau",
            "Cách xử lý nếu 2 pha bạn chọn có khoảng thời gian chồng lấn lên nhau trên video gốc.",
            "Nó là gì:\n"
            "Quy định cách xử lý khi 2 pha bạn chọn bị trùng thời gian (ví dụ pha 1 là 01:10–01:20 và pha 2 là 01:18–01:26):\n\n"
            "• Yêu cầu tôi tự duyệt: dừng lại và báo cho bạn tự kiểm tra/bỏ chọn trước khi xuất.\n"
            "• Tự gộp đoạn trùng: nối hai đoạn trùng thành 1 đoạn liền mạch (01:10–01:26), không bị lặp hình.\n"
            "• Cắt phần trùng ở đoạn sau: cắt bớt đầu đoạn sau (thành 01:20–01:26) để vẫn giữ 2 đoạn tách biệt mà không bị lặp cảnh.",
        ),
    },
    "frame_rate": {
        "en": (
            "Output frame rate",
            "Keep source FPS, fast 24–60 fps, or Ultra Smooth Optical Flow 60/120 fps (real motion-compensated pixels, zero ghosting).",
            "What it is:\n"
            "Sets the output smoothness (FPS) and interpolation method of the exported MP4.\n\n"
            "Options:\n"
            "• Preserve source: fastest, keeps exact original match FPS.\n"
            "• 60 fps (Fast): fast frame-blended 60 fps (~10s/clip).\n"
            "• 60 fps · Ultra Smooth (Optical Flow — Recommended for TikTok / Shorts): multi-core motion-compensated interpolation (MCI OBMC) that moves pixels smoothly to intermediate positions with ZERO double-vision ghosting while keeping titles razor-sharp (~45–60s per 30s clip).\n"
            "• 120 fps · Ultra Smooth (Optical Flow): true 120 fps motion-compensated output for 120Hz screens or slow-motion (~90–120s per 30s clip; note TikTok/YouTube Shorts cap online playback at 60 fps).",
        ),
        "vi": (
            "Tốc độ khung hình xuất",
            "Giữ FPS gốc, 24–60 fps nhanh, hoặc 60 / 120 fps Siêu mượt (Optical Flow — dịch chuyển điểm ảnh thật, không bóng mờ đôi).",
            "Nó là gì:\n"
            "Chọn số khung hình/giây (FPS) và độ mượt chuyển động cho tệp MP4 xuất ra.\n\n"
            "Các mức chọn:\n"
            "• Giữ theo video gốc: xuất nhanh nhất, giữ nguyên FPS gốc.\n"
            "• 60 khung/giây (Nhanh): pha khung nhanh (~10 giây/clip).\n"
            "• 60 khung/giây · Siêu mượt (Optical Flow · Khuyên dùng cho TikTok / Shorts): nội suy dịch chuyển điểm ảnh thật (MCI OBMC đa nhân CPU), loại bỏ bóng mờ đôi ở đầu/chân VĐV và giữ chữ sắc nét (~45–60 giây cho clip 30 giây).\n"
            "• 120 khung/giây · Siêu mượt (Optical Flow): xuất 120 khung thật siêu mượt cho màn hình 120Hz hoặc dựng slow-mo (~90–120 giây cho clip 30 giây; lưu ý TikTok/YouTube Shorts khi đăng tải sẽ tự giới hạn phát lại tối đa 60 fps).",
        ),
    },
    "style": {
        "en": (
            "Style preset",
            "One-click visual presets (framing, color grade, subtle slow-mo/zoom, title style). Does not change your highlight timestamps.",
            "What it is:\n"
            "Applies a complete ready-made visual & audio preset (such as Cinematic, Viral, Broadcast, or Sport Specific) in one click.\n\n"
            "Good to know:\n"
            "• When 'Keep exact selected clips' is checked, applying a style only updates framing, color, and effects — your chosen highlights and Output mode stay untouched.\n"
            "• You can still tweak Framing or Effects manually afterwards.",
        ),
        "vi": (
            "Phong cách dựng",
            "Áp dụng nhanh bộ mẫu dựng có sẵn (khung hình, màu sắc, quay chậm/phóng cận nhẹ, kiểu tiêu đề) chỉ với 1 chạm.",
            "Nó là gì:\n"
            "Áp dụng nhanh toàn bộ phong cách hình ảnh & âm thanh có sẵn (Điện ảnh, Viral, Phát sóng, Chuyên biệt theo môn…) mà không cần chỉnh lẻ từng mục.\n\n"
            "Lưu ý:\n"
            "• Khi đang bật 'Giữ nguyên mốc pha đã chọn', áp dụng Phong cách chỉ đổi khung hình, màu sắc và hiệu ứng — giữ nguyên hoàn toàn các pha và Chế độ xuất bạn đã chọn.\n"
            "• Sau khi chọn mẫu, bạn vẫn có thể chỉnh thêm ở mục Khung hình dọc hoặc Hiệu ứng · phụ đề.",
        ),
    },
    "framing": {
        "en": (
            "Framing (9:16 vertical layout)",
            "Choose how horizontal match footage fits into a vertical 9:16 Short (Fit Background, Smart Track, Center Crop, or Manual).",
            "What it is:\n"
            "Controls how your widescreen (16:9) match video is framed into vertical 9:16 for TikTok / Reels / YouTube Shorts:\n\n"
            "• Fit Background: shows the entire wide badminton court with blurred background top & bottom (best for full rallies!).\n"
            "• Smart Track: automatically pans the vertical crop to follow the main moving athlete.\n"
            "• Broadcast Aware: keeps the broadcast scoreboard visible.\n"
            "• Center Crop / Manual: fixed center or custom keyframes.",
        ),
        "vi": (
            "Khung hình dọc",
            "Chọn cách cắt dọc 9:16 (Theo dõi thông minh cận theo hướng cầu, Cắt chính giữa, Cận sân 62%, hoặc Toàn khung nền mờ).",
            "Nó là gì:\n"
            "Quyết định cách chuyển video trận đấu ngang (16:9) sang khung dọc 9:16 cho TikTok / Reels / YouTube Shorts:\n\n"
            "• Theo dõi thông minh (Smart Track · Khuyên dùng cho 9:16 cận theo cầu): kín khung dọc 9:16 KHÔNG nền mờ, tự động lia trái/phải theo hướng quả cầu & VĐV đang lao cứu cầu ở tốc độ 5 khung/giây, bỏ qua đèn LED quảng cáo và bảng tên.\n"
            "• Cắt chính giữa (Center Crop): kín khung dọc 9:16 cố định chính giữa sân.\n"
            "• Cận sân 62% (Court Fit): phóng to giữ trọn 2 biên sân trên nền mờ trên/dưới.\n"
            "• Giữ toàn khung + Nền mờ (Fit Background): thấy trọn toàn bộ khung 16:9 gốc + nền mờ trên/dưới.",
        ),
    },
    "effects": {
        "en": (
            "Effects & captions",
            "Configure slow-motion, zoom punch-in, crossfades, headline overlays, animated subtitles (.SRT/.VTT), music & color polish.",
            "What it is:\n"
            "Opens the dedicated Effects editor where you can toggle:\n\n"
            "• Timing & Motion: selective slow-motion, subtle zoom punch-in, freeze frame, crossfade transitions.\n"
            "• Titles & Overlays: headline banners, lower-third bars, callouts.\n"
            "• Captions: animated subtitles or import .SRT / .VTT files.\n"
            "• Audio & Color: commentary normalization (-16 LUFS), licensed background music with auto-ducking, color polish.\n\n"
            "Everything is non-destructive — your original match video is never modified.",
        ),
        "vi": (
            "Hiệu ứng · phụ đề",
            "Tùy chỉnh quay chậm (Slow-mo), phóng cận (Zoom), chuyển cảnh mờ, tiêu đề, phụ đề (.SRT/.VTT), nhạc nền và chỉnh màu.",
            "Nó là gì:\n"
            "Mở bảng chỉnh Hiệu ứng chuyên sâu, gồm 4 nhóm chính:\n\n"
            "• Nhịp độ & Chuyển động: quay chậm (Slow-mo), phóng cận (Zoom), đóng băng khung hình, chuyển cảnh mờ (Crossfade).\n"
            "• Tiêu đề & Lớp phủ: thêm dòng tiêu đề trên cùng, nhãn nhấn mạnh, thanh chữ phía dưới.\n"
            "• Phụ đề: gõ phụ đề động hoặc nhập tệp .SRT / .VTT tiếng Việt.\n"
            "• Âm thanh & Màu sắc: chuẩn hóa âm lượng (-16 LUFS), ghép nhạc nền tự nhỏ lại khi có bình luận, chỉnh màu sắc nét.\n\n"
            "Mọi hiệu ứng đều an toàn — tệp video trận đấu gốc không bao giờ bị sửa đổi.",
        ),
    },
    "text_overlays": {
        "en": (
            "Text Overlays Editor (9:16)",
            "Add individual text or a multi-line sports sequence, style fonts/colors/stroke/box, drag on 9:16 preview & animate.",
            "What it is:\n"
            "Opens the simple CapCut-inspired Text Overlay Editor for your 9:16 Short:\n\n"
            "• Add single text items or create an ordered multi-line sequence (e.g., tournament, matchup, score, episode).\n"
            "• Style font, size, bold/italic, color, alignment, letter spacing, outline, shadow, background & opacity.\n"
            "• Drag text directly on the 9:16 preview and pick Entrance/Exit animations (None, Fade, Slide, Scale, Typewriter).\n"
            "• Apply directly to this Short or export a 9:16 MP4 with burned-in text.",
        ),
        "vi": (
            "Trình chèn chữ 9:16 (Text Overlays)",
            "Thêm chữ đơn hoặc tạo chuỗi chữ nhiều dòng, chỉnh phông/màu/viền/nền, kéo trực tiếp trên khung 9:16 và chọn hiệu ứng vào/ra.",
            "Nó là gì:\n"
            "Mở trình chỉnh sửa chữ trực quan cho video dọc 9:16:\n\n"
            "• Thêm từng dòng chữ hoặc tạo chuỗi nhiều dòng theo thứ tự (giải đấu, cặp đấu, tỷ số, tập highlight…).\n"
            "• Tùy chỉnh phông chữ, cỡ chữ, đậm/nghiêng, màu sắc, căn lề, giãn chữ, viền, đổ bóng, nền và độ mờ.\n"
            "• Kéo thả vị trí trực tiếp trên khung xem trước 9:16 và chọn hoạt ảnh vào/ra (Không, Mờ dần, Trượt, Phóng, Gõ chữ).\n"
            "• Áp dụng vào Video Ngắn hiện tại hoặc xuất ngay tệp MP4 mới.",
        ),
    },
}


class ClipGenerationDialog(QDialog):
    def __init__(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.repository = project_repository
        self.source = source
        self._all_candidates = list(candidates)
        self._candidate_order = [
            candidate.candidate_id
            for candidate in candidates
            if candidate.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}
        ]
        self._candidates_by_id = {candidate.candidate_id: candidate for candidate in candidates}
        self._render_repository = RenderRepository(project_repository)
        self._edit_repository = EditPlanRepository(project_repository)
        self._style_registry = StyleRegistry(project_repository.project.location / "styles")
        self.worker: ClipWorker | None = None
        self._outputs_by_path: dict[str, RenderOutput] = {}
        default_sport = candidates[0].sport if candidates else Sport.GENERAL
        if default_sport in {Sport.BADMINTON, Sport.TENNIS} and source.metadata.width > source.metadata.height:
            self.composition_config = apply_policy_defaults(CompositionConfig(), default_sport)
        else:
            self.composition_config = CompositionConfig()
        self.active_style: StyleProfile | None = None
        self.active_style_intensity: float = 1.0
        self.active_style_metadata: dict | None = None
        try:
            self.edit_plan = self._edit_repository.load(source.source_id) or EditPlan()
        except SportsShortsError:
            self.edit_plan = EditPlan()

        self.setWindowTitle("Generate Shorts")
        self.resize(1120, 820)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"Source: {source.display_name}"))

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("Accepted highlights · check to include, move to set order"))
        self.candidate_table = QTableWidget(0, 4)
        self.candidate_table.setHorizontalHeaderLabels(["Use", "Highlight", "Source range", "Status"])
        self.candidate_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.candidate_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.candidate_table.horizontalHeader().setStretchLastSection(True)
        self.candidate_table.setMinimumHeight(230)
        self.candidate_table.itemChanged.connect(self._selection_changed)
        left.addWidget(self.candidate_table, 2)

        order_row = QHBoxLayout()
        self.move_up_button = QPushButton("Move Up")
        self.move_down_button = QPushButton("Move Down")
        self.approve_all_button = QPushButton("Select & Approve All")
        self.clear_selection_button = QPushButton("Clear Selection")
        self.edit_clip_text_button = QPushButton("Edit Clip Text / Render…")
        self.move_up_button.clicked.connect(lambda: self._move_selected(-1))
        self.move_down_button.clicked.connect(lambda: self._move_selected(1))
        self.approve_all_button.clicked.connect(self._approve_and_select_all)
        self.clear_selection_button.clicked.connect(self._clear_selection)
        self.edit_clip_text_button.clicked.connect(self._edit_text_overlays)
        order_row.addWidget(self.move_up_button)
        order_row.addWidget(self.move_down_button)
        order_row.addWidget(self.approve_all_button)
        order_row.addWidget(self.clear_selection_button)
        order_row.addWidget(self.edit_clip_text_button)
        order_row.addStretch(1)
        left.addLayout(order_row)

        self.help_buttons: dict[str, QPushButton] = {}
        self._advanced_timing_expanded: bool = True

        settings = QFormLayout()
        self.mode_combo = QComboBox()
        for label, mode in (
            ("One per highlight", OutputMode.PER_CANDIDATE),
            ("Combine selected", OutputMode.COMBINED),
            ("Multiple Shorts", OutputMode.MULTIPLE_SHORTS),
        ):
            self.mode_combo.addItem(label, mode.value)
        self.mode_combo.currentIndexChanged.connect(self._update_mode_controls)
        settings.addRow("Output mode", self._row_with_help(self.mode_combo, "output_mode"))

        self.target_seconds = self._double_spin(1, 600, 30, " s")
        self.target_seconds.valueChanged.connect(self._refresh_export_plan_preview)
        self.target_duration_label = QLabel("Target duration")
        self.target_duration_row = self._row_with_help(self.target_seconds, "target_duration")
        settings.addRow(self.target_duration_label, self.target_duration_row)

        self.keep_exact_timings_checkbox = QCheckBox("Keep exact selected clips (focus on Effects)")
        self.keep_exact_timings_checkbox.setChecked(True)
        self.keep_exact_timings_checkbox.toggled.connect(self._keep_exact_timings_toggled)
        settings.addRow("Clip timing", self._row_with_help(self.keep_exact_timings_checkbox, "keep_exact_timings"))

        self.style_button = QPushButton("Style: None (manual settings)…")
        self.style_button.clicked.connect(self._open_style_gallery)
        settings.addRow("Style preset", self._row_with_help(self.style_button, "style"))
        self.composition_button = QPushButton(_composition_summary(self.composition_config))
        self.composition_button.clicked.connect(self._edit_composition)
        settings.addRow("Framing", self._row_with_help(self.composition_button, "framing"))
        self.effects_button = QPushButton(_effects_summary(self.edit_plan))
        self.effects_button.clicked.connect(self._edit_effects)
        settings.addRow("Effects & captions", self._row_with_help(self.effects_button, "effects"))
        self.text_overlays_button = QPushButton(_text_overlays_summary(self.edit_plan))
        self.text_overlays_button.clicked.connect(self._edit_text_overlays)
        settings.addRow("Text overlays", self._row_with_help(self.text_overlays_button, "text_overlays"))

        hud_row = QHBoxLayout()
        hud_row.setSpacing(8)
        self.hit_counter_checkbox = QCheckBox("Hit Counter")
        self.hit_counter_checkbox.setChecked(False)
        self.hit_counter_checkbox.setToolTip(
            "Detect shuttlecock hits via audio onset (HPSS + Butterworth) and burn an animated ASS hit counter."
        )
        self.hit_position_combo = QComboBox()
        self.hit_position_combo.addItem("Bottom (Safe)", 0.68)
        self.hit_position_combo.addItem("Top", 0.13)
        self.hit_position_combo.setToolTip(
            "Hit Counter vertical placement inside the YouTube Shorts safe zone (Bottom is above the bottom 25% UI)."
        )
        self.hit_position_combo.setEnabled(False)
        self.hit_label_combo = QComboBox()
        self.hit_label_combo.addItem("HITS: 1", "HITS: {count}")
        self.hit_label_combo.addItem("SHOT 1", "SHOT {count}")
        self.hit_label_combo.setToolTip("Counter label style on screen (HITS: 1 or SHOT 1).")
        self.hit_label_combo.setEnabled(False)
        self.progress_bar_checkbox = QCheckBox("Progress Bar")
        self.progress_bar_checkbox.setChecked(False)
        self.progress_bar_checkbox.setToolTip(
            "Render a slim rally progress bar in the YouTube Shorts safe zone via FFmpeg filter_complex."
        )
        self.progress_style_combo = QComboBox()
        self.progress_style_combo.addItem("Smooth", ProgressBarMode.SMOOTH.value)
        self.progress_style_combo.addItem("Stepped (per hit)", ProgressBarMode.STEPPED.value)
        self.progress_style_combo.setEnabled(False)
        self.hud_delta_spin = QDoubleSpinBox()
        self.hud_delta_spin.setRange(0.05, 1.00)
        self.hud_delta_spin.setSingleStep(0.01)
        self.hud_delta_spin.setDecimals(2)
        self.hud_delta_spin.setValue(0.15)
        self.hud_delta_spin.setPrefix("Δ ")
        self.hud_delta_spin.setToolTip("Audio onset peak-picking delta threshold (default 0.15).")
        self.hud_delta_spin.setEnabled(False)
        self.hit_counter_checkbox.toggled.connect(self._sync_rally_hud_controls)
        self.progress_bar_checkbox.toggled.connect(self._sync_rally_hud_controls)
        self.progress_style_combo.currentIndexChanged.connect(self._sync_rally_hud_controls)
        hud_row.addWidget(self.hit_counter_checkbox)
        hud_row.addWidget(self.hit_position_combo)
        hud_row.addWidget(self.hit_label_combo)
        hud_row.addWidget(self.progress_bar_checkbox)
        hud_row.addWidget(self.progress_style_combo)
        hud_row.addWidget(self.hud_delta_spin)
        settings.addRow("Rally HUD", hud_row)

        growth_row = QHBoxLayout()
        growth_row.setSpacing(8)
        self.tight_trim_checkbox = QCheckBox("Tight Cut && Loop")
        self.tight_trim_checkbox.setChecked(False)
        self.tight_trim_checkbox.setToolTip(
            "Snap clip start to first rally hit (-0.5s) and cut right after final shot (+0.75s) with seamless loop audio polish."
        )
        self.smash_sfx_checkbox = QCheckBox("Smash SFX")
        self.smash_sfx_checkbox.setChecked(False)
        self.smash_sfx_checkbox.setToolTip(
            "Mix a subtle, royalty-free procedural punch SFX onto the top 1–3 hardest smashes."
        )
        self.yt_metadata_checkbox = QCheckBox("YT Titles && Plan")
        self.yt_metadata_checkbox.setChecked(False)
        self.yt_metadata_checkbox.setToolTip(
            "Export curiosity-driven YouTube titles (.youtube.txt/.json) and spaced daily upload schedule (publish_schedule.md/.csv)."
        )
        self.publish_pace_combo = QComboBox()
        self.publish_pace_combo.addItem("1/day (Week 1)", 1)
        self.publish_pace_combo.addItem("2/day", 2)
        self.publish_pace_combo.setToolTip("Daily upload cadence for generated publish_schedule.md/.csv.")
        self.publish_pace_combo.setEnabled(False)
        self.tight_trim_checkbox.toggled.connect(self._sync_rally_hud_controls)
        self.smash_sfx_checkbox.toggled.connect(self._sync_rally_hud_controls)
        self.yt_metadata_checkbox.toggled.connect(self._sync_rally_hud_controls)
        growth_row.addWidget(self.tight_trim_checkbox)
        growth_row.addWidget(self.smash_sfx_checkbox)
        growth_row.addWidget(self.yt_metadata_checkbox)
        growth_row.addWidget(self.publish_pace_combo)
        growth_row.addStretch(1)
        settings.addRow("Shorts Retention", growth_row)

        self.best_moment_edit = QLineEdit()
        self.best_moment_edit.setPlaceholderText("Optional best moment for YT title (e.g. Insane diving save!)")
        self.best_moment_edit.setToolTip(
            "Week 3 helper: describe the best moment in 3–6 words to lead the generated YouTube title & Frame-1 hook."
        )
        self.best_moment_edit.setEnabled(False)
        settings.addRow("Best moment", self.best_moment_edit)
        left.addLayout(settings)

        self.advanced_timing_toggle_button = QPushButton("")
        self.advanced_timing_toggle_button.setProperty("_i18n_skip", True)
        self.advanced_timing_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_timing_toggle_button.setStyleSheet(_ADVANCED_TOGGLE_STYLE)
        self.advanced_timing_toggle_button.clicked.connect(self._toggle_advanced_timing)
        self.advanced_timing_toggle_button.hide()

        self.advanced_timing_container = QFrame()
        self.advanced_timing_container.setObjectName("advancedTimingContainer")
        self.advanced_timing_container.setStyleSheet(_ADVANCED_FRAME_STYLE)
        advanced_form = QFormLayout(self.advanced_timing_container)
        advanced_form.setContentsMargins(10, 8, 10, 8)
        self.minimum_seconds = self._double_spin(1, 600, 1, " s")
        self.minimum_seconds.valueChanged.connect(self._on_manual_timing_edited)
        advanced_form.addRow("Minimum segment", self._row_with_help(self.minimum_seconds, "min_segment"))
        self.maximum_seconds = self._double_spin(1, 600, 30, " s")
        self.maximum_seconds.valueChanged.connect(self._on_manual_timing_edited)
        advanced_form.addRow("Maximum segment", self._row_with_help(self.maximum_seconds, "max_segment"))
        self.max_outputs = QSpinBox()
        self.max_outputs.setRange(1, 100)
        self.max_outputs.setValue(3)
        self.max_outputs.valueChanged.connect(self._refresh_export_plan_preview)
        advanced_form.addRow("Maximum Shorts", self._row_with_help(self.max_outputs, "max_outputs"))
        self.pre_roll = self._double_spin(0, 60, 0, " s")
        self.pre_roll.valueChanged.connect(self._on_manual_timing_edited)
        advanced_form.addRow("Pre-roll", self._row_with_help(self.pre_roll, "pre_roll"))
        self.post_roll = self._double_spin(0, 60, 0, " s")
        self.post_roll.valueChanged.connect(self._on_manual_timing_edited)
        advanced_form.addRow("Post-roll", self._row_with_help(self.post_roll, "post_roll"))
        self.overlap_combo = QComboBox()
        for label, handling in (
            ("Ask me to review", OverlapHandling.REQUIRE_REVIEW),
            ("Merge overlapping moments", OverlapHandling.MERGE),
            ("Trim overlap from later moment", OverlapHandling.TRIM),
        ):
            self.overlap_combo.addItem(label, handling.value)
        self.overlap_combo.currentIndexChanged.connect(self._refresh_export_plan_preview)
        advanced_form.addRow("Overlapping moments", self._row_with_help(self.overlap_combo, "overlap"))
        self.frame_rate_combo = QComboBox()
        self.frame_rate_combo.addItem("Preserve source", "source")
        for fps in (24, 25, 30, 50):
            self.frame_rate_combo.addItem(f"{fps} fps", f"{fps}:fast")
        self.frame_rate_combo.addItem("60 fps (Fast)", "60:fast")
        self.frame_rate_combo.addItem("60 fps · Ultra Smooth (Optical Flow)", "60:optical_flow")
        self.frame_rate_combo.addItem("120 fps · Ultra Smooth (Optical Flow)", "120:optical_flow")
        advanced_form.addRow("Output frame rate", self._row_with_help(self.frame_rate_combo, "frame_rate"))
        left.addWidget(self.advanced_timing_container)

        folder_row = QHBoxLayout()
        self.output_directory = QLabel(str((project_repository.project.location / "exports").resolve()))
        self.output_directory.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.browse_button = QPushButton("Choose…")
        self.browse_button.clicked.connect(self._choose_output_directory)
        folder_row.addWidget(self.output_directory, 1)
        folder_row.addWidget(self.browse_button)
        left.addWidget(QLabel("Output folder"))
        left.addLayout(folder_row)
        body.addLayout(left, 3)

        right = QVBoxLayout()
        right.addWidget(QLabel("Export history · select a file to preview"))
        self.output_list = QListWidget()
        self.output_list.currentItemChanged.connect(self._output_selected)
        right.addWidget(self.output_list, 1)
        self.preview_widget = QVideoWidget()
        self.preview_widget.setMinimumSize(360, 210)
        self.preview_widget.setStyleSheet("background: #111827;")
        right.addWidget(self.preview_widget, 2)
        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoOutput(self.preview_widget)
        self.preview_player.playbackStateChanged.connect(self._preview_state_changed)
        self.preview_player.errorOccurred.connect(self._preview_error)
        preview_row = QHBoxLayout()
        self.play_button = QPushButton("Play selected")
        self.play_button.clicked.connect(self._toggle_preview)
        self.play_button.setEnabled(False)
        self.edit_output_text_button = QPushButton("Edit Text…")
        self.edit_output_text_button.clicked.connect(self._open_selected_output_in_text_editor)
        self.edit_output_text_button.setEnabled(False)
        self.delete_output_button = QPushButton("Delete clip")
        self.delete_output_button.clicked.connect(self._delete_selected_output)
        self.delete_output_button.setEnabled(False)
        self.open_folder_button = QPushButton("Open folder")
        self.open_folder_button.clicked.connect(self._open_export_folder)
        self.copy_yt_title_button = QPushButton("Copy YT Title")
        self.copy_yt_title_button.clicked.connect(self._copy_selected_yt_title)
        self.copy_yt_title_button.setEnabled(False)
        self.open_publish_plan_button = QPushButton("Upload Plan")
        self.open_publish_plan_button.clicked.connect(self._open_publish_plan)
        self.open_publish_plan_button.setEnabled(False)
        self.player_market_button = QPushButton("Player Market…")
        self.player_market_button.clicked.connect(self._open_player_market)
        preview_row.addWidget(self.play_button)
        preview_row.addWidget(self.edit_output_text_button)
        preview_row.addWidget(self.delete_output_button)
        preview_row.addWidget(self.open_folder_button)
        preview_row.addWidget(self.copy_yt_title_button)
        preview_row.addWidget(self.open_publish_plan_button)
        preview_row.addWidget(self.player_market_button)
        preview_row.addStretch(1)
        right.addLayout(preview_row)
        self.output_details = QLabel("No export selected.")
        self.output_details.setWordWrap(True)
        right.addWidget(self.output_details)
        body.addLayout(right, 2)
        root.addLayout(body, 1)

        self.export_plan_label = QLabel("")
        self.export_plan_label.setProperty("_i18n_skip", True)
        self.export_plan_label.setWordWrap(True)
        self.export_plan_label.setStyleSheet(
            "color: #1e3a8a; background: #eff6ff; border: 1px solid #bfdbfe;"
            " border-radius: 6px; padding: 6px 10px; font-size: 12px;"
        )
        root.addWidget(self.export_plan_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.setStyleSheet(_PROGRESS_BAR_STYLE)
        self.progress.hide()
        root.addWidget(self.progress)
        self.status_label = QLabel("Review accepted highlights and export settings.")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(_STATUS_STYLES["info"])
        root.addWidget(self.status_label)
        self._export_started_at: float | None = None
        self._current_progress_message: str = ""
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1_000)
        self._elapsed_timer.timeout.connect(self._refresh_elapsed_status)
        buttons = QHBoxLayout()
        self.studio_button = QPushButton("Timeline & Batch Studio…")
        self.studio_button.clicked.connect(self._open_production_studio)
        self.guide_button = QPushButton("? Visual Guide")
        self.guide_button.clicked.connect(self._open_visual_guide)
        buttons.addWidget(self.studio_button)
        buttons.addWidget(self.guide_button)
        buttons.addStretch(1)
        self.generate_button = QPushButton("Generate Shorts")
        self.generate_button.clicked.connect(self._start_generation)
        self.cancel_button = QPushButton("Close")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.generate_button)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)

        self._populate_candidates()
        self._refresh_history()
        self.style_button.setEnabled(bool(self._candidate_order))
        self.composition_button.setEnabled(bool(self._candidate_order))
        self.effects_button.setEnabled(bool(self._candidate_order))
        self.text_overlays_button.setEnabled(bool(self._candidate_order))
        self.edit_clip_text_button.setEnabled(bool(self._candidate_order))
        self.studio_button.setEnabled(bool(self._candidate_order))
        self._update_mode_controls()
        translate_widget_tree(self)
        self._update_advanced_timing_toggle_label()
        self._refresh_help_tooltips()
        self._refresh_export_plan_preview()

    def _make_help_button(self, help_key: str) -> QPushButton:
        btn = QPushButton("?")
        btn.setFixedSize(24, 24)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setProperty("_i18n_skip", True)
        btn.setStyleSheet(_HELP_BUTTON_STYLE)
        btn.clicked.connect(lambda _checked=False, key=help_key: self._show_setting_help(key))
        self.help_buttons[help_key] = btn
        return btn

    def _row_with_help(self, widget: QWidget, help_key: str) -> QWidget:
        wrapper = QWidget()
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(widget, 1)
        layout.addWidget(self._make_help_button(help_key), 0)
        return wrapper

    def _refresh_help_tooltips(self) -> None:
        lang = "vi" if get_language() == "vi" else "en"
        for key, btn in self.help_buttons.items():
            entry = SETTING_HELP_DOCS.get(key)
            if entry is not None:
                _title, short_tip, _details = entry[lang]
                btn.setToolTip(short_tip)

    def _show_setting_help(self, help_key: str) -> None:
        entry = SETTING_HELP_DOCS.get(help_key)
        if entry is None:
            return
        lang = "vi" if get_language() == "vi" else "en"
        title, _short_tip, details = entry[lang]
        QMessageBox.information(self, title, details)

    def _update_advanced_timing_toggle_label(self) -> None:
        vi = get_language() == "vi"
        if self._advanced_timing_expanded:
            self.advanced_timing_toggle_button.setText(
                "− Ẩn tùy chỉnh thời lượng nâng cao" if vi else "− Hide advanced timing & clip limits"
            )
        else:
            self.advanced_timing_toggle_button.setText(
                "+ Tùy chỉnh thời lượng nâng cao (tối thiểu / tối đa / đệm / trùng / FPS)"
                if vi
                else "+ Advanced timing & clip limits (min/max, roll, overlap, FPS)"
            )

    def _set_advanced_timing_expanded(self, expanded: bool) -> None:
        self._advanced_timing_expanded = expanded
        self.advanced_timing_container.setVisible(expanded)
        self._update_advanced_timing_toggle_label()
        self._sync_target_duration_visibility()

    def _toggle_advanced_timing(self) -> None:
        self._set_advanced_timing_expanded(not self._advanced_timing_expanded)

    def _keep_exact_timings_toggled(self, checked: bool) -> None:
        if not checked and not self._advanced_timing_expanded:
            self._set_advanced_timing_expanded(True)
        self._refresh_export_plan_preview()

    def _on_manual_timing_edited(self, *_args) -> None:
        if self.keep_exact_timings_checkbox.isChecked():
            self.keep_exact_timings_checkbox.blockSignals(True)
            self.keep_exact_timings_checkbox.setChecked(False)
            self.keep_exact_timings_checkbox.blockSignals(False)
        self._refresh_export_plan_preview()

    def _sync_target_duration_visibility(self) -> None:
        mode = OutputMode(self.mode_combo.currentData())
        show_target = mode is OutputMode.MULTIPLE_SHORTS
        self.target_duration_label.setVisible(show_target)
        self.target_duration_row.setVisible(show_target)

    @staticmethod
    def _double_spin(minimum: float, maximum: float, value: float, suffix: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(1)
        spin.setSingleStep(0.5)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def _populate_candidates(self) -> None:
        self.candidate_table.blockSignals(True)
        self.candidate_table.setRowCount(0)
        ordered = [self._candidates_by_id[key] for key in self._candidate_order]
        others = [
            item for item in self._all_candidates
            if item.candidate_id not in self._candidate_order
        ]
        for candidate in ordered + others:
            row = self.candidate_table.rowCount()
            self.candidate_table.insertRow(row)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            checked = candidate.candidate_id in self._candidate_order
            check.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            if candidate.status not in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}:
                check.setToolTip(tr("Check this box to approve and include this highlight in the export."))
            check.setData(Qt.ItemDataRole.UserRole, candidate.candidate_id)
            self.candidate_table.setItem(row, 0, check)
            self.candidate_table.setItem(row, 1, QTableWidgetItem(candidate.candidate_id[:8]))
            self.candidate_table.setItem(
                row,
                2,
                QTableWidgetItem(f"{_time(candidate.start_ms)}–{_time(candidate.end_ms)} · {_time(candidate.end_ms - candidate.start_ms)}"),
            )
            self.candidate_table.setItem(row, 3, QTableWidgetItem(tr(candidate.status.value.title())))
        self.candidate_table.blockSignals(False)
        self._sync_order_labels()

    def _approve_candidate(self, candidate_id: str) -> HighlightCandidate:
        candidate = self._candidates_by_id[candidate_id]
        if candidate.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}:
            return candidate
        updated = replace(candidate, status=CandidateStatus.ACCEPTED)
        self._candidates_by_id[candidate_id] = updated
        self._all_candidates = [
            updated if item.candidate_id == candidate_id else item for item in self._all_candidates
        ]
        try:
            AnalysisRepository(self.repository).update_candidate(updated)
        except SportsShortsError:
            pass
        return updated

    def _approve_and_select_all(self) -> None:
        self.candidate_table.blockSignals(True)
        for row in range(self.candidate_table.rowCount()):
            item = self.candidate_table.item(row, 0)
            if item is None:
                continue
            candidate_id = item.data(Qt.ItemDataRole.UserRole)
            candidate = self._candidates_by_id.get(candidate_id)
            if candidate is None or candidate.status is CandidateStatus.REJECTED:
                continue
            updated = self._approve_candidate(candidate_id)
            item.setCheckState(Qt.CheckState.Checked)
            if candidate_id not in self._candidate_order:
                self._candidate_order.append(candidate_id)
            status_item = self.candidate_table.item(row, 3)
            if status_item is not None:
                status_item.setText(tr(updated.status.value.title()))
        self.candidate_table.blockSignals(False)
        self._sync_order_labels()
        self._update_selection_buttons()

    def _clear_selection(self) -> None:
        self.candidate_table.blockSignals(True)
        for row in range(self.candidate_table.rowCount()):
            item = self.candidate_table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self._candidate_order.clear()
        self.candidate_table.blockSignals(False)
        self._sync_order_labels()
        self._update_selection_buttons()

    def _update_selection_buttons(self) -> None:
        has_selected = bool(self._candidate_order)
        self.style_button.setEnabled(has_selected)
        self.composition_button.setEnabled(has_selected)
        self.effects_button.setEnabled(has_selected)
        self.text_overlays_button.setEnabled(has_selected)
        self.edit_clip_text_button.setEnabled(has_selected)
        self.studio_button.setEnabled(has_selected)
        if OutputMode(self.mode_combo.currentData()) is OutputMode.PER_CANDIDATE and len(self._candidate_order) > self.max_outputs.value():
            self.max_outputs.blockSignals(True)
            self.max_outputs.setValue(min(100, len(self._candidate_order)))
            self.max_outputs.blockSignals(False)
        self._refresh_export_plan_preview()

    def _selection_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        candidate_id = item.data(Qt.ItemDataRole.UserRole)
        if not candidate_id or candidate_id not in self._candidates_by_id:
            return
        if item.checkState() == Qt.CheckState.Checked:
            updated = self._approve_candidate(candidate_id)
            if candidate_id not in self._candidate_order:
                self._candidate_order.append(candidate_id)
            self.candidate_table.blockSignals(True)
            status_item = self.candidate_table.item(item.row(), 3)
            if status_item is not None:
                status_item.setText(tr(updated.status.value.title()))
            self.candidate_table.blockSignals(False)
        else:
            self._candidate_order = [key for key in self._candidate_order if key != candidate_id]
        self._sync_order_labels()
        self._update_selection_buttons()

    def _sync_order_labels(self) -> None:
        for row in range(self.candidate_table.rowCount()):
            item = self.candidate_table.item(row, 0)
            candidate_id = item.data(Qt.ItemDataRole.UserRole)
            candidate = self._candidates_by_id[candidate_id]
            if candidate_id in self._candidate_order:
                item.setText(str(self._candidate_order.index(candidate_id) + 1))
                self.candidate_table.item(row, 1).setText(f"{candidate.candidate_id[:8]} · selected")
            else:
                item.setText("")
                self.candidate_table.item(row, 1).setText(candidate.candidate_id[:8])

    def _move_selected(self, offset: int) -> None:
        row = self.candidate_table.currentRow()
        if row < 0:
            return
        item = self.candidate_table.item(row, 0)
        candidate_id = item.data(Qt.ItemDataRole.UserRole)
        if candidate_id not in self._candidate_order:
            return
        index = self._candidate_order.index(candidate_id)
        target = index + offset
        if target < 0 or target >= len(self._candidate_order):
            return
        self._candidate_order[index], self._candidate_order[target] = self._candidate_order[target], self._candidate_order[index]
        self._populate_candidates()
        for new_row in range(self.candidate_table.rowCount()):
            if self.candidate_table.item(new_row, 0).data(Qt.ItemDataRole.UserRole) == candidate_id:
                self.candidate_table.selectRow(new_row)
                break
        self._sync_order_labels()

    def _update_mode_controls(self, *_args) -> None:
        mode = OutputMode(self.mode_combo.currentData())
        self.target_seconds.setEnabled(mode is OutputMode.MULTIPLE_SHORTS)
        self.max_outputs.setEnabled(True)
        if mode is OutputMode.PER_CANDIDATE and len(self._candidate_order) > self.max_outputs.value():
            self.max_outputs.blockSignals(True)
            self.max_outputs.setValue(min(100, len(self._candidate_order)))
            self.max_outputs.blockSignals(False)
        self._sync_target_duration_visibility()
        self._refresh_export_plan_preview()

    def _refresh_export_plan_preview(self, *_args) -> None:
        if not hasattr(self, "export_plan_label"):
            return
        vi = get_language() == "vi"
        selected = self._selected_candidates()
        if not selected:
            self.export_plan_label.setStyleSheet(_STATUS_STYLES["info"])
            self.export_plan_label.setText(
                "Chưa chọn pha nổi bật nào — tích chọn các pha ở bảng trên để xem trước số video sẽ xuất."
                if vi
                else "No highlights selected — check highlights above to preview how many Shorts will be exported."
            )
            return
        try:
            config = self._config()
            compositions = plan_compositions(self.source, selected, config)
        except (ValueError, SportsShortsError) as exc:
            self.export_plan_label.setStyleSheet(_STATUS_STYLES["warning"])
            prefix = "Cần chỉnh thông số trước khi xuất: " if vi else "Adjustment needed before export: "
            self.export_plan_label.setText(prefix + tr(str(exc)))
            return

        count = len(compositions)
        total_s = sum(c.duration_ms for c in compositions) / 1_000.0
        mode = config.mode
        self.export_plan_label.setStyleSheet(
            "color: #1e3a8a; background: #eff6ff; border: 1px solid #bfdbfe;"
            " border-radius: 6px; padding: 6px 10px; font-size: 12px; font-weight: 500;"
        )
        if mode is OutputMode.COMBINED:
            if len(selected) > 1:
                self.export_plan_label.setText(
                    f"Kế hoạch xuất: 1 tệp Video Ngắn (gộp cả {len(selected)} pha · ~{total_s:.1f}s). "
                    "Muốn xuất nhiều video riêng? Đổi 'Chế độ xuất' sang 'Mỗi pha 1 video riêng' hoặc 'Chia nhiều Video Ngắn'."
                    if vi
                    else f"Export plan: 1 Short MP4 (combines all {len(selected)} highlights · ~{total_s:.1f}s). "
                    "Want multiple files? Change 'Output mode' to 'One per highlight' or 'Multiple Shorts'."
                )
            else:
                self.export_plan_label.setText(
                    f"Kế hoạch xuất: 1 tệp Video Ngắn (~{total_s:.1f}s)."
                    if vi
                    else f"Export plan: 1 Short MP4 (~{total_s:.1f}s)."
                )
        elif mode is OutputMode.PER_CANDIDATE:
            self.export_plan_label.setText(
                f"Kế hoạch xuất: {count} tệp Video Ngắn riêng biệt (mỗi pha 1 tệp MP4 · tổng ~{total_s:.1f}s)."
                if vi
                else f"Export plan: {count} separate Short MP4 files (1 per highlight · total ~{total_s:.1f}s)."
            )
        else:
            self.export_plan_label.setText(
                f"Kế hoạch xuất: {count} tệp Video Ngắn (từ {len(selected)} pha, mục tiêu {config.target_duration_ms / 1000:g}s/video)."
                if vi
                else f"Export plan: {count} Short MP4 file(s) (packed from {len(selected)} highlights, target {config.target_duration_ms / 1000:g}s each)."
            )

    def _choose_output_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Choose Export Folder", self.output_directory.text())
        if selected:
            self.output_directory.setText(str(Path(selected).resolve()))

    def _open_style_gallery(self) -> None:
        from sports_shorts.ui.style_gallery_dialog import StyleGalleryDialog

        selected = self._selected_candidates()
        if not selected:
            return
        dialog = StyleGalleryDialog(
            self._style_registry,
            self.source,
            selected,
            initial_style_id=self.active_style.style_id if self.active_style else None,
            initial_intensity=self.active_style_intensity,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_profile is not None:
            self.apply_style_profile(dialog.selected_profile, dialog.selected_intensity)

    def apply_style_profile(self, profile: StyleProfile, intensity: float = 1.0) -> None:
        """Apply a StyleProfile cleanly to export/composition/editing settings without modifying highlights."""
        selected = self._selected_candidates()
        applied = apply_style_to_configs(
            profile,
            self._config(),
            self.source,
            selected,
            intensity_override=intensity,
            existing_edit_plan=self.edit_plan,
        )
        self.active_style = profile
        self.active_style_intensity = intensity
        self.active_style_metadata = applied.style_snapshot
        self.composition_config = applied.composition_config
        self.edit_plan = applied.edit_plan

        if not self.keep_exact_timings_checkbox.isChecked():
            rc = applied.render_config
            self.mode_combo.setCurrentIndex(self.mode_combo.findData(rc.mode.value))
            for widget, val in (
                (self.target_seconds, rc.target_duration_ms / 1_000.0),
                (self.minimum_seconds, rc.min_segment_duration_ms / 1_000.0),
                (self.maximum_seconds, rc.max_segment_duration_ms / 1_000.0),
                (self.max_outputs, rc.max_outputs),
                (self.pre_roll, rc.pre_roll_ms / 1_000.0),
                (self.post_roll, rc.post_roll_ms / 1_000.0),
            ):
                widget.blockSignals(True)
                widget.setValue(val)
                widget.blockSignals(False)

        if profile.style_id == "shorts_viral_loop":
            self.hit_counter_checkbox.setChecked(True)
            bot_idx = self.hit_position_combo.findData(0.68)
            if bot_idx >= 0:
                self.hit_position_combo.setCurrentIndex(bot_idx)
            shot_idx = self.hit_label_combo.findData("SHOT {count}")
            if shot_idx >= 0:
                self.hit_label_combo.setCurrentIndex(shot_idx)
            self.progress_bar_checkbox.setChecked(True)
            self.tight_trim_checkbox.setChecked(True)
            self.smash_sfx_checkbox.setChecked(True)
            self.yt_metadata_checkbox.setChecked(True)
            pace_idx = self.publish_pace_combo.findData(1)
            if pace_idx >= 0:
                self.publish_pace_combo.setCurrentIndex(pace_idx)
            self._sync_rally_hud_controls()

        self.style_button.setText(tr(f"Style: {profile.name} v{profile.version} ({round(intensity * 100)}%)…"))
        self.composition_button.setText(tr(_composition_summary(self.composition_config)))
        self.effects_button.setText(tr(_effects_summary(self.edit_plan)))
        self._refresh_export_plan_preview()
        if applied.fallback_warnings:
            self._set_status(
                tr(f"Applied {profile.name} · {' '.join(applied.fallback_warnings)}"),
                tone="warning",
            )
        else:
            self._set_status(
                tr(f"Applied style {profile.name} (v{profile.version}). Accepted highlights unchanged."),
                tone="success",
            )
        try:
            self._edit_repository.save(self.source.source_id, self.edit_plan)
        except SportsShortsError:
            pass

    def _edit_composition(self) -> None:
        from sports_shorts.ui.composition_dialog import CompositionDialog

        selected = self._selected_candidates()
        if not selected:
            return
        dialog = CompositionDialog(self.source, selected, self.composition_config, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.composition_config = dialog.composition_config
            self.composition_button.setText(tr(_composition_summary(self.composition_config)))

    def _edit_effects(self) -> None:
        from sports_shorts.ui.effects_dialog import EffectsDialog

        selected = self._selected_candidates()
        if not selected:
            return
        dialog = EffectsDialog(self.source, selected, self.composition_config, self.edit_plan, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.edit_plan = dialog.edit_plan
            self.effects_button.setText(tr(_effects_summary(self.edit_plan)))
            self.text_overlays_button.setText(tr(_text_overlays_summary(self.edit_plan)))
            try:
                self._edit_repository.save(self.source.source_id, self.edit_plan)
            except SportsShortsError as exc:
                self._set_status(tr(str(exc)), tone="error")

    def _edit_text_overlays(self) -> None:
        from sports_shorts.ui.text_overlay_editor_dialog import TextOverlayEditorDialog

        selected = self._selected_candidates()
        if not selected:
            return
        initial_cand_id: str | None = None
        row = self.candidate_table.currentRow()
        if row >= 0:
            item = self.candidate_table.item(row, 0)
            if item is not None:
                cid = item.data(Qt.ItemDataRole.UserRole)
                if cid in self._candidate_order:
                    initial_cand_id = str(cid)
        dialog = TextOverlayEditorDialog(
            source=self.source,
            candidates=selected,
            composition_config=self.composition_config,
            initial_plan=self.edit_plan,
            project_repository=self.repository,
            initial_candidate_id=initial_cand_id,
            allow_apply=True,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.edit_plan = dialog.edit_plan
            self.composition_config = dialog.composition_config
            self.composition_button.setText(tr(_composition_summary(self.composition_config)))
            self.effects_button.setText(tr(_effects_summary(self.edit_plan)))
            self.text_overlays_button.setText(tr(_text_overlays_summary(self.edit_plan)))
            try:
                self._edit_repository.save(self.source.source_id, self.edit_plan)
            except SportsShortsError as exc:
                self._set_status(tr(str(exc)), tone="error")

    def _open_selected_output_in_text_editor(self) -> None:
        from sports_shorts.ui.text_overlay_editor_dialog import TextOverlayEditorDialog

        current = self.output_list.currentItem()
        if current is None:
            return
        output = self._outputs_by_path.get(current.data(Qt.ItemDataRole.UserRole))
        if output is None or not output.file_path.is_file():
            return
        self.preview_player.pause()
        dialog = TextOverlayEditorDialog(
            project_repository=self.repository,
            allow_apply=False,
            parent=self,
        )
        dialog.open_clip_path(output.file_path)
        dialog.exec()

    def _open_visual_guide(self) -> None:
        from sports_shorts.ui.visual_guide_dialog import VisualGuideDialog

        VisualGuideDialog(initial_tab="pacing", parent=self).exec()

    def _open_production_studio(self) -> None:
        from sports_shorts.ui.production_studio_dialog import ProductionStudioDialog

        selected = self._selected_candidates()
        if not selected:
            QMessageBox.information(
                self,
                tr("No highlights selected"),
                tr("Select at least one accepted highlight first."),
            )
            return
        try:
            dialog = ProductionStudioDialog(
                self.repository,
                self.source,
                self._all_candidates,
                initial_composition=self.composition_config,
                initial_edit_plan=self.edit_plan,
                initial_style_metadata=self.active_style_metadata,
                parent=self,
            )
        except SportsShortsError as exc:
            QMessageBox.warning(self, tr("Timeline & Batch Studio"), tr(str(exc)))
            return
        dialog.exec()
        self._refresh_history()

    def _selected_candidates(self) -> list[HighlightCandidate]:
        return [self._candidates_by_id[key] for key in self._candidate_order]

    def _config(self) -> RenderConfig:
        mode = OutputMode(self.mode_combo.currentData())
        if self.keep_exact_timings_checkbox.isChecked():
            min_seg_ms = 1_000
            max_seg_ms = 600_000
            pre_roll_ms = 0
            post_roll_ms = 0
            max_outputs = self.max_outputs.value()
            if mode in {OutputMode.PER_CANDIDATE, OutputMode.MULTIPLE_SHORTS} and self._candidate_order:
                max_outputs = max(max_outputs, min(100, len(self._candidate_order)))
        else:
            min_seg_ms = round(self.minimum_seconds.value() * 1000)
            max_seg_ms = round(self.maximum_seconds.value() * 1000)
            pre_roll_ms = round(self.pre_roll.value() * 1000)
            post_roll_ms = round(self.post_roll.value() * 1000)
            max_outputs = self.max_outputs.value()
        raw_fps_data = self.frame_rate_combo.currentData()
        output_fps: int | None = None
        motion_interp = MotionInterpolationMode.FAST
        if isinstance(raw_fps_data, str) and raw_fps_data != "source":
            fps_part, _, mode_part = raw_fps_data.partition(":")
            output_fps = int(fps_part)
            if mode_part == MotionInterpolationMode.OPTICAL_FLOW.value:
                motion_interp = MotionInterpolationMode.OPTICAL_FLOW
        elif isinstance(raw_fps_data, int):
            output_fps = raw_fps_data
        return RenderConfig(
            output_directory=Path(self.output_directory.text()),
            mode=mode,
            target_duration_ms=round(self.target_seconds.value() * 1000),
            min_segment_duration_ms=min_seg_ms,
            max_segment_duration_ms=max_seg_ms,
            max_outputs=max_outputs,
            pre_roll_ms=pre_roll_ms,
            post_roll_ms=post_roll_ms,
            overlap_handling=OverlapHandling(self.overlap_combo.currentData()),
            output_frame_rate=output_fps,
            motion_interpolation=motion_interp,
            composition=self.composition_config,
            edit_plan=self.edit_plan,
            style_metadata=self.active_style_metadata,
            rally_hud=self._rally_hud_config(),
        )

    def _sync_rally_hud_controls(self) -> None:
        bar_on = self.progress_bar_checkbox.isChecked()
        hit_on = self.hit_counter_checkbox.isChecked()
        tight_on = self.tight_trim_checkbox.isChecked()
        sfx_on = self.smash_sfx_checkbox.isChecked()
        yt_on = self.yt_metadata_checkbox.isChecked()
        self.hit_position_combo.setEnabled(hit_on)
        self.hit_label_combo.setEnabled(hit_on)
        self.progress_style_combo.setEnabled(bar_on)
        self.publish_pace_combo.setEnabled(yt_on)
        self.best_moment_edit.setEnabled(yt_on)
        stepped = bar_on and self.progress_style_combo.currentData() == ProgressBarMode.STEPPED.value
        self.hud_delta_spin.setEnabled(hit_on or stepped or tight_on or sfx_on or yt_on)

    def _rally_hud_config(self) -> RallyHudConfig:
        hit_on = self.hit_counter_checkbox.isChecked()
        bar_on = self.progress_bar_checkbox.isChecked()
        tight_on = self.tight_trim_checkbox.isChecked()
        sfx_on = self.smash_sfx_checkbox.isChecked()
        yt_on = self.yt_metadata_checkbox.isChecked()
        if not hit_on and not bar_on and not tight_on and not sfx_on and not yt_on:
            return RallyHudConfig()
        counter_y = float(self.hit_position_combo.currentData() or 0.68)
        counter_fmt = str(self.hit_label_combo.currentData() or "HITS: {count}")
        max_per_day = int(self.publish_pace_combo.currentData() or 1)
        return RallyHudConfig(
            enable_hit_counter=hit_on,
            enable_progress_bar=bar_on,
            counter_label_format=counter_fmt,
            counter_y_ratio=counter_y,
            progress_bar_mode=ProgressBarMode(str(self.progress_style_combo.currentData() or "smooth")),
            delta=round(self.hud_delta_spin.value(), 3),
            tight_trim_enabled=tight_on,
            loop_audio_polish=tight_on,
            enable_smash_sfx=sfx_on,
            export_youtube_metadata=yt_on,
            best_moment_note=self.best_moment_edit.text().strip(),
            publish_max_per_day=max_per_day,
        )

    def _set_status(self, message: str, tone: str = "info") -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(_STATUS_STYLES.get(tone, _STATUS_STYLES["info"]))

    def _format_working_message(self, localized_message: str) -> str:
        if self._export_started_at is None:
            return localized_message
        elapsed = max(0, int(time.monotonic() - self._export_started_at))
        mins, secs = divmod(elapsed, 60)
        return f"{localized_message} · {mins:02d}:{secs:02d}"

    def _refresh_elapsed_status(self) -> None:
        if self.worker is None or not self._current_progress_message:
            return
        self._set_status(self._format_working_message(self._current_progress_message), tone="working")

    def _start_generation(self) -> None:
        if self.worker is not None:
            return
        if not self._candidate_order:
            QMessageBox.information(
                self,
                tr("No accepted highlights selected"),
                tr("Accept or adjust one or more highlights in the review panel, then select them here."),
            )
            return
        try:
            config = self._config()
        except ValueError as exc:
            QMessageBox.warning(self, tr("Check export settings"), tr(str(exc)))
            return
        self.progress.setValue(0)
        self.progress.show()
        self._export_started_at = time.monotonic()
        self._current_progress_message = tr("Starting safe MP4 export…")
        self._set_status(self._format_working_message(self._current_progress_message), tone="working")
        self._elapsed_timer.start()
        self._set_busy(True)
        self.worker = ClipWorker(self.repository, self.source, self._selected_candidates(), config)
        self.worker.progress_changed.connect(self._progress_changed)
        self.worker.generation_succeeded.connect(self._generation_succeeded)
        self.worker.generation_failed.connect(self._generation_failed)
        self.worker.generation_cancelled.connect(self._generation_cancelled)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _progress_changed(self, percent: int, message: str) -> None:
        self.progress.setValue(percent)
        self._current_progress_message = tr(message)
        self._set_status(self._format_working_message(self._current_progress_message), tone="working")

    def _generation_succeeded(self, result: RenderResult) -> None:
        self._elapsed_timer.stop()
        self._export_started_at = None
        note = f" · {' '.join(tr(w) for w in result.warnings)}" if result.warnings else ""
        qa_note = ""
        if result.quality_reports:
            passed_count = sum(1 for r in result.quality_reports if r.passed)
            qa_note = f" · QA {passed_count}/{len(result.quality_reports)} passed"
        self._set_status(
            tr(f"Export complete · {len(result.outputs)} MP4 file(s) saved{qa_note}.{note}"),
            tone="success",
        )
        self.progress.setValue(100)
        self._refresh_history()
        if result.outputs:
            for row in range(self.output_list.count()):
                item = self.output_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == str(result.outputs[0].file_path):
                    self.output_list.setCurrentItem(item)
                    break

    def _generation_failed(self, message: str) -> None:
        self._elapsed_timer.stop()
        self._export_started_at = None
        self._set_status(tr(message), tone="error")

    def _generation_cancelled(self) -> None:
        self._elapsed_timer.stop()
        self._export_started_at = None
        self._set_status(
            tr("Export cancelled. Temporary and incomplete outputs were removed."),
            tone="info",
        )

    def _worker_finished(self) -> None:
        self._elapsed_timer.stop()
        self._export_started_at = None
        worker = self.worker
        self.worker = None
        self._set_busy(False)
        if worker:
            worker.deleteLater()

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.candidate_table,
            self.move_up_button,
            self.move_down_button,
            self.approve_all_button,
            self.clear_selection_button,
            self.edit_clip_text_button,
            self.mode_combo,
            self.keep_exact_timings_checkbox,
            self.target_seconds,
            self.minimum_seconds,
            self.maximum_seconds,
            self.max_outputs,
            self.pre_roll,
            self.post_roll,
            self.overlap_combo,
            self.frame_rate_combo,
            self.style_button,
            self.composition_button,
            self.effects_button,
            self.text_overlays_button,
            self.hit_counter_checkbox,
            self.hit_position_combo,
            self.hit_label_combo,
            self.progress_bar_checkbox,
            self.progress_style_combo,
            self.hud_delta_spin,
            self.tight_trim_checkbox,
            self.smash_sfx_checkbox,
            self.yt_metadata_checkbox,
            self.publish_pace_combo,
            self.best_moment_edit,
            self.studio_button,
            self.browse_button,
            self.edit_output_text_button,
            self.delete_output_button,
            self.generate_button,
        ):
            widget.setEnabled(not busy)
        self.cancel_button.setText(tr("Cancel export") if busy else tr("Close"))
        self.cancel_button.setEnabled(True)
        if not busy:
            self.progress.hide()
            has_selected = bool(self._candidate_order)
            self.style_button.setEnabled(has_selected)
            self.composition_button.setEnabled(has_selected)
            self.effects_button.setEnabled(has_selected)
            self.text_overlays_button.setEnabled(has_selected)
            self.edit_clip_text_button.setEnabled(has_selected)
            self.studio_button.setEnabled(has_selected)
            self._sync_rally_hud_controls()
            has_item = self.output_list.currentItem() is not None
            self.delete_output_button.setEnabled(has_item)
            self.edit_output_text_button.setEnabled(has_item and self.play_button.isEnabled())
            self._update_mode_controls()

    def _refresh_history(self) -> None:
        current_path = self.output_list.currentItem().data(Qt.ItemDataRole.UserRole) if self.output_list.currentItem() else None
        self.output_list.clear()
        self._outputs_by_path.clear()
        try:
            outputs = self._render_repository.list_outputs(self.source.source_id)
        except SportsShortsError as exc:
            self._set_status(tr(str(exc)), tone="error")
            return
        for output in outputs:
            self._outputs_by_path[str(output.file_path)] = output
            exists = output.file_path.is_file()
            state = "" if exists else f" · {tr('missing file')}"
            item = QListWidgetItem(
                f"{output.file_path.name} · {_time(output.duration_ms)} · {output.width}×{output.height}{state}"
            )
            item.setData(Qt.ItemDataRole.UserRole, str(output.file_path))
            self.output_list.addItem(item)
            if current_path and str(output.file_path) == current_path:
                self.output_list.setCurrentItem(item)
        if not outputs:
            self.output_details.setText(tr("Exports for this source will appear here."))
            self.play_button.setEnabled(False)
            self.edit_output_text_button.setEnabled(False)
            self.delete_output_button.setEnabled(False)
            self.copy_yt_title_button.setEnabled(False)
        self._refresh_publish_plan_button()

    def _refresh_publish_plan_button(self) -> None:
        folder = Path(self.output_directory.text()).expanduser().resolve()
        self.open_publish_plan_button.setEnabled((folder / "publish_schedule.md").is_file())

    def _output_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self.preview_player.stop()
        if current is None:
            self.preview_player.setSource(QUrl())
            self.play_button.setEnabled(False)
            self.edit_output_text_button.setEnabled(False)
            self.delete_output_button.setEnabled(False)
            self.copy_yt_title_button.setEnabled(False)
            return
        output = self._outputs_by_path.get(current.data(Qt.ItemDataRole.UserRole))
        if output is None:
            self.edit_output_text_button.setEnabled(False)
            self.delete_output_button.setEnabled(False)
            self.copy_yt_title_button.setEnabled(False)
            return
        self.delete_output_button.setEnabled(self.worker is None)
        if output.file_path.is_file():
            self.preview_player.setSource(QUrl.fromLocalFile(str(output.file_path)))
            self.play_button.setEnabled(True)
            self.edit_output_text_button.setEnabled(self.worker is None)
        else:
            self.preview_player.setSource(QUrl())
            self.play_button.setEnabled(False)
            self.edit_output_text_button.setEnabled(False)
        from sports_shorts.rally_hud.hook_generator import YouTubeMetadataPack

        yt_pack = YouTubeMetadataPack.load_for_video(output.file_path) if output.file_path.is_file() else None
        self.copy_yt_title_button.setEnabled(yt_pack is not None)
        audio_text = f" · {output.audio_codec}" if output.audio_codec else " · no audio"
        details = f"{output.video_codec}{audio_text} · {output.frame_rate or 'source'} fps\n{output.file_path}"
        if yt_pack is not None:
            details += f"\nYT Title: {yt_pack.primary_title}"
        self.output_details.setText(details)
        self._refresh_publish_plan_button()

    def _delete_selected_output(self) -> None:
        if self.worker is not None:
            return
        current = self.output_list.currentItem()
        if current is None:
            return
        output = self._outputs_by_path.get(current.data(Qt.ItemDataRole.UserRole))
        if output is None:
            return
        answer = QMessageBox.question(
            self,
            tr("Delete exported clip?"),
            tr(
                f"Delete '{output.file_path.name}' from the exports folder and history? "
                "Your original source video will never be modified."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # Release Windows media file lock before unlinking the MP4.
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        QApplication.processEvents()
        protected = (Path(self.source.local_path).resolve(),) if self.source.local_path else ()
        try:
            self._render_repository.delete_output(
                output.output_id,
                delete_file=True,
                protected_paths=protected,
            )
        except SportsShortsError as exc:
            self._set_status(tr(str(exc)), tone="error")
            return
        self._refresh_history()
        self._set_status(
            tr(f"Deleted '{output.file_path.name}'. You can re-export right into the same exports folder."),
            tone="info",
        )

    def _open_export_folder(self) -> None:
        folder = Path(self.output_directory.text()).expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _copy_selected_yt_title(self) -> None:
        current = self.output_list.currentItem()
        if current is None:
            return
        output = self._outputs_by_path.get(current.data(Qt.ItemDataRole.UserRole))
        if output is None or not output.file_path.is_file():
            return
        from sports_shorts.rally_hud.hook_generator import YouTubeMetadataPack

        yt_pack = YouTubeMetadataPack.load_for_video(output.file_path)
        if yt_pack is None:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(yt_pack.primary_title)
        self._set_status(tr(f"Copied YouTube title: {yt_pack.primary_title}"), tone="success")

    def _open_publish_plan(self) -> None:
        folder = Path(self.output_directory.text()).expanduser().resolve()
        plan_md = folder / "publish_schedule.md"
        if plan_md.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(plan_md)))
        else:
            self._set_status(tr("No upload schedule found yet. Enable 'YT Titles & Plan' and export."), tone="info")

    def _open_player_market(self) -> None:
        from sports_shorts.ui.player_market_dialog import PlayerMarketDialog

        folder = Path(self.output_directory.text()).expanduser().resolve()
        PlayerMarketDialog(output_directory=folder, parent=self).exec()

    def _toggle_preview(self) -> None:
        if self.preview_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.preview_player.pause()
        else:
            self.preview_player.play()

    def _preview_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText(
            tr("Pause preview") if state == QMediaPlayer.PlaybackState.PlayingState else tr("Play selected")
        )

    def _preview_error(self, _error: QMediaPlayer.Error, error_string: str) -> None:
        if error_string:
            self.output_details.setText(tr(f"Preview could not play this file: {error_string}"))

    def reject(self) -> None:
        if self.worker is not None:
            self._request_cancel()
            return
        self._elapsed_timer.stop()
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        if self.worker is not None:
            self._request_cancel()
            event.ignore()
            return
        self._elapsed_timer.stop()
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        event.accept()

    def _request_cancel(self) -> None:
        if self.worker is not None:
            self._elapsed_timer.stop()
            self._set_status(tr("Cancelling export safely…"), tone="warning")
            self.cancel_button.setEnabled(False)
            self.worker.cancel()


def _composition_summary(config: CompositionConfig) -> str:
    from sports_shorts.composition.models import FramingMode

    mode = config.framing_mode.value.replace("_", " ")
    if config.framing_mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}:
        fb = config.low_confidence_fallback.value.replace("_", " ")
        return f"Composition: {config.aspect_ratio.value} · {mode} ({fb})…"
    return f"Composition: {config.aspect_ratio.value} · {mode}…"


def _effects_summary(plan: EditPlan) -> str:
    active = len(plan.enabled_operations())
    presets = sum(1 for p in (plan.zoom_preset.value, plan.slowmo_preset.value) if p != "off")
    total = active + presets
    if total == 0:
        return "Effects & captions: Default (clean)…"
    return f"Effects & captions: {total} active…"


def _text_overlays_summary(plan: EditPlan) -> str:
    from sports_shorts.editing.models import OperationType

    active = len(plan.enabled_operations(OperationType.TEXT_OVERLAY))
    if active == 0:
        return "Text overlays: None (open editor)…"
    return f"Text overlays: {active} layer(s)…"


def _time(milliseconds: int) -> str:
    seconds, remainder = divmod(max(0, milliseconds), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}.{remainder // 100:01}"
    return f"{minutes:02}:{seconds:02}.{remainder // 100:01}"
