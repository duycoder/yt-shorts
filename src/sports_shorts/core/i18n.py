"""Bilingual English / Vietnamese (Tiếng Việt) localization with live Qt widget-tree translation."""

from __future__ import annotations

import re
from typing import Any

SUPPORTED_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("en", "English"),
    ("vi", "Tiếng Việt"),
)

_CURRENT_LANGUAGE: str = "en"


def get_language() -> str:
    return _CURRENT_LANGUAGE


def set_language(language: str) -> str:
    global _CURRENT_LANGUAGE
    code = (language or "en").strip().lower()
    if code not in {"en", "vi"}:
        raise ValueError(f"Unsupported language code: {language!r}")
    _CURRENT_LANGUAGE = code
    return _CURRENT_LANGUAGE


VI_TRANSLATIONS: dict[str, str] = {
    # App & Main Window
    "AI Sports Shorts Generator": "AI Sports Shorts Generator — Tạo Video Ngắn Thể Thao",
    "No project open": "Chưa mở dự án",
    "Create a project folder or open an existing project.": "Tạo thư mục dự án mới hoặc mở dự án có sẵn.",
    "Create or open a project to begin.": "Tạo hoặc mở một dự án để bắt đầu.",
    "Create Project": "Tạo dự án",
    "Create Project…": "Tạo dự án…",
    "Open Project": "Mở dự án",
    "Open Project…": "Mở dự án…",
    "Recent Projects": "Dự án gần đây",
    "No recent projects yet": "Chưa có dự án gần đây",
    "Clear recent projects": "Xóa danh sách gần đây",
    "Choose Project Folder": "Chọn thư mục tạo dự án",
    "Open Project Folder": "Mở thư mục dự án",
    "Project folder not found": "Không tìm thấy thư mục dự án",
    "missing": "không tồn tại",
    "Project": "Dự án",
    "Project name:": "Tên dự án:",
    "Settings & Diagnostics": "Cài đặt · Chẩn đoán",
    "Settings, Privacy & Diagnostics…": "Cài đặt, Bảo mật & Chẩn đoán…",
    "Import Local Video": "Nhập video từ máy",
    "YouTube video URL (authorization required)": "Đường dẫn YouTube (yêu cầu quyền sở hữu / cấp phép)",
    "I own or am authorized to process this video": "Tôi sở hữu hoặc được phép xử lý video này",
    "Confirm you have permission to process the video.": "Xác nhận bạn có quyền hợp pháp để xử lý video.",
    "Validate URL": "Kiểm tra URL",
    "URL validation is offline. This build does not retrieve or download online video.": "Kiểm tra URL hoạt động ngoại tuyến. Bản dựng này không tải video trực tuyến.",
    "This URL has no locally acquired media. Import an authorized local video to preview it.": "URL này không có tệp video cục bộ. Hãy nhập một video hợp lệ từ máy để xem trước.",
    "Play": "Phát",
    "Pause": "Tạm dừng",
    "Loop candidate": "Lặp lại đoạn chọn",
    "Auto-stop at end": "Tự dừng cuối đoạn",
    "Automatically pause playback when reaching the end of the selected highlight.": "Tự động tạm dừng phát khi chạy đến hết đoạn nổi bật đang xem.",
    "Paused at end of selected highlight.": "Đã tự động dừng ở cuối pha nổi bật.",
    "Duration": "Thời lượng",
    "Resolution": "Độ phân giải",
    "Frame rate": "Tốc độ khung hình",
    "Video codec": "Codec video",
    "Audio streams": "Luồng âm thanh",
    "Container": "Định dạng chứa",
    "File size": "Dung lượng",
    "Bit rate": "Tốc độ bit",
    "Cancel Import": "Hủy nhập",
    "Cancel Analysis": "Hủy phân tích",
    "Highlight review · heuristic ranking aid, not probability": "Duyệt pha nổi bật · hỗ trợ xếp hạng heuristic, không phải xác suất tuyệt đối",
    "Sport profile": "Bộ môn thể thao",
    "Sensitivity": "Độ nhạy",
    "Conservative": "Thận trọng",
    "Balanced": "Cân bằng",
    "Exploratory": "Mở rộng",
    "Frame interval": "Chu kỳ lấy mẫu",
    "Analyze Highlights": "Phân tích nổi bật",
    "Generate Shorts": "Tạo Video Ngắn",
    "Timeline & Batch Studio": "Dựng Timeline · Hàng loạt",
    "Timeline & Batch Studio…": "Dựng Timeline · Hàng loạt…",
    "Accept": "Chấp nhận",
    "Accept All": "Chấp nhận tất cả",
    "All proposed highlights accepted for export.": "Đã duyệt tất cả các đoạn đề xuất để sẵn sàng xuất video.",
    "Reject": "Từ chối",
    "Reject All": "Từ chối tất cả",
    "Reject all highlights?": "Từ chối tất cả các pha nổi bật?",
    "Mark all highlights in this list as Rejected? You can still accept any of them again.": "Đánh dấu tất cả các pha trong danh sách này là Từ chối? Bạn vẫn có thể Chấp nhận lại bất kỳ pha nào sau đó.",
    "All highlights marked as Rejected.": "Đã đánh dấu Từ chối tất cả các pha nổi bật.",
    "Could not reject candidates": "Không thể từ chối các đoạn đề xuất",
    "Save Boundaries": "Lưu mốc thời gian",
    "Add Missed Moment": "Thêm pha bị sót",
    "Merge Selected": "Gộp đoạn chọn",
    "Split at Playhead": "Tách tại con trỏ",
    "Start": "Bắt đầu",
    "End": "Kết thúc",
    "Analyze a source or add a missed moment for review.": "Phân tích video nguồn hoặc thêm thủ công một khoảnh khắc để duyệt.",
    "No saved analysis for this source. Choose a sport profile and analyze it.": "Chưa có phân tích nào cho video này. Hãy chọn môn thể thao và nhấn Phân tích nổi bật.",
    "No moments passed this sensitivity threshold. Try Exploratory or mark a missed moment manually.": "Không có khoảnh khắc nào vượt ngưỡng độ nhạy này. Thử chế độ Mở rộng hoặc tự đánh dấu thủ công.",
    "Source selected. Use Play or the timeline slider to preview and seek.": "Đã chọn video nguồn. Nhấn Phát hoặc kéo thanh thời gian để xem trước và tua.",
    "Source file was moved or deleted on disk. Open Settings & Diagnostics to relink it.": "Tệp video nguồn đã bị di chuyển hoặc xóa. Mở Cài đặt & Chẩn đoán để liên kết lại.",
    "Starting media inspection…": "Đang kiểm tra thông số video…",
    "Starting local highlight analysis…": "Đang phân tích pha nổi bật cục bộ…",
    "Starting safe MP4 export…": "Đang bắt đầu xuất MP4 an toàn…",
    "Video imported. The original file remains in its current location and was not modified.": "Đã nhập video. Tệp gốc giữ nguyên vị trí và hoàn toàn không bị chỉnh sửa.",
    "Video import failed": "Nhập video thất bại",
    "Import cancelled. No project record was saved.": "Đã hủy nhập video. Không có bản ghi nào được lưu.",
    "Analysis cancelled safely. No partial run or candidate was saved.": "Đã hủy phân tích an toàn. Không lưu dữ liệu dở dang.",
    "Cancelling import safely…": "Đang hủy nhập an toàn…",
    "Cancelling analysis safely…": "Đang hủy phân tích an toàn…",
    "Cancelling export safely…": "Đang hủy xuất video an toàn…",
    "Missed moment added for human review.": "Đã thêm khoảnh khắc bị sót để bạn duyệt.",
    "Highlight analysis failed": "Phân tích nổi bật thất bại",
    "Run analysis again?": "Chạy lại phân tích?",
    "This creates a new analysis run. Earlier accepted and edited candidates will be preserved. Continue?": "Thao tác này tạo lượt phân tích mới và vẫn giữ nguyên các đoạn bạn đã duyệt trước đó. Tiếp tục?",
    "Merge reviewed candidates?": "Gộp các đoạn đã duyệt?",
    "Merging changes the selected candidates to Rejected and adds one merged candidate. Continue?": "Gộp sẽ chuyển các đoạn đã chọn sang Từ chối và tạo một đoạn gộp mới. Tiếp tục?",
    "Split reviewed candidate?": "Tách đoạn đã duyệt?",
    "This marks the selected candidate Rejected and adds two proposed candidates. Continue?": "Thao tác này đánh dấu đoạn chọn là Từ chối và tạo hai đoạn đề xuất mới. Tiếp tục?",
    "Cancellation is still finishing. Close the app again in a moment.": "Đang hoàn tất hủy tác vụ. Vui lòng đóng ứng dụng lại sau giây lát.",
    "Clip generation panel closed.": "Đã đóng bảng tạo Video Ngắn.",
    "Timeline & Batch Studio closed.": "Đã đóng bảng Dựng Timeline & Hàng loạt.",
    "No project open": "Chưa mở dự án",
    "General Sports": "Thể thao tổng hợp",
    "Badminton": "Cầu lông",
    "Football / Soccer": "Bóng đá",
    "Basketball": "Bóng rổ",
    "Tennis": "Quần vợt",
    "General": "Tổng hợp",
    "Football": "Bóng đá",

    # V1.2 Multi-Sport Semantic Highlights & Participants
    "Highlight type": "Loại highlight",
    "Subject": "Đối tượng",
    "Participant": "VĐV / Cặp / Đội",
    "Participants & Tagging…": "VĐV · Gắn thẻ…",
    "Build from Tags": "Tạo từ thẻ thủ công",
    "All eligible": "Tất cả đối tượng",
    "All": "Tất cả",
    "Player": "VĐV đơn (Player)",
    "Pair": "Đôi (Pair)",
    "Team": "Đội (Team)",
    "General Highlights (Heuristic)": "Nổi bật tổng hợp (Heuristic)",
    "Smash Highlights": "Cú đập cầu (Smash)",
    "Best Rallies": "Pha cầu hay (Rally)",
    "Defense Highlights": "Phòng thủ (Defense)",
    "Manual Selection": "Tự chọn thủ công",
    "Goals (Future)": "Bàn thắng (Sắp có)",
    "Dunks (Future)": "Úp rổ (Sắp có)",
    "Winners (Future)": "Cú đánh ăn điểm (Sắp có)",
    "Available": "Sẵn sàng",
    "Experimental": "Thử nghiệm",
    "Heuristic": "Heuristic",
    "Manual only": "Chỉ thủ công",
    "Unavailable": "Chưa khả dụng",
    "Mode & Subject": "Chế độ · Đối tượng",
    "Clip ordering": "Thứ tự đoạn",
    "Best ranked first": "Xếp hạng cao trước",
    "Match chronological order": "Theo thứ tự thời gian trận đấu",
    "Exclude duplicate broadcast replays": "Bỏ pha quay lại trùng (Replay)",
    "Setup before smash (ms)": "Đệm trước cú đập (ms)",
    "Outcome after smash (ms)": "Đệm sau cú đập (ms)",
    "Minimum rally duration (s)": "Thời lượng pha cầu tối thiểu (s)",
    "Include explicitly marked partial rallies": "Gồm cả pha cầu cắt dở (đánh dấu rõ)",
    "Prefer full rally context when available": "Ưu tiên giữ trọn pha cầu khi có",
    "Incoming attack lead-in (ms)": "Giữ pha tấn công đến trước đó (ms)",
    "Participants & Manual Semantic Tagging": "Quản lý VĐV & Gắn thẻ sự kiện thủ công",
    "Participants": "VĐV / Cặp / Đội",
    "Manual Semantic Tagging": "Gắn thẻ sự kiện thủ công",
    "Name": "Tên hiển thị",
    "Type": "Loại",
    "Add / Update Participant": "Thêm / Cập nhật VĐV",
    "Remove Selected": "Xóa mục chọn",
    "Event type": "Loại sự kiện",
    "Role": "Vai trò",
    "Completeness": "Độ trọn vẹn",
    "Complete": "Trọn vẹn",
    "Partial": "Một phần (cắt dở)",
    "Ambiguous": "Chưa rõ biên",
    "Broadcast replay": "Pha quay lại (Replay)",
    "Replay group ID": "Mã nhóm trùng lặp",
    "Evidence note": "Ghi chú bằng chứng",
    "Use Playhead": "Lấy mốc con trỏ",
    "Add Tagged Event": "Thêm thẻ sự kiện",
    "Delete Event": "Xóa sự kiện",
    "Build Candidates for Current Mode": "Tạo đề xuất cho chế độ hiện tại",
    "Unknown participant": "Chưa xác định VĐV",
    "Export Settings": "Cấu hình xuất video",
    "Output Profile": "Cấu hình xuất video",
    "Automatic detection unavailable; use Participants & Tagging to tag events manually.": "Chưa có AI phát hiện tự động; hãy dùng 'VĐV · Gắn thẻ…' để gắn thẻ sự kiện thủ công.",
    "Manual selection workflow: mark or tag moments directly for review and compilation.": "Chế độ thủ công: tự đánh dấu hoặc gắn thẻ sự kiện để duyệt và ghép Video Ngắn.",
    "Heuristic local analysis ready (motion/audio ranking aid, not semantic action recognition).": "Phân tích Heuristic cục bộ sẵn sàng (xếp hạng chuyển động/âm thanh, không phải nhận diện động tác chuyên sâu).",
    "Experimental automatic detector ready (not yet evaluated on a held-out benchmark).": "Bộ phát hiện tự động thử nghiệm đã sẵn sàng (chưa đánh giá trên tập chuẩn độc lập).",
    "Evaluated automatic detector ready.": "Bộ phát hiện tự động đã kiểm định sẵn sàng.",
    "Scanning court camera angles & player movement…": "Đang quét góc máy sân cầu & chuyển động VĐV…",
    "Measuring shuttle-hit cadence & crowd energy…": "Đang đo nhịp chạm cầu & năng lượng khán giả…",
    "Segmenting badminton rallies and boundaries…": "Đang tách từng pha cầu (rally) và mốc thời gian…",
    "Saving detected rallies without altering prior reviews…": "Đang lưu các pha cầu vừa phát hiện (giữ nguyên các pha đã duyệt)…",
    "Badminton rally analysis was cancelled. No results were saved.": "Đã hủy phân tích pha cầu lông. Không lưu dữ liệu dở dang.",
    "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH before analyzing rallies.": "Không tìm thấy FFmpeg. Hãy cài FFmpeg và thêm thư mục bin vào PATH trước khi phân tích pha cầu.",

    # Clip Generation Dialog (Phase 3)
    "Accepted highlights · check to include, move to set order": "Pha nổi bật đã duyệt · tích chọn để đưa vào video, di chuyển để sắp xếp thứ tự",
    "Use": "Chọn",
    "Highlight": "Đoạn nổi bật",
    "Source range": "Mốc nguồn",
    "Status": "Trạng thái",
    "Move Up": "Lên trên",
    "Move Down": "Xuống dưới",
    "Select & Approve All": "Chọn và Duyệt tất cả",
    "Clear Selection": "Bỏ chọn tất cả",
    "Check this box to approve and include this highlight in the export.": "Tích ô này để duyệt và đưa đoạn nổi bật vào video xuất.",
    "Proposed": "Đề xuất",
    "Accepted": "Đã duyệt",
    "Edited": "Đã chỉnh sửa",
    "Rejected": "Từ chối",
    "Output mode": "Chế độ xuất",
    "Clip timing": "Mốc cắt đoạn",
    "Keep exact selected clips (focus on Effects)": "Giữ nguyên mốc pha đã chọn (chỉ tập trung Hiệu ứng)",
    "Combine selected": "Gộp các đoạn đã chọn",
    "One per highlight": "Mỗi pha một video",
    "Multiple Shorts": "Chia nhiều Video Ngắn",
    "Target duration": "Thời lượng mục tiêu",
    "Minimum segment": "Đoạn tối thiểu",
    "Maximum segment": "Đoạn tối đa",
    "Maximum Shorts": "Số Video Ngắn tối đa",
    "Pre-roll": "Đệm trước",
    "Post-roll": "Đệm sau",
    "Overlapping moments": "Xử lý đoạn trùng nhau",
    "Ask me to review": "Yêu cầu tôi tự duyệt",
    "Merge overlapping moments": "Tự gộp đoạn trùng",
    "Trim overlap from later moment": "Cắt phần trùng ở đoạn sau",
    "Output frame rate": "Tốc độ khung hình xuất",
    "Preserve source": "Giữ theo video gốc",
    "Style preset": "Phong cách dựng",
    "Style: None (manual settings)…": "Phong cách: Không (tùy chỉnh thủ công)…",
    "Framing": "Khung hình dọc",
    "Framing…": "Khung hình…",
    "Effects & captions": "Hiệu ứng · phụ đề",
    "Effects & Captions…": "Hiệu ứng · Phụ đề…",
    "Text overlays": "Chữ lớp phủ (9:16)",
    "Text overlays: None (open editor)…": "Chữ lớp phủ: Chưa có (mở trình chèn chữ)…",
    "Text Overlay Editor": "Trình chèn chữ (9:16)",
    "Text Overlay Editor (9:16)": "Trình chèn chữ lớp phủ (9:16)",
    "Text Overlay Editor closed.": "Đã đóng Trình chèn chữ.",
    "Open Text Overlay Editor (9:16)…": "Mở Trình chèn chữ (9:16)…",
    "Edit Text…": "Chèn chữ…",
    "Edit Clip Text / Render…": "Chèn chữ & Xuất từng clip…",
    "Editing clip:": "Đang chỉnh clip:",
    "Prev Clip": "< Clip trước",
    "Next Clip": "Clip tiếp >",
    "Copy Text from Prev Clip": "Chép chữ từ clip trước",
    "The previous clip does not have any text layers yet.": "Clip trước chưa có lớp chữ nào để sao chép.",
    "Copy Style to Clips…": "Chép sang clip khác…",
    "Copy Style to Other Clips": "Sao chép style sang các clip khác",
    "Copy Selected Text & Style to Other Clips": "Sao chép chữ đã chọn & cấu hình sang các clip khác",
    "Clone Selected Text & Style to Other Clips…": "Nhân bản chữ chọn & cấu hình sang clip khác…",
    "Duplicate Row": "Nhân bản dòng",
    "Copy from:": "Nguồn sao chép:",
    "What to copy": "Chế độ sao chép",
    "Copy selected text & full config (content, style, position, timing, animations)": "Chép các dòng chữ đang chọn + toàn bộ cấu hình (chữ, phông, màu, vị trí, thời gian, hiệu ứng)",
    "Replace existing text on target clips (uncheck to append)": "Thay thế chữ cũ trên clip đích (bỏ tích để chèn thêm vào)",
    "Copy style only (keep each clip's own text content)": "Chỉ chép Style — phông, màu, viền, bóng, nền, hiệu ứng (giữ nguyên chữ từng clip)",
    "Copy style + text template (clone layers to selected clips)": "Chép cả Style + Nội dung chữ mẫu (tạo / thay thế cho các clip đã chọn)",
    "Also sync text position (X / Y)": "Đồng bộ luôn vị trí chữ (X / Y)",
    "Select target clips:": "Chọn các clip muốn áp dụng:",
    "Select All": "Chọn hết",
    "Apply to Selected Clips": "Áp dụng cho các clip đã chọn",
    "Select at least one target clip.": "Hãy tích chọn ít nhất một clip đích.",
    "Add at least one text layer on this clip first.": "Hãy thêm ít nhất một lớp chữ trên clip hiện tại trước.",
    "Only 1 clip is currently approved in this editor, so there are no other target clips yet. Approve or check more highlights in the main window or Generate Shorts dialog, then reopen this editor.": "Hiện chỉ có 1 clip được duyệt trong phiên này nên chưa có clip đích khác. Hãy bấm 'Chấp nhận' hoặc tích chọn thêm các clip khác ở màn hình chính / bảng Tạo Video Ngắn, rồi mở lại Trình chèn chữ.",
    "Open 9:16 Clip…": "Mở video 9:16…",
    "Apply Preset": "Áp dụng mẫu",
    "Load Default Example": "Nạp mẫu mặc định",
    "Text layers · order, timing & visibility": "Danh sách chữ · thứ tự, thời gian & bật/tắt",
    "+ Add Text": "+ Thêm chữ",
    "Create Sequence…": "Tạo chuỗi chữ…",
    "Create Text Sequence": "Tạo chuỗi chữ theo thứ tự",
    "Create Sequence": "Tạo chuỗi chữ",
    "Enter one text item per line. Each line becomes an independent, editable text layer.": "Nhập mỗi mục chữ trên 1 dòng. Mỗi dòng sẽ trở thành một lớp chữ độc lập có thể chỉnh riêng.",
    "Tip: 'EP. 03' in the default example is the highlight series episode number, not the rally index.": "Gợi ý: 'EP. 03' trong mẫu mặc định là số tập của chuỗi video highlight, không phải số thứ tự pha cầu.",
    "Layout preset": "Mẫu bố cục",
    "Display style": "Kiểu hiển thị",
    "Stacked together (overlap in upper-center)": "Xếp chồng cùng lúc (ở vùng trên-giữa)",
    "One at a time (sequential)": "Hiện lần lượt từng dòng",
    "Start time": "Thời điểm bắt đầu",
    "Delay between lines": "Độ trễ giữa các dòng",
    "Visible duration": "Thời lượng hiển thị",
    "Replace existing text layers": "Thay thế các lớp chữ hiện có",
    "Enter at least one non-empty text line.": "Hãy nhập ít nhất một dòng chữ không rỗng.",
    "Up": "Lên",
    "Down": "Xuống",
    "Safe area": "Vùng an toàn",
    "Drag text directly on the 9:16 preview to reposition. Snaps to center.": "Kéo thả chữ trực tiếp trên khung 9:16 để đổi vị trí (tự hút vào chính giữa).",
    "Add text or create a sequence, drag on the 9:16 preview, then export or apply.": "Thêm chữ hoặc tạo chuỗi chữ, kéo thả trên khung 9:16 rồi bấm Xuất video hoặc Áp dụng.",
    "Export Video…": "Xuất video…",
    "Apply Text Overlays": "Áp dụng lớp chữ",
    "Text · Timing": "Nội dung · Thời gian",
    "On": "Bật",
    "Text": "Nội dung",
    "Content": "Nội dung",
    "Enter text overlay…": "Nhập nội dung chữ…",
    "Timing": "Thời gian",
    "Style · Effects": "Kiểu chữ · Hiệu ứng",
    "Font & size": "Phông · cỡ chữ",
    "Format": "Định dạng",
    "Bold": "Đậm",
    "Italic": "Nghiêng",
    "Center": "Giữa",
    "Left": "Trái",
    "Right": "Phải",
    "Letter spacing": "Giãn chữ",
    "Opacity": "Độ mờ",
    "Text color": "Màu chữ",
    "Outline / Stroke": "Viền chữ",
    "Shadow": "Đổ bóng",
    "Background": "Nền chữ",
    "Position · Animation": "Vị trí · Hoạt ảnh",
    "Position": "Vị trí",
    "Center X": "Căn giữa ngang",
    "Entrance": "Hiệu ứng vào",
    "Exit": "Hiệu ứng ra",
    "Slide": "Trượt (Slide)",
    "Scale": "Phóng (Scale)",
    "Typewriter": "Gõ chữ (Typewriter)",
    "Sports Broadcast": "Phát sóng thể thao",
    "Minimal": "Tối giản",
    "No clip loaded · Click 'Open 9:16 Clip…' to choose a video": "Chưa mở video · Bấm 'Mở video 9:16…' để chọn tệp",
    "Open Existing 9:16 Video Clip": "Mở video 9:16 có sẵn",
    "Could not open video clip": "Không thể mở tệp video",
    "No clip loaded": "Chưa mở video",
    "Click 'Open 9:16 Clip…' to choose an existing video file before exporting.": "Hãy bấm 'Mở video 9:16…' để chọn tệp video trước khi xuất.",
    "No active text layers": "Chưa có lớp chữ nào đang bật",
    "Add or enable at least one text overlay before exporting.": "Hãy thêm hoặc bật ít nhất một lớp chữ trước khi xuất.",
    "Export Video with Text Overlays": "Xuất video kèm lớp chữ",
    "Invalid output path": "Đường dẫn xuất không hợp lệ",
    "An output path points to the source video. Choose another filename.": "Đường dẫn xuất trùng với tệp video gốc. Hãy chọn tên tệp khác.",
    "Rendering video with text overlays…": "Đang xuất video kèm lớp chữ…",
    "Open a 9:16 clip to preview text overlays": "Mở video 9:16 để xem trước lớp chữ",
    "Choose Text Color": "Chọn màu chữ",
    "Choose Outline Color": "Chọn màu viền chữ",
    "Choose Shadow Color": "Chọn màu đổ bóng",
    "Choose Background Color": "Chọn màu nền chữ",
    "missing file": "tệp bị thiếu",
    "Output folder": "Thư mục xuất",
    "Choose…": "Chọn…",
    "Browse…": "Duyệt…",
    "Export history · select a file to preview": "Lịch sử xuất · chọn tệp để xem trước",
    "Play selected": "Phát tệp chọn",
    "Pause preview": "Tạm dừng xem trước",
    "Delete clip": "Xóa video",
    "Open folder": "Mở thư mục",
    "Delete exported clip?": "Xóa video đã xuất?",
    "Refusing to delete a protected source video file.": "Từ chối xóa tệp video gốc được bảo vệ.",
    "Too many exported files in this folder. Clean up old clips or choose a new folder.": "Quá nhiều tệp đã xuất trong thư mục này. Hãy xóa bớt clip cũ hoặc chọn thư mục mới.",
    "No export selected.": "Chưa chọn tệp xuất nào.",
    "Exports for this source will appear here.": "Các video xuất từ nguồn này sẽ hiển thị tại đây.",
    "Review accepted highlights and export settings.": "Kiểm tra các pha nổi bật đã chọn và thông số xuất.",
    "Close": "Đóng",
    "Cancel": "Hủy",
    "Cancel export": "Hủy xuất",
    "Export cancelled. Temporary and incomplete outputs were removed.": "Đã hủy xuất video. Các tệp tạm và bản dở dang đã được dọn sạch.",
    "No accepted highlights selected": "Chưa chọn pha nổi bật nào",
    "Accept or adjust one or more highlights in the review panel, then select them here.": "Hãy Chấp nhận hoặc chỉnh sửa ít nhất một pha nổi bật trước rồi chọn tại đây.",
    "No highlights selected": "Chưa chọn pha nổi bật",
    "Select at least one accepted highlight first.": "Hãy chọn ít nhất một pha nổi bật đã duyệt trước.",
    "Check export settings": "Kiểm tra cài đặt xuất",

    # Composition Dialog (Phase 4)
    "Vertical Composition Preview": "Xem trước Khung hình dọc",
    "Framing & Sport Policy": "Khung hình & Chính sách theo môn",
    "Aspect ratio": "Tỷ lệ khung hình",
    "Framing mode": "Chế độ căn khung",
    "Smart tracking": "Theo dõi thông minh",
    "Smart Track": "Theo dõi thông minh (Smart Track)",
    "Broadcast-aware crop": "Cắt bảo vệ bảng điểm",
    "Broadcast Aware": "Bảo vệ bảng điểm (Broadcast Aware)",
    "Center crop": "Cắt chính giữa",
    "Center Crop": "Cắt chính giữa (Center Crop)",
    "Court fit (zoomed full court)": "Cận sân 62% (Cầu lông/Tennis · không mất cầu)",
    "Court Fit": "Cận sân 62% (Court Fit)",
    "Fit with background": "Giữ nguyên + nền phụ",
    "Fit with background (full frame)": "Giữ toàn khung 16:9 + nền mờ",
    "Fit Background": "Giữ toàn khung + Nền mờ (Fit Background)",
    "Manual keyframes": "Khung hình khóa thủ công",
    "Manual": "Tự chỉnh thủ công (Manual)",
    "Combined": "Gộp thành 1 video (Combined)",
    "Per Candidate": "Mỗi pha 1 video riêng (Per Candidate)",
    "Slow-mo: off": "Quay chậm: Tắt",
    "Slow-mo: peak_only": "Quay chậm: Chỉ pha đỉnh nhất",
    "Slow-mo: selective": "Quay chậm: Chọn lọc pha nổi bật",
    "Zoom: off": "Phóng cận: Tắt",
    "Zoom: subtle": "Phóng cận: Nhẹ (1.08x)",
    "Zoom: moderate": "Phóng cận: Vừa (1.15x)",
    "Zoom: strong": "Phóng cận: Mạnh (1.24x)",
    "Off": "Tắt",
    "Subtle": "Nhẹ",
    "Moderate": "Vừa",
    "Strong": "Mạnh",
    "Peak Only": "Chỉ pha đỉnh nhất",
    "Selective": "Chọn lọc",
    "Cinematic": "Điện ảnh",
    "Viral": "Bắt trend / Viral",
    "Broadcast": "Truyền hình / Phát sóng",
    "Storytelling": "Kể chuyện",
    "Hyper Edit": "Nhịp nhanh / Hyper",
    "Clean": "Gọn sạch",
    "Sport Specific": "Chuyên biệt theo môn",
    "Custom": "Tùy chỉnh",
    "Top Headline": "Tiêu đề trên cùng",
    "Lower Third": "Thanh chữ phía dưới",
    "Callout": "Nhãn nhấn mạnh",
    "Player Label": "Nhãn tên VĐV",
    "Fade": "Mờ dần (Fade)",
    "Slide Up": "Trượt lên (Slide Up)",
    "Pop": "Nảy bật (Pop)",
    "None": "Không",
    "Crisp Contrast": "Tương phản sắc nét",
    "Vibrant Court": "Màu sân rực rỡ",
    "Clean Neutral": "Trung tính tự nhiên",
    "Visual Guide (Stick-Man)…": "Minh họa trực quan (Người que)…",
    "? Visual Guide": "? Giải thích · Minh họa",
    "Visual Guide — How Each Setting Works": "Hướng dẫn trực quan — Giải thích từng chế độ (Minh họa người que)",
    "Framing Modes": "Khung hình dọc (Framing)",
    "Output Modes & Pacing": "Chế độ xuất & Nhịp độ",
    "Slow-Mo & Zoom": "Quay chậm & Phóng cận",
    "What it is:": "Nó là gì:",
    "Best for:": "Khi nào nên dùng:",

    # Runtime progress & error translations (Phases 1–8)
    "Planning vertical framing…": "Đang tính toán khung hình dọc…",
    "Preparing vertical crop and checking tracking confidence…": "Đang chuẩn bị khung dọc và kiểm tra độ tin cậy theo dõi…",
    "Rendering H.264 video and AAC audio…": "Đang xuất video H.264 và âm thanh AAC…",
    "Publishing completed MP4 files…": "Đang hoàn tất lưu tệp MP4…",
    "Validating exported MP4 quality…": "Đang kiểm định chất lượng MP4 vừa xuất…",
    "Checking exported MP4 metadata…": "Đang kiểm tra thông số tệp MP4…",
    "Hardware encoder failed; falling back safely to CPU (libx264)…": "Bộ mã hóa GPU gặp lỗi; tự động chuyển an toàn sang CPU (libx264)…",
    "Reading video and audio streams…": "Đang đọc luồng hình ảnh và âm thanh…",
    "Recording a SHA-256 source identity…": "Đang ghi nhận mã định danh SHA-256 cho video gốc…",
    "Source imported.": "Đã nhập video nguồn.",
    "Sampling low-resolution video frames…": "Đang lấy mẫu khung hình độ phân giải thấp…",
    "Measuring audio energy peaks…": "Đang đo đỉnh năng lượng âm thanh…",
    "Combining timestamped signals…": "Đang tổng hợp các tín hiệu theo mốc thời gian…",
    "Ranking and grouping candidate moments…": "Đang xếp hạng và gom nhóm các pha nổi bật…",
    "Saving this analysis run without replacing earlier reviews…": "Đang lưu lượt phân tích (giữ nguyên các pha đã duyệt trước đó)…",
    "Pausing safely…": "Đang tạm dừng an toàn…",
    "Starting render…": "Đang bắt đầu xuất video…",
    "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH, then restart the app.": "Không tìm thấy FFmpeg. Hãy cài FFmpeg, thêm thư mục bin vào PATH rồi khởi động lại ứng dụng.",
    "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH before analyzing highlights.": "Không tìm thấy FFmpeg. Hãy cài FFmpeg và thêm thư mục bin vào PATH trước khi phân tích nổi bật.",
    "ffprobe was not found. Install FFmpeg and add its bin folder to PATH, then restart the app.": "Không tìm thấy ffprobe. Hãy cài FFmpeg, thêm thư mục bin vào PATH rồi khởi động lại ứng dụng.",
    "FFmpeg completed without creating a playable MP4 output.": "FFmpeg kết thúc nhưng không tạo ra tệp MP4 phát được.",
    "FFmpeg could not render the selected moments. Check the input video and H.264 encoder.": "FFmpeg không thể xuất các đoạn đã chọn. Hãy kiểm tra video nguồn và bộ mã hóa H.264.",
    "The source video is missing or is not a local file.": "Video nguồn bị thiếu hoặc không phải tệp cục bộ trên máy.",
    "The selected video file no longer exists or is not a file.": "Tệp video đã chọn không còn tồn tại trên máy.",
    "The selected video file could not be found.": "Không tìm thấy tệp video đã chọn.",
    "This file has no video stream. Choose a supported video file.": "Tệp này không có luồng hình ảnh. Hãy chọn tệp video hợp lệ.",
    "This file does not contain readable video streams.": "Tệp này không chứa luồng video đọc được.",
    "ffprobe returned invalid metadata for this file.": "ffprobe trả về thông số không hợp lệ cho tệp này.",
    "The video duration could not be determined from this file.": "Không xác định được thời lượng của tệp video này.",
    "The output folder does not support safe no-overwrite publishing. Choose a local NTFS folder.": "Thư mục xuất không hỗ trợ ghi an toàn chống ghi đè. Hãy chọn một thư mục trên ổ NTFS cục bộ.",
    "An output path points to the source video. Choose another output folder.": "Đường dẫn xuất trùng với video gốc. Hãy chọn thư mục xuất khác.",
    "No accepted candidates are selected. Accept a highlight in review first.": "Chưa chọn pha nổi bật nào đã duyệt. Hãy tích chọn hoặc bấm Chấp nhận trước.",
    "Only accepted or edited highlights can be rendered.": "Chỉ có thể xuất các pha nổi bật ở trạng thái Đã duyệt hoặc Đã chỉnh sửa.",
    "Accept or edit at least one highlight candidate before opening the timeline.": "Hãy duyệt ít nhất một pha nổi bật trước khi mở Dựng Timeline.",
    "Selected candidate windows overlap. Choose Merge overlaps or Trim overlap, or edit/deselect a candidate.": "Các đoạn nổi bật bạn chọn bị chồng lấn thời gian. Hãy chọn 'Tự gộp đoạn trùng' hoặc 'Cắt phần trùng ở đoạn sau' ở mục Xử lý đoạn trùng nhau.",
    "Merging overlapping moments exceeds the configured maximum segment duration. Raise the maximum or choose Trim overlap.": "Gộp các đoạn trùng vượt quá 'Đoạn tối đa' đang cài. Hãy tăng Đoạn tối đa hoặc chọn Cắt phần trùng.",
    "Trimming the overlap would make a segment shorter than the configured minimum. Raise the minimum or choose Merge overlaps.": "Cắt phần trùng khiến đoạn ngắn hơn mức tối thiểu. Hãy giảm Đoạn tối thiểu hoặc chọn Tự gộp đoạn trùng.",
    "Trimming the overlap would remove an entire selected moment. Choose Merge overlaps or review the boundaries.": "Cắt phần trùng sẽ xóa trọn một đoạn đã chọn. Hãy chọn Tự gộp đoạn trùng hoặc chỉnh lại mốc.",
    "Overlap handling removed every selected segment. Review the candidate boundaries.": "Xử lý trùng lặp đã loại hết các đoạn chọn. Hãy kiểm tra lại mốc thời gian.",
    "The source changed since import or during rendering. Generated outputs were removed.": "Video gốc đã bị thay đổi trong lúc xuất. Các tệp xuất dở dang đã được xóa để đảm bảo an toàn.",
    "Rendering was cancelled. No incomplete MP4 files were published.": "Đã hủy xuất video. Không có tệp MP4 dở dang nào được lưu.",
    "Highlight analysis was cancelled. No results were saved.": "Đã hủy phân tích nổi bật. Không lưu kết quả dở dang.",
    "Video import was cancelled. No project record was saved.": "Đã hủy nhập video. Không lưu bản ghi vào dự án.",
    "Enter a YouTube video URL.": "Vui lòng nhập đường dẫn video YouTube.",
    "Confirm that you own or are authorized to process this video before continuing.": "Vui lòng tích xác nhận bạn sở hữu hoặc được phép xử lý video này trước khi tiếp tục.",
    "Only YouTube watch, Shorts, and youtu.be links can be validated in this version.": "Phiên bản này chỉ hỗ trợ kiểm tra liên kết YouTube watch, Shorts và youtu.be.",
    "The link is valid and authorization was confirmed, but this app has no configured permitted YouTube acquisition provider. Export a local copy you are authorized to process, then use Import Local Video. No network request was made.": "Liên kết hợp lệ và đã xác nhận quyền, nhưng ứng dụng này không tải video trực tiếp từ YouTube. Hãy tải bản sao hợp pháp về máy rồi dùng 'Nhập video từ máy'. Không có kết nối mạng nào được tạo.",
    "Confirm that you hold rights or a license for the selected music/SFX file before rendering.": "Vui lòng tích xác nhận bạn có bản quyền/giấy phép cho tệp nhạc nền đã chọn trước khi xuất.",
    "The selected music/SFX audio asset is missing. Choose an existing local audio file.": "Không tìm thấy tệp nhạc nền đã chọn. Hãy chọn một tệp âm thanh có sẵn trên máy.",
    "Player or team labels require explicit user verification (verified_by_user=True) to prevent fabricated match facts.": "Nhãn tên VĐV/đội tuyển yêu cầu bạn tích xác nhận chính xác để tránh hiển thị sai thông tin trận đấu.",
    "Cannot apply a segment transition to a single-segment Short.": "Không thể áp dụng hiệu ứng chuyển cảnh (Crossfade) khi video chỉ có 1 phân đoạn.",
    "A timeline must keep at least one segment.": "Timeline bắt buộc phải giữ lại ít nhất 1 phân đoạn.",
    "Select two adjacent segments to merge.": "Hãy chọn 2 phân đoạn nằm liền kề nhau để gộp.",
    "Only failed or cancelled jobs can be retried.": "Chỉ có thể thử lại các tác vụ bị lỗi hoặc đã hủy.",
    "Only failed, cancelled, or interrupted jobs can be retried.": "Chỉ có thể thử lại các tác vụ bị lỗi, đã hủy hoặc bị gián đoạn.",
    "interrupted": "bị gián đoạn",
    "Interrupted at shutdown (no mid-render checkpoint); restart from beginning with a new attempt.": "Bị gián đoạn khi tắt ứng dụng (không có điểm lưu giữa chừng); sẽ chạy lại từ đầu với lượt thử mới.",
    "Re-queued for fresh attempt": "Đã xếp hàng cho lượt thử mới",
    "Nothing to undo.": "Không có thao tác nào để hoàn tác.",
    "Nothing to redo.": "Không có thao tác nào để làm lại.",
    "Project name must contain between 1 and 120 characters.": "Tên dự án phải dài từ 1 đến 120 ký tự.",
    "This folder does not contain a valid AI Sports Shorts project.": "Thư mục này không chứa dự án AI Sports Shorts hợp lệ.",
    "Unexpected render failure. Check the video and FFmpeg installation.": "Lỗi xuất video không mong muốn. Hãy kiểm tra tệp nguồn và bản cài đặt FFmpeg.",
    "Move the playhead strictly between this candidate's start and end times.": "Hãy đưa con trỏ phát nằm giữa mốc bắt đầu và kết thúc của đoạn chọn rồi mới tách.",
    "Enter boundaries with 0 ≤ start < end ≤ source duration.": "Nhập mốc thời gian hợp lệ: 0 ≤ Bắt đầu < Kết thúc ≤ Thời lượng video.",
    "Could not create project": "Không thể tạo dự án",
    "Could not open project": "Không thể mở dự án",
    "Could not load sources": "Không thể tải danh sách video nguồn",
    "Could not start analysis": "Không thể bắt đầu phân tích",
    "Could not update candidate": "Không thể cập nhật phân đoạn",
    "Could not save boundaries": "Không thể lưu mốc thời gian",
    "Could not add missed moment": "Không thể thêm khoảnh khắc bị sót",
    "Could not merge candidates": "Không thể gộp các đoạn chọn",
    "Could not split candidate": "Không thể tách đoạn chọn",
    "Could not accept candidates": "Không thể duyệt các đoạn đề xuất",
    "Cannot split candidate": "Không thể tách đoạn",
    "Create or open a project before importing a video.": "Hãy Tạo hoặc Mở một dự án trước khi nhập video.",
    "Fit background": "Kiểu nền phụ",
    "Blurred video": "Video làm mờ",
    "Solid black": "Nền đen trơn",
    "Sport policy": "Chính sách thể thao",
    "Apply sport defaults": "Áp dụng mặc định môn",
    "Fallback behavior": "Khi độ tin cậy thấp",
    "Low-confidence fallback": "Dự phòng độ tin cậy thấp",
    "Safe area inset": "Vùng an toàn chữ",
    "Show safe-area guide": "Hiện khung vùng an toàn",
    "Motion limits": "Giới hạn chuyển động",
    "Look-ahead": "Nhìn trước",
    "Max pan": "Tốc độ lia tối đa",
    "Min conf": "Độ tin cậy tối thiểu",
    "Manual focus & keyframes": "Tâm lấy nét & Keyframe thủ công",
    "Focus X": "Tâm X",
    "Set keyframe": "Đặt keyframe",
    "Delete": "Xóa",
    "Clear": "Xóa hết",
    "Track → Manual": "Theo dõi → Thủ công",
    "Broadcast / scoreboard region protection": "Bảo vệ vùng bảng điểm / đồ họa phát sóng",
    "Auto-detect static scoreboard": "Tự phát hiện bảng điểm tĩnh",
    "Manual protected region": "Vùng bảo vệ thủ công",
    "Analyze tracking & scoreboard": "Phân tích theo dõi & bảng điểm",
    "Play source": "Phát nguồn",
    "Apply composition": "Áp dụng khung hình",
    "Smart tracking uses local motion clustering; low confidence applies your fallback policy.": "Theo dõi thông minh dùng phân cụm chuyển động cục bộ; khi độ tin cậy thấp sẽ dùng chế độ dự phòng.",
    "Sampling motion clusters and checking for static scoreboards…": "Đang lấy mẫu cụm chuyển động và kiểm tra bảng điểm tĩnh…",
    "Yellow: crop boundary · cyan dashed: title/caption safe area · green dotted: protected scoreboard region (click/drag canvas in Manual mode)": "Vàng: khung cắt · xanh nét đứt: vùng an toàn chữ · xanh lá chấm: vùng bảo vệ bảng điểm (nhấp/kéo khi ở chế độ Thủ công)",
    "Check composition settings": "Kiểm tra cài đặt khung hình",
    "Check protected region": "Kiểm tra vùng bảo vệ",
    "Tracking is finishing": "Đang hoàn tất dừng theo dõi",
    "Wait for the tracking preview to stop, then close this panel.": "Vui lòng đợi phân tích theo dõi dừng hẳn rồi đóng bảng này.",

    # Effects Dialog (Phase 5)
    "Effects, Titles, Captions & Audio": "Hiệu ứng, Tiêu đề, Phụ đề & Âm thanh",
    "Configure selective editing operations. Original source video is never modified; all operations share exact parameters between preview and FFmpeg rendering.": "Tùy chỉnh các hiệu ứng chọn lọc. Video gốc không bao giờ bị sửa; thông số xem trước đồng bộ chính xác với FFmpeg.",
    "Timing & Motion": "Nhịp độ & Chuyển động",
    "Titles & Overlays": "Tiêu đề & Lớp phủ",
    "Captions": "Phụ đề",
    "Audio & Color": "Âm thanh & Màu sắc",
    "Selective Restraint Presets (never applied to every clip)": "Mức hiệu ứng tiết chế (chỉ áp dụng ở khoảnh khắc đỉnh)",
    "Zoom intensity preset": "Mức phóng cận (Zoom)",
    "Slow-motion frequency": "Tần suất quay chậm",
    "Cuts & Transitions": "Cắt nối & Chuyển cảnh",
    "Cut trim": "Cắt tinh chỉnh",
    "Trim first segment": "Cắt đầu đoạn đầu tiên",
    "Segment transition": "Chuyển giữa các đoạn",
    "Enable crossfade": "Bật chuyển mờ (Crossfade)",
    "Punch-in / Punch-out Zoom": "Phóng cận / Thu ra (Zoom)",
    "Enable explicit zoom": "Bật Zoom thủ công",
    "Direction & scale": "Hướng & Tỷ lệ phóng",
    "Window": "Khoảng thời gian",
    "Speed Ramping, Slow Motion & Freeze Hold": "Tốc độ, Quay chậm & Đóng băng khung hình",
    "Enable speed change": "Bật thay đổi tốc độ",
    "Start / End / Factor": "Bắt đầu / Kết thúc / Hệ số",
    "Curve & low-FPS rule": "Đường cong & Quy tắc FPS thấp",
    "Freeze emphasis": "Đóng băng nhấn mạnh",
    "Freeze frame at": "Đóng băng khung hình tại",
    "Enable headline / graphic overlay": "Bật tiêu đề / đồ họa chữ",
    "Overlay text": "Nội dung chữ",
    "Template": "Mẫu bố cục",
    "Animation": "Hiệu ứng chữ",
    "Typography & position": "Phông chữ & Vị trí",
    "Identity check": "Xác nhận danh tính",
    "I verified this player/team name is accurate for this footage (no fabricated identities)": "Tôi đã xác nhận tên VĐV/đội tuyển đúng với video này (không tự bịa danh tính)",
    "Enable animated captions": "Bật phụ đề động",
    "Import .SRT / .VTT…": "Nhập tệp .SRT / .VTT…",
    "Reset Captions": "Đặt lại phụ đề",
    "Reset Title": "Đặt lại tiêu đề",
    "Reset": "Đặt lại",
    "Reset All Effects": "Đặt lại toàn bộ hiệu ứng",
    "Caption line text…": "Nhập dòng phụ đề…",
    "Add / Update Cue": "Thêm / Cập nhật dòng",
    "Remove Cue": "Xóa dòng",
    "Size": "Cỡ chữ",
    "Audio Processing & Licensed Music": "Xử lý âm thanh & Nhạc nền có bản quyền",
    "Commentary": "Bình luận gốc",
    "Keep original commentary": "Giữ âm thanh bình luận gốc",
    "Gain & loudness": "Âm lượng & Chuẩn hóa",
    "Enable gain / loudness": "Bật tăng âm / chuẩn hóa",
    "Normalize (-16 LUFS)": "Chuẩn hóa âm lượng (-16 LUFS)",
    "Audio fade": "Mờ âm đầu/cuối",
    "Enable fades": "Bật mờ âm thanh",
    "Music track": "Nhạc nền / SFX",
    "Enable music / SFX bed": "Bật lớp nhạc nền / SFX",
    "Asset file": "Tệp âm thanh",
    "Local licensed audio file (.mp3, .wav, .m4a)…": "Tệp nhạc hợp lệ trên máy (.mp3, .wav, .m4a)…",
    "Choose audio…": "Chọn nhạc…",
    "Rights check": "Xác nhận bản quyền",
    "I own or hold a valid license for this audio asset": "Tôi sở hữu hoặc có giấy phép hợp lệ cho tệp âm thanh này",
    "Music mix": "Trộn nhạc nền",
    "Duck under commentary": "Tự giảm nhạc khi có bình luận",
    "Reversible Color Polish": "Chỉnh màu có thể hoàn tác",
    "Enable color adjustment": "Bật chỉnh màu",
    "Preset": "Mẫu màu",
    "Contrast": "Tương phản",
    "Brightness": "Độ sáng",
    "Saturation": "Độ bão hòa",
    "Short timeline preview": "Xem trước tiến trình Video Ngắn",
    "Apply Effects": "Áp dụng hiệu ứng",
    "Effects restrained by default. Enable only what adds clarity.": "Mặc định hạn chế hiệu ứng rườm rà. Chỉ bật những gì giúp video rõ nét hơn.",
    "Check editing settings": "Kiểm tra cài đặt hiệu ứng",
    "Invalid caption cue": "Dòng phụ đề không hợp lệ",
    "Could not import subtitles": "Không thể nhập phụ đề",

    # Style Gallery Dialog (Phase 6)
    "Style Gallery, Editor & Reference Analysis": "Thư viện Phong cách, Trình chỉnh sửa & Phân tích Mẫu",
    "All sports": "Tất cả bộ môn",
    "All categories": "Tất cả thể loại",
    "Sport": "Bộ môn",
    "Category": "Thể loại",
    "Style intensity": "Cường độ phong cách",
    "Auto Style Recommendation (local & overridable)": "Gợi ý Phong cách Tự động (cục bộ & có thể đổi)",
    "Auto Recommend Style": "Gợi ý phong cách tự động",
    "Click Auto Recommend to score available styles for this sport, pacing, and platform.": "Nhấn Gợi ý tự động để chấm điểm phong cách phù hợp nhất theo bộ môn, nhịp độ và nền tảng.",
    "Target": "Nền tảng đích",
    "Broadcast scoreboard present": "Video có bảng điểm phát sóng",
    "Style Editor": "Chỉnh sửa phong cách",
    "Reference Video Analysis": "Phân tích Video Mẫu",
    "Style name": "Tên phong cách",
    "Style name:": "Tên phong cách:",
    "New style name:": "Tên phong cách mới:",
    "Description": "Mô tả",
    "Sport tag": "Thẻ môn thể thao",
    "Version & source": "Phiên bản & Nguồn",
    "Pacing": "Nhịp độ",
    "Motion & cuts": "Chuyển động & Cắt cảnh",
    "Timing & motion": "Nhịp độ & Chuyển động",
    "Hard cuts": "Cắt dứt khoát",
    "Crossfade": "Chuyển mờ",
    "Typography": "Kiểu chữ",
    "Auto headline": "Tự bật tiêu đề",
    "Color": "Màu sắc",
    "Color grade": "Tông màu",
    "Color tokens": "Bảng màu chữ",
    "Audio balance": "Cân bằng âm thanh",
    "Loudness normalize": "Chuẩn hóa âm lượng",
    "Auto scoreboard": "Tự bảo vệ bảng điểm",
    "Composition": "Khung hình",
    "Overlay": "Lớp phủ",
    "Save Style Profile": "Lưu phong cách",
    "Duplicate": "Nhân bản",
    "Duplicate Style": "Nhân bản phong cách",
    "Rename": "Đổi tên",
    "Rename Custom Style": "Đổi tên phong cách tùy chỉnh",
    "Delete Custom": "Xóa bản tùy chỉnh",
    "Import JSON…": "Nhập JSON…",
    "Export JSON…": "Xuất JSON…",
    "Reset Default": "Khôi phục mặc định",
    "Apply Style to Export": "Áp dụng phong cách",
    "Analyze an authorized local reference video to extract descriptive editing parameters (pacing, transitions, color balance, overlay bands, loudness). No footage, logos, or audio assets are copied; review and edit the proposed style before saving.": "Phân tích một video mẫu hợp lệ trên máy để trích xuất thông số dựng mô tả (nhịp độ, chuyển cảnh, màu sắc, vùng chữ, âm lượng). Không sao chép hình ảnh, logo hay âm thanh; bạn xem lại và chỉnh trước khi lưu.",
    "Select an authorized local reference video (.mp4, .mov, .mkv)…": "Chọn video mẫu hợp lệ trên máy (.mp4, .mov, .mkv)…",
    "I own or am authorized to analyze this reference video for descriptive style parameters": "Tôi sở hữu hoặc được phép phân tích video mẫu này để lấy thông số phong cách",
    "Analyze Reference Video": "Phân tích Video Mẫu",
    "Review Proposal in Editor": "Xem đề xuất trong Trình chỉnh sửa",
    "Ready to analyze a bounded sample (<=60s) of an authorized local reference clip.": "Sẵn sàng phân tích mẫu giới hạn (<=60 giây) từ video tham chiếu cục bộ.",
    "Analyzing bounded reference clip sample locally…": "Đang phân tích cục bộ mẫu video tham chiếu…",
    "Select reference video": "Chọn video mẫu",
    "Choose a local authorized reference video first.": "Hãy chọn một video mẫu hợp lệ trên máy trước.",
    "Authorization required": "Yêu cầu xác nhận quyền",
    "Confirm that you own or are authorized to analyze this reference video.": "Vui lòng xác nhận bạn sở hữu hoặc được phép phân tích video mẫu này.",
    "Could not save style": "Không thể lưu phong cách",
    "Invalid style settings": "Thông số phong cách không hợp lệ",
    "Duplicate failed": "Nhân bản thất bại",
    "Rename failed": "Đổi tên thất bại",
    "Delete failed": "Xóa thất bại",
    "Reset failed": "Khôi phục thất bại",
    "Import failed": "Nhập thất bại",
    "Export failed": "Xuất thất bại",

    # Production Studio Dialog (Phase 7)
    "Timeline Editor, Preview & Batch Production Studio": "Studio Dựng Timeline, Xem trước & Xuất Hàng loạt",
    "Undo": "Hoàn tác",
    "Redo": "Làm lại",
    "Save Revision": "Lưu phiên bản",
    "Load Revision": "Mở phiên bản",
    "Change Style…": "Đổi phong cách…",
    "Play Preview": "Phát xem trước",
    "Pause Preview": "Tạm dừng xem trước",
    "Safe area": "Vùng an toàn",
    "Multi-Segment Timeline": "Timeline nhiều phân đoạn",
    "Effects": "Hiệu ứng",
    "Candidate / Note": "Đoạn nguồn / Ghi chú",
    "Trim start": "Cắt đầu",
    "end": "cuối",
    "Apply Trim": "Áp dụng cắt",
    "Split": "Tách",
    "Merge Next": "Gộp đoạn sau",
    "Replace…": "Thay thế…",
    "Remove": "Xóa",
    "Regenerate": "Tạo lại",
    "Export Naming & Queue Settings": "Đặt tên tệp xuất & Hàng đợi",
    "Composition title": "Tiêu đề video",
    "Filename template": "Mẫu tên tệp",
    "Next output path": "Đường dẫn tệp tiếp theo",
    "Resource limit": "Giới hạn tài nguyên",
    "Max concurrent · FPS": "Luồng song song · FPS",
    "Add Current Timeline to Batch Queue": "Thêm Timeline hiện tại vào Hàng đợi",
    "Batch Production Queue (persisted across restarts)": "Hàng đợi Xuất Hàng loạt (lưu bền vững khi khởi động lại)",
    "Queue state persists atomically in batch_queue.json.": "Trạng thái hàng đợi được lưu an toàn trong batch_queue.json.",
    "Job": "Tác vụ",
    "Style": "Phong cách",
    "Output file": "Tệp xuất",
    "Progress": "Tiến độ",
    "Details": "Chi tiết",
    "Start Queue": "Chạy hàng đợi",
    "Resume": "Tiếp tục",
    "Retry": "Thử lại",
    "Edit segments, preview audio/captions, switch styles, and queue batch renders.": "Chỉnh phân đoạn, xem trước âm thanh/phụ đề, đổi phong cách và xếp hàng xuất nhiều video.",
    "Save Timeline Revision": "Lưu phiên bản Timeline",
    "Revision note:": "Ghi chú phiên bản:",
    "Save revision failed": "Lưu phiên bản thất bại",
    "Load revision failed": "Mở phiên bản thất bại",
    "Trim failed": "Cắt đoạn thất bại",
    "Split failed": "Tách đoạn thất bại",
    "Merge failed": "Gộp đoạn thất bại",
    "Replace Segment": "Thay thế phân đoạn",
    "Choose accepted highlight:": "Chọn pha nổi bật đã duyệt:",
    "Replace failed": "Thay thế thất bại",
    "Cannot remove segment": "Không thể xóa phân đoạn",
    "Regenerate failed": "Tạo lại thất bại",
    "Could not add batch job": "Không thể thêm vào hàng đợi",
    "Retry unavailable": "Không thể thử lại",
    "Cannot remove job": "Không thể xóa tác vụ",

    # Settings & Diagnostics Dialog (Phase 8)
    "Performance & Encoders": "Hiệu năng & Bộ mã hóa",
    "Privacy & Secrets": "Bảo mật & Khóa API",
    "Diagnostics & Recovery": "Chẩn đoán & Khôi phục",
    "Resource Limits & Proxy Preview": "Giới hạn tài nguyên & Xem trước Proxy",
    "Interface language": "Ngôn ngữ giao diện",
    "Preview proxy resolution": "Độ phân giải xem trước (Proxy)",
    "Max 360p preview proxy": "Xem trước tối đa 360p",
    "Max 480p preview proxy": "Xem trước tối đa 480p",
    "Max 720p preview proxy": "Xem trước tối đa 720p",
    "Max 1080p preview proxy": "Xem trước tối đa 1080p",
    "Memory budget limit": "Giới hạn bộ nhớ (RAM)",
    "Video encoder": "Bộ mã hóa video",
    "Auto (use verified GPU encoder, fall back to CPU libx264)": "Tự động (dùng GPU đã kiểm chứng, dự phòng CPU libx264)",
    "CPU only (libx264 software encoder — most predictable)": "Chỉ dùng CPU (libx264 — ổn định nhất)",
    "NVIDIA NVENC (h264_nvenc, CPU fallback on error)": "NVIDIA NVENC (h264_nvenc, tự chuyển CPU nếu lỗi)",
    "Intel Quick Sync (h264_qsv, CPU fallback on error)": "Intel Quick Sync (h264_qsv, tự chuyển CPU nếu lỗi)",
    "AMD AMF (h264_amf, CPU fallback on error)": "AMD AMF (h264_amf, tự chuyển CPU nếu lỗi)",
    "Detected Video Encoders": "Các bộ mã hóa phát hiện được",
    "External AI Processing & Privacy": "Xử lý AI bên ngoài & Quyền riêng tư",
    "Enable optional external AI services (OFF by default — source videos, transcripts, and frames stay local)": "Cho phép dịch vụ AI bên ngoài tùy chọn (Mặc định TẮT — video gốc, phụ đề và khung hình luôn ở trên máy)",
    "All Phases 1–8 highlight analysis, framing, effects, styles, quality validation, and rendering run 100% locally. No source video, extracted frame, or transcript is uploaded to any external service without explicit opt-in.\n\nCompliance reminder: Process only videos and audio you own or are authorized to use. This application does not bypass DRM, access controls, or platform protections, and does not claim copyright clearance, platform-policy compliance, or monetization eligibility.": "Toàn bộ phân tích pha nổi bật, căn khung, hiệu ứng, phong cách, kiểm định chất lượng và xuất video đều chạy 100% trên máy tính của bạn. Không có video gốc, khung hình hay phụ đề nào được tải lên dịch vụ bên ngoài nếu bạn không tự bật.\n\nLưu ý bản quyền: Chỉ xử lý video và âm thanh bạn sở hữu hoặc có quyền sử dụng hợp lệ. Ứng dụng không vượt qua DRM, kiểm soát truy cập hay cơ chế bảo vệ nền tảng, và không cam kết miễn trừ bản quyền hay điều kiện bật kiếm tiền.",
    "OS-Protected API Key Store (Windows DPAPI)": "Kho khóa API bảo vệ bởi hệ điều hành (Windows DPAPI)",
    "Key name": "Tên khóa",
    "Secret value": "Giá trị bí mật",
    "Enter secret to encrypt with Windows DPAPI (never stored in project files)": "Nhập khóa để mã hóa bằng Windows DPAPI (không bao giờ lưu trong thư mục dự án)",
    "Encrypt & Save Key": "Mã hóa & Lưu khóa",
    "Delete Key": "Xóa khóa",
    "Stored keys": "Các khóa đã lưu",
    "No external API keys stored.": "Chưa lưu khóa API bên ngoài nào.",
    "Local Toolchain & Project Database Health": "Công cụ cục bộ & Tình trạng CSDL Dự án",
    "Missing or Moved Source Files": "Video nguồn bị thiếu hoặc đã di chuyển",
    "Relink Selected Missing Source…": "Liên kết lại video nguồn đã chọn…",
    "Recent Anonymized Performance Metrics (no paths or video content)": "Chỉ số hiệu năng ẩn danh gần đây (không lưu đường dẫn hay nội dung video)",
    "No local render performance metrics recorded yet.": "Chưa có chỉ số hiệu năng xuất video nào.",
    "Local-first mode active. Settings save atomically outside project folders.": "Chế độ xử lý cục bộ đang bật. Cài đặt được lưu an toàn ngoài thư mục dự án.",
    "Save Settings": "Lưu cài đặt",
    "Could not save settings": "Không thể lưu cài đặt",
    "Secret storage failed": "Lưu khóa thất bại",
    "Relink failed": "Liên kết lại thất bại",
    "Relinked moved source video cleanly.": "Đã liên kết lại video nguồn bị di chuyển.",
    "Relinked missing source files cleanly.": "Đã liên kết lại các tệp nguồn bị thiếu.",
    "No project is currently open.": "Hiện chưa mở dự án nào.",
    "Preview quality · waiting for video frame…": "Chất lượng xem trước · đang chờ khung hình…",
    "60 fps (Fast)": "60 khung/giây (Nhanh)",
    "60 fps · Ultra Smooth (Optical Flow)": "60 khung/giây · Siêu mượt (Optical Flow)",
    "120 fps · Ultra Smooth (Optical Flow)": "120 khung/giây · Siêu mượt (Optical Flow)",
    "Preparing Optical Flow base clip…": "Đang chuẩn bị video gốc cho nội suy Optical Flow…",
}

