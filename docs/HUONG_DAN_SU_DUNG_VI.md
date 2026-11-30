# Hướng Dẫn Sử Dụng — AI Sports Shorts Generator (Tiếng Việt)

Tài liệu này hướng dẫn quy trình **từ đầu đến cuối (End-to-End)** để biến một video trận đấu thể thao (kể cả trận dài **60 phút / 4K**) thành các **Video Ngắn dọc 9:16 (YouTube Shorts / TikTok / Reels)** bằng **AI Sports Shorts Generator**.

> **Lưu ý bản quyền & quyền riêng tư:** Ứng dụng chạy **100% trên máy tính của bạn** (không tự tải video hay phụ đề lên mạng). Chỉ xử lý video và âm thanh bạn sở hữu hoặc có quyền sử dụng hợp lệ. Ô kiểm tra URL YouTube chỉ hoạt động ngoại tuyến và không tải video từ YouTube.

---

## Tổng quan quy trình E2E (7 bước)

```text
1. Mở ứng dụng & bật Tiếng Việt
        ↓
2. Tạo / Mở Dự án (Project)
        ↓
3. Nhập video thể thao từ máy (giữ nguyên tệp gốc)
        ↓
4. Phân tích pha nổi bật & Duyệt / Chỉnh mốc thời gian
        ↓
5. Chọn Phong cách (Style), Khung hình dọc 9:16 & Hiệu ứng/Phụ đề
        ↓
6. (Tùy chọn) Dựng Timeline nhiều đoạn, Hoàn tác & Xuất hàng loạt
        ↓
7. Xuất MP4 H.264/AAC & Xem lại kết quả kiểm định chất lượng
```

---

## Bước 1 — Mở ứng dụng và chuyển sang Tiếng Việt

1. Vào thư mục `d:\MMO\social tools\shorts-tools` và **nhấp đúp** vào tệp:
   - `Start_AI_Sports_Shorts.bat`
2. Ở góc trên bên phải cửa sổ chính (cạnh nút **Settings & Diagnostics**), mở ô chọn ngôn ngữ và chọn **Tiếng Việt**.
   - Toàn bộ giao diện sẽ chuyển ngay sang Tiếng Việt mà không cần khởi động lại và tự động lưu cho các lần mở sau.
3. *(Khuyên làm lần đầu)* Nhấn **Cài đặt & Chẩn đoán** ở góc trên bên phải để kiểm tra:
   - **Hiệu năng & Bộ mã hóa:**
     - **Bộ mã hóa video:** để **Tự động** (máy hỗ trợ sẽ tự dùng GPU `h264_qsv` / `h264_nvenc` / `h264_amf`, nếu lỗi tự chuyển về CPU `libx264`).
     - **Độ phân giải xem trước (Proxy):** để `720p` (hoặc `480p` nếu chỉnh video 4K 60 phút trên máy RAM thấp).
     - **Số luồng xuất song song tối đa:** để `1` hoặc `2` khi xuất nhiều video 4K.
   - **Chẩn đoán & Khôi phục:** xác nhận đã phát hiện **FFmpeg** và **ffprobe**.

---

## Bước 2 — Tạo hoặc Mở Dự án (Project)

1. Nhấn **Tạo dự án** (hoặc **Mở dự án** nếu muốn làm tiếp dự án cũ).
2. Chọn một **thư mục trống** trên ổ cứng NTFS (ví dụ: `D:\Shorts\Giai_Cau_Long_2026`).
3. Đặt **Tên dự án** (hỗ trợ Tiếng Việt có dấu — khi đặt tên tệp xuất, ứng dụng sẽ tự chuyển không dấu an toàn như `Giai_Cau_Long_2026`).

> **An toàn dữ liệu:** Ứng dụng lưu cơ sở dữ liệu dự án trong `project.sqlite3` cùng các thư mục `edits/`, `styles/`, `revisions/`, `exports/`. Video gốc của bạn **không bao giờ bị copy trùng hay chỉnh sửa**.

---

## Bước 3 — Nhập video thể thao từ máy

1. Nhấn **Nhập video từ máy**.
2. Chọn tệp video trên máy (`.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`…).
3. Ứng dụng dùng `ffprobe` đọc thông số (thời lượng, độ phân giải, FPS, codec video/âm thanh) và hiển thị ở cột bên phải cùng trình phát xem trước.

---

## Bước 4 — Phân tích pha nổi bật & Duyệt đoạn

Ở khung **Duyệt pha nổi bật** phía dưới cửa sổ chính:

