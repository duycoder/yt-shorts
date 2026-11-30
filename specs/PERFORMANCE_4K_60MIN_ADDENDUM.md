# Performance & Resource Tuning Addendum — Long-Form 4K (60-Minute) Sports Footage

## Context

Real sports recordings are frequently **4K (`3840×2160`) at 30–60 fps and 45–90 minutes long** (10–30 GB MP4/MOV files). Without explicit long-form tuning, standard FFmpeg and desktop GUI patterns stall for minutes or exhaust memory when extracting short highlights from late timestamps (e.g., minute 52 of a 60-minute match).

This specification addendum applies across Phases 2–8 and establishes concrete engineering invariants.

## Bottlenecks Identified & Required Mitigations

### 1. Fast Input Keyframe Seeking (`-ss` / `-t` before `-i`)
- **Problem:** Placing `trim=start=3150:end=3160` after `-i source.mp4` forces FFmpeg to decode all preceding 4K frames from `00:00` to `52:30` before reaching the segment.
- **Requirement:**
  - **Tracking frame sampler (`composition/service.py`):** When `segment.source_start_ms > 2_000`, pass `-ss <start - 2s> -t <duration + 2.5s>` *before* `-i`, then apply exact residual `trim=start=<local_start>:end=<local_end>` inside `-vf`. Use `scale=160:90:flags=fast_bilinear`.
  - **Clip & Effects Renderer (`clips/renderer.py`, `editing/ffmpeg_graph.py`):**
    - When all segments sit within a compact window (`max_end - min_start <= 30_000 ms`) and `min_start > 5_000 ms`, apply a single fast input seek (`-ss`, `-t`) before the single `-i` and offset segment `trim`/`atrim` timestamps by `seek_ms`.
    - When multiple segments span a wide range across a long match (`max_end - min_start > 30_000 ms` and `len(segments) > 1`), open one fast-sought `-ss <s_i> -t <d_i> -i <source>` input per segment so FFmpeg jumps directly to each highlight via the container index without decoding intermediate minutes of 4K footage.
    - Preserve exact un-sought behavior when `min_start <= 5_000 ms` and span `<= 30_000 ms` so short clips incur zero overhead and remain deterministic.

### 2. Streaming Bounded-Memory Signal Extraction (`highlights/signals.py`)
- **Problem:** Decoding a 60-minute 4K video via `process.communicate()` buffers tens of megabytes of raw frames/PCM in RAM before computing diffs and uses slow default scaling on every 4K frame.
- **Requirement:**
  - Use `-threads 0` and `scale=128:72:flags=fast_bilinear`.
  - On long sources (`duration_ms >= 600_000` with `sample_interval_ms >= 1_000`), pass `-skip_frame noref` so non-reference B-frames are skipped during H.264/HEVC decoding (40–60% lower 4K decode CPU without sacrificing 1 s visual signal density).
  - Stream raw grayscale video frames and 8 kHz mono PCM windows incrementally from `process.stdout` in bounded chunks instead of accumulating full 60-minute buffers in RAM, keeping peak Python memory O(1) with respect to video length.

### 3. Fast Background Blur & Multi-Threaded Rendering (`clips/renderer.py`, `editing/ffmpeg_graph.py`)
- **Problem:** Running `boxblur=20:2` on a full `1080×1920` upscaled 4K frame is CPU-heavy.
- **Requirement:**
  - For `fit_background` blur mode, downscale `[bg]` to a compact proxy (`270×480` or quarter output size), apply `boxblur=6:2`, then smoothly upscale to `(output_width, output_height)`. Produces smoother blur at ~10× higher throughput.
  - Pass `-threads 0` to FFmpeg decode/encode stages so multi-core CPUs are used effectively.

### 4. Bounded Preview Proxy Frames in Qt UI (`ui/composition_dialog.py`, `ui/effects_dialog.py`)
- **Problem:** Converting every decoded 4K `QVideoFrame` via `frame.toImage()` allocates ~33 MB per frame on the GUI thread.
- **Requirement:**
  - Retain exact source pixel dimensions (`source_width`, `source_height`) for crop geometry while scaling the display `QImage` held in memory to at most `1280×720` (`KeepAspectRatio`).

### 5. Large-File Integrity Verification (`clips/service.py`, `media/import_service.py`)
- **Problem:** Re-reading a 20 GB 4K source file byte-for-byte after every Short export causes 30–60 seconds of redundant disk I/O even when file size and mtime never changed.
- **Requirement:**
  - Use a 4 MB sequential read buffer during initial import hashing (`media/import_service.py`).
  - During post-render integrity checks (`clips/service.py`), perform full SHA-256 verification on files `<= 256 MB` (all standard/test files). On large files (`> 256 MB`), capture pre-render `(size, mtime_ns)` and post-render `(size, mtime_ns)` plus fast 4 MB head/middle/tail sampling; escalate to full SHA-256 verification if metadata changed.

### 6. Bounded Reference Video Analysis (`styles/reference_analyzer.py`)
- **Requirement:** Never decode an entire 60-minute reference video during Phase 6 Reference Style Analysis. Probe metadata once and sample at most 3 bounded 20-second windows (start, middle, end — max 60 seconds total) via fast `-ss` keyframe seeks at `160×90` `fast_bilinear`.

## Verification Targets
- Fast seek on a synthetic long-form 4K (`3840×2160`) clip renders a late-timestamp Short in seconds rather than minutes.
- Streaming highlight extraction uses bounded O(1) Python frame memory.
- Preview UI downscales 4K frames to `<= 1280×720` without altering crop coordinates.
- Zero regressions across Phases 1–5 tests.