_DYNAMIC_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (
        re.compile(r"^Settings, Privacy & Diagnostics · v(.+)$"),
        lambda m: f"Cài đặt, Bảo mật & Chẩn đoán · v{m.group(1)}",
    ),
    (
        re.compile(r"^Max concurrent renders \(host cap: (\d+)\)$"),
        lambda m: f"Số luồng xuất song song tối đa (giới hạn máy: {m.group(1)})",
    ),
    (
        re.compile(r"^Source: (.+)$"),
        lambda m: f"Video nguồn: {m.group(1)}",
    ),
    (
        re.compile(r"^Project ready · (.+)$"),
        lambda m: f"Dự án sẵn sàng · {m.group(1)}",
    ),
    (
        re.compile(r"^Undo \((.+)\)$"),
        lambda m: f"Hoàn tác ({tr(m.group(1))})",
    ),
    (
        re.compile(r"^Redo \((.+)\)$"),
        lambda m: f"Làm lại ({tr(m.group(1))})",
    ),
    (
        re.compile(r"^Style: (.+)$"),
        lambda m: f"Phong cách: {m.group(1)}",
    ),
    (
        re.compile(r"^Composition: (.+)$"),
        lambda m: f"Khung hình: {m.group(1)}",
    ),
    (
        re.compile(r"^Effects & captions: Default \(clean\)…$"),
        lambda _m: "Hiệu ứng · phụ đề: Mặc định (sạch)…",
    ),
    (
        re.compile(r"^Effects & captions: (\d+) active…$"),
        lambda m: f"Hiệu ứng · phụ đề: đang bật {m.group(1)} mục…",
    ),
    (
        re.compile(r"^Preparing vertical crop \(segment (\d+)/(\d+)\)…$"),
        lambda m: f"Đang phân tích khung dọc (phân đoạn {m.group(1)}/{m.group(2)})…",
    ),
    (
        re.compile(r"^Analysis complete\. (\d+) candidate\(s\) found\.$"),
        lambda m: f"Phân tích hoàn tất. Tìm thấy {m.group(1)} pha nổi bật.",
    ),
    (
        re.compile(r"^Highlight analysis failed: (.+)$"),
        lambda m: f"Phân tích nổi bật thất bại: {tr(m.group(1))}",
    ),
    (
        re.compile(r"^The video could not be imported: (.+)$"),
        lambda m: f"Không thể nhập video: {tr(m.group(1))}",
    ),
    (
        re.compile(r"^Applied (.+) · (.+)$"),
        lambda m: f"Đã áp dụng {m.group(1)} · {m.group(2)}",
    ),
    (
        re.compile(r"^Preview quality \(proxy <=([^)]+)\) · (.+)$"),
        lambda m: f"Chất lượng xem trước (proxy <={m.group(1)}) · {m.group(2)}",
    ),
    (
        re.compile(r"^Available heuristics: (.+)\. Not implemented: (.+)\.$"),
        lambda m: f"Tín hiệu khả dụng: {m.group(1)}. Chưa hỗ trợ: {m.group(2)}.",
    ),
    (
        re.compile(r"^(\d+) fps$"),
        lambda m: f"{m.group(1)} khung/giây",
    ),
    (
        re.compile(r"^Optical Flow smoothing (\d+) fps \((\d+)/(\d+) chunks\)…$"),
        lambda m: f"Đang nội suy siêu mượt {m.group(1)} khung/giây ({m.group(2)}/{m.group(3)} phần)…",
    ),
    (
        re.compile(r"^Encrypted in Windows DPAPI: (.+)$"),
        lambda m: f"Đã mã hóa bằng Windows DPAPI: {m.group(1)}",
    ),
    (
        re.compile(r"^Project opened · (\d+) moved/missing source file\(s\)\. Open Settings & Diagnostics to relink\.$"),
        lambda m: f"Đã mở dự án · có {m.group(1)} tệp nguồn bị di chuyển/thiếu. Mở Cài đặt & Chẩn đoán để liên kết lại.",
    ),
    (
        re.compile(r"^FFmpeg could not start: (.+)$"),
        lambda m: f"Không thể khởi chạy FFmpeg: {m.group(1)}",
    ),
    (
        re.compile(r"^FFmpeg could not render the selected moments\. Check the input video and H\.264 encoder\. ?(.*)$"),
        lambda m: f"FFmpeg không thể xuất các đoạn đã chọn. Kiểm tra video gốc và bộ mã hóa H.264."
        + (f" Chi tiết: {m.group(1)}" if m.group(1) else ""),
    ),
    (
        re.compile(r"^These output files already exist and were left unchanged: (.+)$"),
        lambda m: f"Các tệp xuất sau đã tồn tại nên không bị ghi đè: {m.group(1)}. Hãy chọn thư mục xuất khác.",
    ),
    (
        re.compile(r"^Preview could not play this file: (.+)$"),
        lambda m: f"Trình xem trước không thể phát tệp này: {m.group(1)}",
    ),
    (
        re.compile(r"^Invalid template: (.+)$"),
        lambda m: f"Mẫu tên tệp không hợp lệ: {tr(m.group(1))}",
    ),
    (
        re.compile(r"^Export complete · (\d+) MP4 file\(s\) saved(?: · QA (\d+)/(\d+) passed)?\.(.*)$"),
        lambda m: (
            f"Xuất video hoàn tất · đã lưu {m.group(1)} tệp MP4"
            + (f" · Kiểm định chất lượng đạt {m.group(2)}/{m.group(3)}" if m.group(2) else "")
            + "."
            + (f" {tr(m.group(4).strip())}" if m.group(4).strip() else "")
        ),
    ),
    (
        re.compile(r"^Exported (\d+) (?:playable|validated) MP4 file\(s\)\.$"),
        lambda m: f"Đã xuất và kiểm định xong {m.group(1)} tệp MP4.",
    ),
    (
        re.compile(r"^Analysis complete · (\d+) candidate\(s\)\. Review the evidence and timestamps\.$"),
        lambda m: f"Phân tích hoàn tất · tìm thấy {m.group(1)} pha đề xuất. Hãy xem lại mốc thời gian hoặc bấm Chấp nhận tất cả.",
    ),
    (
        re.compile(r"^Queued batch render -> (.+)$"),
        lambda m: f"Đã thêm vào hàng đợi xuất -> {m.group(1)}",
    ),
    (
        re.compile(r"^Applied style (.+) without rerunning highlight analysis\.(.*)$"),
        lambda m: f"Đã áp dụng phong cách {m.group(1)} mà không cần phân tích lại.{m.group(2)}",
    ),
    (
        re.compile(r"^Applied style (.+) \(v([^)]+)\)\. Accepted highlights unchanged\.$"),
        lambda m: f"Đã áp dụng phong cách {m.group(1)} (v{m.group(2)}). Các đoạn nổi bật đã duyệt giữ nguyên.",
    ),
    (
        re.compile(r"^ffprobe could not read this video\. Check that it is a valid, supported video file\. ?(.*)$"),
        lambda m: f"ffprobe không đọc được video này. Hãy kiểm tra định dạng tệp hợp lệ."
        + (f" ({m.group(1)})" if m.group(1) else ""),
    ),
    (
        re.compile(r"^No (.+) file was found in this folder\.$"),
        lambda m: f"Không tìm thấy tệp dự án {m.group(1)} trong thư mục này.",
    ),
    (
        re.compile(r"^Output file already exists and was not overwritten: (.+)$"),
        lambda m: f"Tệp xuất đã tồn tại và không bị ghi đè: {m.group(1)}",
    ),
    (
        re.compile(r"^Clip generation failed: (.+)$"),
        lambda m: f"Tạo Video Ngắn thất bại: {tr(m.group(1))}",
    ),
    (
        re.compile(r"^Render error: (.+)$"),
        lambda m: f"Lỗi kết xuất video: {tr(m.group(1))}",
    ),
    (
        re.compile(r"^FFmpeg exceeded the (.+)-second render time limit\.$"),
        lambda m: f"FFmpeg vượt quá thời gian giới hạn {m.group(1)} giây.",
    ),
    (
        re.compile(r"^The completed export could not be saved to project history: (.+)$"),
        lambda m: f"Không thể lưu lịch sử xuất vào dự án: {m.group(1)}",
    ),
    (
        re.compile(r"^Delete '(.+)' from the exports folder and history\? Your original source video will never be modified\.$"),
        lambda m: f"Xóa '{m.group(1)}' khỏi thư mục xuất và lịch sử? Video gốc của bạn hoàn toàn không bị ảnh hưởng.",
    ),
    (
        re.compile(r"^Deleted '(.+)'\. You can re-export right into the same exports folder\.$"),
        lambda m: f"Đã xóa '{m.group(1)}'. Bạn có thể xuất lại ngay vào cùng thư mục exports.",
    ),
    (
        re.compile(r"^Could not delete exported file '(.+)'\. Close any player using it and try again\.$"),
        lambda m: f"Không thể xóa tệp '{m.group(1)}'. Hãy đóng trình phát đang mở tệp này rồi thử lại.",
    ),
    (
        re.compile(r"^Could not remove exported clip from project history: (.+)$"),
        lambda m: f"Không thể xóa video khỏi lịch sử dự án: {m.group(1)}",
    ),
    (
        re.compile(r"^The project folder '(.+)' was moved or deleted\. Remove it from Recent Projects\?$"),
        lambda m: f"Thư mục dự án '{m.group(1)}' đã bị di chuyển hoặc xóa. Gỡ khỏi danh sách Dự án gần đây?",
    ),
    (
        re.compile(
            r"^This plan needs (\d+) Shorts, above the maximum of (\d+)\. "
            r"Increase the output limit, raise the target duration, or select fewer highlights\.$"
        ),
        lambda m: (
            f"Kế hoạch này sẽ tạo {m.group(1)} Video Ngắn, vượt mức 'Số Video Ngắn tối đa' đang đặt là {m.group(2)}. "
            "Hãy tăng 'Số Video Ngắn tối đa', tăng thời lượng mục tiêu, hoặc chọn ít pha hơn."
        ),
    ),
    (
        re.compile(r"^Scanning court camera & movement \((\d+)/(\d+) frames\)…$"),
        lambda m: f"Đang quét góc máy sân cầu & chuyển động ({m.group(1)}/{m.group(2)} khung hình)…",
    ),
    (
        re.compile(r"^Ranking (\d+) detected badminton rallies…$"),
        lambda m: f"Đang xếp hạng {m.group(1)} pha cầu lông vừa phát hiện…",
    ),
    (
        re.compile(r"^Detected (\d+) badminton rallies \((\d+) replay\(s\) excluded\)\.$"),
        lambda m: f"Đã phát hiện {m.group(1)} pha cầu lông (loại bỏ {m.group(2)} pha quay lại trùng lặp).",
    ),
    (
        re.compile(r"^Text overlays: (\d+) layer\(s\)…$"),
        lambda m: f"Chữ lớp phủ: đang bật {m.group(1)} lớp…",
    ),
    (
        re.compile(r"^Applied '(.+)' layout preset\. Every text layer stays editable\.$"),
        lambda m: f"Đã áp dụng mẫu '{m.group(1)}'. Mọi lớp chữ vẫn chỉnh sửa độc lập được.",
    ),
    (
        re.compile(r"^Copied (\d+) text layer\(s\) from previous clip\.$"),
        lambda m: f"Đã sao chép {m.group(1)} lớp chữ từ clip trước.",
    ),
    (
        re.compile(r"^Applied text style to (\d+) clip\(s\)\.(.*)$"),
        lambda m: (
            f"Đã áp dụng style chữ cho {m.group(1)} clip."
            + (
                " (Một số clip trống chưa có chữ — hãy chọn 'Chép cả Style + Nội dung chữ mẫu' nếu muốn nhân bản luôn chữ.)"
                if m.group(2).strip()
                else ""
            )
        ),
    ),
    (
        re.compile(r"^Copied (\d+) text layer\(s\) & style to (\d+) clip\(s\)\.$"),
        lambda m: f"Đã nhân bản {m.group(1)} lớp chữ và cấu hình sang {m.group(2)} clip.",
    ),
    (
        re.compile(r"^Copied style & text template to (\d+) clip\(s\)\.$"),
        lambda m: f"Đã sao chép style và bộ chữ mẫu sang {m.group(1)} clip.",
    ),
    (
        re.compile(r"^Export complete: (.+) \((.+)\)$"),
        lambda m: f"Xuất video hoàn tất: {m.group(1)} ({m.group(2)})",
    ),
    (
        re.compile(r"^([A-Za-z]+) operation '([^']+)' \((\d+)–(\d+) ms\) exceeds the Short timeline \(0–(\d+) ms\)\.$"),
        lambda m: (
            f"Hiệu ứng {m.group(1)} '{m.group(2)}' ({int(m.group(3))/1000:.1f}–{int(m.group(4))/1000:.1f}s) "
            f"vượt quá thời lượng Video Ngắn này (0–{int(m.group(5))/1000:.1f}s)."
        ),
    ),
)