1. **Bộ môn thể thao:** chọn đúng môn (`Cầu lông`, `Bóng đá`, `Bóng rổ`, `Quần vợt`, hoặc `Thể thao tổng hợp`).
2. **Độ nhạy:**
   - **Thận trọng:** chỉ giữ các pha biến động mạnh nhất (ít đoạn hơn).
   - **Cân bằng:** mặc định cho đa số trận đấu.
   - **Mở rộng:** giữ nhiều pha hơn để bạn tự lọc (hữu ích khi video ít góc quay hoặc âm thanh nhỏ).
3. **Chu kỳ lấy mẫu:**
   - Video ngắn (< 15 phút): chọn `0.5 s` hoặc `1 s`.
   - Video dài 45–60 phút / 4K: nên chọn **`1 s` hoặc `2 s`** để phân tích rất nhanh và tiết kiệm CPU/RAM.
4. Nhấn **Phân tích nổi bật** (có thể nhấn **Hủy phân tích** bất cứ lúc nào mà không làm hỏng dữ liệu cũ).

### Duyệt và tinh chỉnh các đoạn đề xuất
- Nhấp vào từng đoạn trong danh sách để video tự tua đúng mốc đó; bật **Lặp lại đoạn chọn** để xem kỹ pha bóng.
- Chỉnh chính xác mốc **Bắt đầu / Kết thúc** rồi nhấn **Lưu mốc thời gian**.
- Nhấn **Chấp nhận** (đưa vào danh sách xuất) hoặc **Từ chối** (bỏ qua).
- Nếu phát hiện pha đẹp bị sót: tua tới vị trí đó và nhấn **Thêm pha bị sót**.
- Có thể chọn nhiều đoạn để **Gộp đoạn chọn** hoặc **Tách tại con trỏ**.

> **Mẹo nhanh cho video dài nhiều đoạn:** Bạn không bắt buộc phải bấm *Chấp nhận* từng đoạn ở cửa sổ chính — bạn có thể mở thẳng **Tạo Video Ngắn** rồi tích trực tiếp từng ô hoặc bấm **Chọn & Duyệt tất cả**.

---

## Bước 5 — Tạo Video Ngắn: Chọn Phong cách, Khung hình 9:16 & Hiệu ứng

Nhấn **Tạo Video Ngắn** ở thanh công cụ:

### 5.1. Chọn đoạn và sắp xếp thứ tự
- Tích vào ô **Chọn** ở bất kỳ đoạn nào (tích vào đoạn `Đề xuất` sẽ tự động duyệt thành `Đã duyệt`), hoặc bấm **Chọn & Duyệt tất cả**.
- Dùng **Lên trên / Xuống dưới** để đổi thứ tự xuất hiện của các pha.

### 5.2. Chọn chế độ xuất
- **Gộp các đoạn đã chọn:** ghép tất cả đoạn đã tích thành **1 Video Ngắn** hoàn chỉnh.
- **Mỗi pha một video:** mỗi đoạn đã tích xuất thành **1 tệp MP4 riêng**.
- **Chia nhiều Video Ngắn:** tự động gom các pha theo **Thời lượng mục tiêu** (ví dụ 25–30 giây/video, tối đa N video) mà không cắt ngang giữa một pha bóng đang diễn ra.
- Chỉnh **Đệm trước / Đệm sau** (ví dụ `0.5 s` – `1.0 s`) để pha bóng vào/ra tự nhiên hơn.

### 5.3. Chọn Phong cách dựng (Style) — *Nhanh nhất!*
Nhấn **Phong cách: …** để mở **Thư viện Phong cách**:
- Chọn nhanh 1 trong 10 mẫu dựng sẵn (ví dụ **Badminton Rally Highlight**, **Viral Highlights**, **Basketball Court Energy**, **Football Match Flow**, **Tennis Baseline Clean**, **Cinematic Sports**, **Sports Broadcast**, **Clean Professional**).
- Hoặc nhấn **Gợi ý phong cách tự động** để ứng dụng chấm điểm và đề xuất mẫu hợp nhất theo bộ môn & nền tảng (YouTube Shorts / TikTok / Reels).
- Kéo thanh **Cường độ phong cách** (`0%–150%`) nếu muốn hiệu ứng nhẹ hay mạnh hơn.
- *(Tùy chọn)* Tab **Phân tích Video Mẫu** cho phép chọn 1 video mẫu hợp lệ trên máy (tối đa lấy mẫu 60 giây) để tự trích xuất nhịp độ, tương phản, tông màu thành phong cách riêng của bạn.
- Nhấn **Áp dụng phong cách** — thao tác này **không làm thay đổi các mốc thời gian bạn đã duyệt** và không cần chạy lại phân tích.