def tr(text: str) -> str:
    """Translate an English UI string into the active language (no-op when language is 'en')."""
    if _CURRENT_LANGUAGE != "vi" or not text:
        return text
    direct = VI_TRANSLATIONS.get(text)
    if direct is not None:
        return direct
    for pattern, repl in _DYNAMIC_PATTERNS:
        match = pattern.match(text)
        if match is not None:
            return repl(match)
    return text


def translate_widget_tree(root: Any) -> None:
    """Recursively translate a Qt widget tree in-place and preserve original English strings for live switching."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QGroupBox,
        QLabel,
        QLineEdit,
        QMenu,
        QMenuBar,
        QTableWidget,
        QTabWidget,
        QWidget,
    )

    def _apply_one(obj: Any) -> None:
        if obj.property("_i18n_skip"):
            return

        if isinstance(obj, QWidget):
            orig_title = obj.property("_i18n_en_window_title")
            if orig_title is None:
                cur_title = obj.windowTitle()
                if cur_title:
                    obj.setProperty("_i18n_en_window_title", cur_title)
                    orig_title = cur_title
            if orig_title:
                obj.setWindowTitle(tr(str(orig_title)))

            orig_tip = obj.property("_i18n_en_tooltip")
            if orig_tip is None:
                cur_tip = obj.toolTip()
                if cur_tip:
                    obj.setProperty("_i18n_en_tooltip", cur_tip)
                    orig_tip = cur_tip
            if orig_tip:
                obj.setToolTip(tr(str(orig_tip)))

        if isinstance(obj, (QLabel, QAbstractButton)):
            cur = obj.text()
            last = obj.property("_i18n_last_text")
            orig = obj.property("_i18n_en_text")
            if orig is None or (last is not None and cur != last):
                orig = cur
                obj.setProperty("_i18n_en_text", orig)
            if orig:
                new_val = tr(str(orig))
                obj.setText(new_val)
                obj.setProperty("_i18n_last_text", new_val)
        elif isinstance(obj, QGroupBox):
            cur = obj.title()
            last = obj.property("_i18n_last_group_title")
            orig = obj.property("_i18n_en_group_title")
            if orig is None or (last is not None and cur != last):
                orig = cur
                obj.setProperty("_i18n_en_group_title", orig)
            if orig:
                new_val = tr(str(orig))
                obj.setTitle(new_val)
                obj.setProperty("_i18n_last_group_title", new_val)
        elif isinstance(obj, QLineEdit):
            orig_ph = obj.property("_i18n_en_placeholder")
            if orig_ph is None:
                orig_ph = obj.placeholderText()
                obj.setProperty("_i18n_en_placeholder", orig_ph)
            if orig_ph:
                obj.setPlaceholderText(tr(str(orig_ph)))
        elif isinstance(obj, QComboBox):
            orig_items = obj.property("_i18n_en_items")
            if orig_items is None or len(orig_items) != obj.count():
                orig_items = [obj.itemText(i) for i in range(obj.count())]
                obj.setProperty("_i18n_en_items", orig_items)
            for idx, txt in enumerate(orig_items):
                if idx < obj.count():
                    obj.setItemText(idx, tr(str(txt)))
        elif isinstance(obj, QTabWidget):
            orig_tabs = obj.property("_i18n_en_tabs")
            if orig_tabs is None or len(orig_tabs) != obj.count():
                orig_tabs = [obj.tabText(i) for i in range(obj.count())]
                obj.setProperty("_i18n_en_tabs", orig_tabs)
            for idx, txt in enumerate(orig_tabs):
                if idx < obj.count():
                    obj.setTabText(idx, tr(str(txt)))
        elif isinstance(obj, QTableWidget):
            cols = obj.columnCount()
            orig_headers = obj.property("_i18n_en_headers")
            if orig_headers is None or len(orig_headers) != cols:
                orig_headers = [
                    obj.horizontalHeaderItem(c).text() if obj.horizontalHeaderItem(c) else ""
                    for c in range(cols)
                ]
                obj.setProperty("_i18n_en_headers", orig_headers)
            obj.setHorizontalHeaderLabels([tr(str(h)) for h in orig_headers])
        elif isinstance(obj, QMenu):
            orig_menu = obj.property("_i18n_en_menu_title")
            if orig_menu is None:
                orig_menu = obj.title()
                obj.setProperty("_i18n_en_menu_title", orig_menu)
            if orig_menu:
                obj.setTitle(tr(str(orig_menu)))
        elif isinstance(obj, QAction):
            orig_act = obj.property("_i18n_en_action_text")
            if orig_act is None:
                orig_act = obj.text()
                obj.setProperty("_i18n_en_action_text", orig_act)
            if orig_act:
                obj.setText(tr(str(orig_act)))

        if isinstance(obj, QMenuBar):
            for act in obj.actions():
                _apply_one(act)
                if act.menu() is not None:
                    _apply_one(act.menu())
                    for sub in act.menu().actions():
                        _apply_one(sub)

    _apply_one(root)
    for child in root.findChildren(QWidget):
        _apply_one(child)
    if hasattr(root, "menuBar") and callable(root.menuBar):
        mb = root.menuBar()
        if mb is not None:
            _apply_one(mb)