### 5.4. Tinh chỉnh Khung hình dọc 9:16 (Framing)
Nhấn **Khung hình…** để mở **Xem trước Khung hình dọc**:
- **Tỷ lệ khung hình:** mặc định `9:16` (`1080×1920` chuẩn Shorts/TikTok/Reels); có thể đổi sang `16:9`, `1:1` hoặc giữ tỷ lệ gốc.
- **Chế độ căn khung:**
  - **Theo dõi thông minh:** tự bám theo cụm chuyển động chính trên sân, có chống rung (deadzone), giới hạn tốc độ lia và tự chuyển sang khung dự phòng nếu 2 VĐV tách quá xa hai bên sân.
  - **Cắt bảo vệ bảng điểm:** tự phát hiện vùng bảng điểm tĩnh ở góc màn hình để tránh bị cắt mất tỉ số.
  - **Giữ nguyên + nền phụ:** giữ toàn bộ khung ngang ở giữa và tạo nền mờ phía trên/dưới (rất đẹp cho cầu lông/bóng đá khi muốn nhìn toàn sân).
  - **Khung hình khóa thủ công:** nhấp/kéo trực tiếp trên khung xem trước và nhấn **Đặt keyframe**.
- Nhấn **Phân tích theo dõi & bảng điểm** để xem trước khung cắt màu vàng, vùng an toàn chữ màu xanh nét đứt, và vùng bảng điểm màu xanh lá, rồi nhấn **Áp dụng khung hình**.

### 5.5. Thêm Tiêu đề, Phụ đề Tiếng Việt, Quay chậm & Âm thanh
Nhấn **Hiệu ứng & phụ đề…**:
- **Nhịp độ & Chuyển động:** bật **Chuyển mờ (Crossfade)** giữa các đoạn, **Mức phóng cận (Zoom)** ở pha đỉnh, **Tần suất quay chậm** hoặc **Đóng băng khung hình** ở cú đập cầu/ghi bàn đẹp.
- **Tiêu đề & Lớp phủ:** bật **Bật tiêu đề / đồ họa chữ** và gõ trực tiếp **Tiếng Việt có dấu** (ví dụ: `Cú đập cầu cháy sân!`). Chữ tự căn trong vùng an toàn và tự né bảng điểm.
- **Phụ đề:** gõ từng dòng hoặc bấm **Nhập tệp .SRT / .VTT…** (hỗ trợ đầy đủ UTF-8 Tiếng Việt).
- **Âm thanh & Màu sắc:** mặc định giữ bình luận gốc; có thể bật **Chuẩn hóa âm lượng (-16 LUFS)**, **Mờ âm đầu/cuối**, thêm **Nhạc nền có bản quyền** (tự động giảm nhỏ nhạc khi có giọng bình luận), và chỉnh màu **Tương phản / Độ sáng / Độ bão hòa**.
- Xem so sánh **Trước / Sau (Before / After)** trực tiếp ở khung trên cùng, sau đó nhấn **Áp dụng hiệu ứng**.

---

## Bước 6 — Dựng Timeline chi tiết & Xuất Hàng loạt (Tùy chọn nâng cao)

Nếu muốn chỉnh kỹ từng phân đoạn hoặc xuất nhiều phiên bản/phong cách cùng lúc, nhấn **Dựng Timeline & Hàng loạt** (từ cửa sổ chính hoặc bên trong **Tạo Video Ngắn**):

1. **Chỉnh phân đoạn trên Timeline:**
   - Chọn một phân đoạn → chỉnh **Cắt đầu / cuối** rồi nhấn **Áp dụng cắt**.
   - Dùng **Lên trên / Xuống dưới**, **Tách**, **Gộp đoạn sau**, **Thay thế…**, **Xóa**, hoặc **Tạo lại**.
   - Bỏ tích cột **Hiệu ứng** ở phân đoạn nào bạn muốn giữ nguyên bản sạch (không zoom/slow-mo).
2. **Hoàn tác / Làm lại & Lưu phiên bản:**
   - Nhấn **Hoàn tác** / **Làm lại** nhiều bước thoải mái.
   - Nhấn **Lưu phiên bản** để lưu bản dựng hiện tại thành `rev_0001.json`, `rev_0002.json`… mà không ghi đè bản cũ; có thể quay lại bất cứ lúc nào bằng **Mở phiên bản**.
3. **Đặt tên tệp xuất an toàn & Hàng đợi xuất hàng loạt:**
   - Đổi **Tiêu đề video** và **Mẫu tên tệp**, ví dụ:
     `{project}_{sport}_{style}_{sequence}_{date}.mp4`
   - Xem trước chính xác **Đường dẫn tệp tiếp theo** (ứng dụng tự chống trùng tên bằng `_002`, `_003` và **không bao giờ ghi đè âm thầm** tệp đã tồn tại).
   - Nhấn **Đổi phong cách…** → **Thêm Timeline hiện tại vào Hàng đợi** (có thể thêm nhiều phong cách hoặc nhiều bản cắt khác nhau vào hàng đợi).
   - Nhấn **Chạy hàng đợi**. Bạn có thể **Tạm dừng / Tiếp tục / Hủy / Thử lại** từng tác vụ; nếu ứng dụng tắt giữa chừng, lần mở lại tiếp theo hàng đợi sẽ tự khôi phục các tác vụ còn hợp lệ.

---

## Bước 7 — Xuất MP4 & Kiểm tra chất lượng tự động

1. Nhấn **Tạo Video Ngắn** (ở chế độ xuất nhanh) hoặc **Chạy hàng đợi** (ở Studio).
2. Ứng dụng sẽ tự động:
   - Cắt/nối bằng **FFmpeg fast-seek** (nhảy thẳng đến phút 40–60 của video 4K trong vài giây mà không giải mã từ đầu).
   - Mã hóa chuẩn **MP4 H.264 (`yuv420p`) + AAC (`160 kbps`)** tương thích YouTube Shorts, TikTok, Facebook Reels.
   - Chạy **10 bước kiểm định chất lượng kỹ thuật** (kiểm tra container/codec, đúng độ phân giải `1080×1920`, thời lượng/FPS, đồng bộ hình–tiếng A/V, phát hiện khung đen/đứng hình, kiểm tra méo/vỡ tiếng `astats`, vùng an toàn chữ, giới hạn khung cắt, và xác minh video gốc còn nguyên vẹn SHA-256).
3. Video xuất xong xuất hiện ngay ở cột **Lịch sử xuất** — chọn tệp và nhấn **Phát tệp chọn** để xem lại ngay trong ứng dụng.

---

## Giải thích chi tiết các tùy chọn (Có minh họa người que động trong app!)

> **Mẹo:** Bấm nút **`? Giải thích & Minh họa`** ngay trong cửa sổ **Tạo Video Ngắn**, **Thư viện Phong cách**, **Khung hình**, **Hiệu ứng**, hoặc chọn menu **Dự án → Minh họa trực quan (Người que)…** để xem **mô phỏng người que chuyển động 30fps** so sánh trực tiếp `Video gốc 16:9 → Short 9:16`!

### 1. Chế độ Khung hình dọc (`Framing`)

| Chế độ | Nó là gì? | Khi nào nên dùng? |
|---|---|---|
| **Theo dõi thông minh (`Smart Track`)** | Khung cắt dọc `9:16` tự động lia mượt bám theo vận động viên / cụm chuyển động chính trên sân. | Các pha đập cầu, ghi bàn, đột phá di chuyển trái–phải cần cận cảnh rõ người chơi. |
| **Cắt chính giữa (`Center Crop`)** | Khóa cố định khung `9:16` ngay giữa màn hình, không lia. | Góc quay cố định ở tâm (giao bóng, ném phạt, phạt đền). Lưu ý: VĐV chạy ra mép sẽ bị cắt khỏi khung. |
| **Giữ toàn khung + Nền mờ (`Fit Background`)** | Giữ 100% khung ngang `16:9` ở giữa và tự làm mờ video lấp đầy phần trên/dưới của khung dọc `9:16`. | Cầu lông / quần vợt / bóng đá góc rộng muốn thấy **cả hai bên sân** cùng lúc mà không cắt mất ai. |
| **Bảo vệ bảng điểm (`Broadcast Aware`)** | Vừa bám chuyển động như Smart Track, vừa tự giữ vùng bảng tỉ số ở góc không bị cắt mất. | Video livestream / truyền hình có bảng tỉ số cố định ở góc màn hình. |
| **Tự chỉnh thủ công (`Manual`)** | Bạn tự nhấp/kéo chọn vị trí cắt và đặt các mốc keyframe theo thời gian. | Khi muốn khóa chính xác vào 1 VĐV cụ thể dù xung quanh có nhiều người di chuyển. |

### 2. Chế độ xuất / Nhịp độ (`Output Mode` / `Pacing`)

| Chế độ | Cách hoạt động | Kết quả xuất |
|---|---|---|
| **Gộp thành 1 video (`Combined`)** | `[Pha 1] + [Pha 2] + [Pha 3]` → ghép liền theo thứ tự. | `1` tệp `short_001.mp4` tổng hợp (vd: *Top pha hay nhất trận*). |
| **Mỗi pha 1 video riêng (`Per Candidate`)** | Mỗi pha đã tích tách riêng hoàn toàn. | Nhiều tệp độc lập `short_001.mp4`, `short_002.mp4`, `short_003.mp4`… để đăng dần từng ngày. |
| **Chia nhiều Video Ngắn (`Multiple Shorts`)** | Tự gom các pha vừa khít với **Thời lượng mục tiêu** (vd 25–30s/video) mà không cắt giữa pha bóng. | Rất hợp cho trận dài 60 phút có 15+ pha hay → tự chia thành 3–5 Short vừa nhịp! |

### 3. Quay chậm (`Slow-mo`) & Phóng cận (`Zoom`)

| Tùy chọn | Nó là gì? | Khi nào nên dùng? |
|---|---|---|
| **Quay chậm: Tắt (`Slow-mo: off`)** | Chạy tốc độ thực `1.0x` toàn bộ video. | Dựng gọn sạch kiểu tin tức/truyền hình hoặc cắt nhịp nhanh. |
| **Quay chậm: Chỉ pha đỉnh nhất (`Slow-mo: peak_only`)** | Chỉ làm chậm mượt **duy nhất 1 khoảnh khắc điểm cao nhất** (như cú đập cầu/ghi bàn đẹp nhất), phần còn lại giữ `1.0x`. | Nhấn đúng 1 cao trào ấn tượng mà không làm video bị chậm lê thê. |
| **Quay chậm: Chọn lọc (`Slow-mo: selective`)** | Làm chậm 1–2 pha điểm cao nhất (không áp dụng cho mọi pha), tự đồng bộ âm thanh. | Video tổng hợp kiểu điện ảnh có 2–3 pha nổi bật. |
| **Phóng cận (`Zoom: off / subtle / moderate / strong`)** | Tự phóng cận mượt (`1.08x` Nhẹ / `1.15x` Vừa / `1.24x` Mạnh) vào đúng khoảnh khắc đỉnh rồi trả về. | Tăng năng lượng Viral cho cú đánh quyết định hoặc pha ăn mừng. |

---

## Mẹo nhanh cho video thể thao dài (60 phút / 4K)

- **Phân tích nổi bật:** chọn **Chu kỳ lấy mẫu = `1 s` hoặc `2 s`**.
- **Xem trước mượt:** vào **Cài đặt & Chẩn đoán**, đặt **Độ phân giải xem trước (Proxy)** là `720p` hoặc `480p`, và đặt **Bộ mã hóa video** là `Tự động` (ưu tiên GPU nếu máy hỗ trợ).
- **Nếu file gốc bị di chuyển sang thư mục khác:** mở **Cài đặt & Chẩn đoán → Chẩn đoán & Khôi phục**, chọn video bị báo `MISSING FILE` và bấm **Liên kết lại video nguồn đã chọn…** — toàn bộ phân tích và lịch sử dự án sẽ hoạt động lại ngay.

---

## Xử lý nhanh các tình huống thường gặp

| Tình huống | Cách xử lý |
|---|---|
| Không thấy khung hình khi xem trước (màn hình đen nhưng thời gian vẫn chạy) | Ứng dụng đã tự bật chế độ khắc phục cho GPU Windows (`QT_DISABLE_HW_TEXTURES_CONVERSION=1`). Hãy đóng và mở lại bằng `Start_AI_Sports_Shorts.bat`. |
| Báo thiếu `FFmpeg` / `ffprobe` | Cài FFmpeg (ví dụ chạy `winget install Gyan.FFmpeg` trong PowerShell), thêm thư mục `bin` vào `PATH` rồi mở lại ứng dụng. |
| Muốn xuất sang ổ cứng ngoài nhưng báo lỗi publishing | Hãy chọn thư mục xuất nằm trên **ổ NTFS cục bộ** (`C:\`, `D:\`…) để hỗ trợ ghi nguyên tử không ghi đè. |
| Xem trước không thấy hiệu ứng Crossfade / Quay chậm / Giảm nhạc nền | Đây là hành vi bình thường của chế độ xem trước tốc độ cao (đã ghi chú trong thanh cảnh báo xem trước); toàn bộ hiệu ứng này được FFmpeg kết xuất chính xác khi xuất MP4. |
