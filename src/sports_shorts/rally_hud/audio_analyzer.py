"""Audio extraction (FFmpeg -> mono 22050Hz WAV) and shuttle-hit onset detection (HPSS + Butterworth + librosa)."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Sequence

from sports_shorts.core.contracts import PiecewiseTimeMapping
from sports_shorts.core.errors import AnalysisCancelled, ClipGenerationError, RenderToolUnavailable
from sports_shorts.rally_hud.config import RallyHudConfig
from sports_shorts.rally_hud.models import AudioAnalysisDebugInfo, HitDebugEntry, RallyHitMetadata


def _import_audio_stack() -> tuple[Any, Any, Any, Any]:
    """Lazy-import numpy/scipy/soundfile/librosa so old flows remain runnable even before `.\dev sync`."""
    missing: list[str] = []
    np_mod = scipy_sig = sf_mod = librosa_mod = None
    try:
        import numpy as np_mod  # type: ignore[no-redef]
    except ImportError:
        missing.append("numpy")
    try:
        from scipy import signal as scipy_sig  # type: ignore[no-redef]
    except ImportError:
        missing.append("scipy")
    try:
        import soundfile as sf_mod  # type: ignore[no-redef]
    except ImportError:
        missing.append("soundfile")
    try:
        import librosa as librosa_mod  # type: ignore[no-redef]
    except ImportError:
        missing.append("librosa")

    if missing:
        raise ClipGenerationError(
            f"Rally Hit Counter requires missing Python package(s): {', '.join(missing)}. "
            "Run `.\\dev sync` (or `pip install -r requirements.txt`) to install them."
        )
    return np_mod, scipy_sig, sf_mod, librosa_mod


def extract_mono_wav(
    video_path: Path,
    wav_path: Path,
    *,
    ffmpeg_path: str | None = None,
    sample_rate: int = 22_050,
    start_ms: int | None = None,
    duration_ms: int | None = None,
    timeout_seconds: float = 120.0,
    cancel_event: threading.Event | None = None,
) -> Path | None:
    """Extract a mono PCM WAV at `sample_rate` Hz from `video_path` using FFmpeg.

    Returns `None` cleanly when the input video contains no decodable audio stream.
    """
    exe = ffmpeg_path or shutil.which("ffmpeg")
    if not exe:
        raise RenderToolUnavailable("FFmpeg was not found on PATH. Install FFmpeg to extract rally audio.")
    if cancel_event is not None and cancel_event.is_set():
        raise AnalysisCancelled("Audio extraction was cancelled.")

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start_ms is not None and start_ms > 0:
        cmd.extend(["-ss", f"{start_ms / 1_000.0:.3f}"])
    if duration_ms is not None and duration_ms > 0:
        cmd.extend(["-t", f"{duration_ms / 1_000.0:.3f}"])
    cmd.extend([
        "-i",
        str(video_path.expanduser().resolve()),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(int(sample_rate)),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(wav_path.resolve()),
    ])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=creationflags,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                raise AnalysisCancelled("Audio extraction was cancelled.")
            try:
                _out, err = proc.communicate(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    if proc.returncode != 0:
        lower = (err or "").lower()
        if "does not contain any stream" in lower or "matches no streams" in lower or "output file #0 does not contain any stream" in lower:
            if wav_path.exists():
                wav_path.unlink(missing_ok=True)
            return None
        detail = " ".join((err or "").split()[-24:])
        raise ClipGenerationError(f"Could not extract rally audio WAV with FFmpeg. {detail}".strip())

    if not wav_path.is_file() or wav_path.stat().st_size <= 44:
        return None
    return wav_path


def _extract_percussive_bandpassed_envelope(
    wav_path: Path,
    config: RallyHudConfig,
) -> tuple[Any, int, float, Any, Any, tuple[str, ...]]:
    """Run HPSS + 4th-order zero-phase Butterworth bandpass + onset_strength once."""
    np, scipy_sig, sf, librosa = _import_audio_stack()
    warnings: list[str] = []

    y, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
    if getattr(y, "ndim", 1) > 1:
        y = np.mean(y, axis=1, dtype=np.float32)
    y = np.asarray(y, dtype=np.float32)

    if sr != config.sample_rate and y.size > 0:
        y = librosa.resample(y, orig_sr=sr, target_sr=config.sample_rate)
        sr = config.sample_rate

    duration_s = float(y.size / sr) if sr > 0 else 0.0
    if y.size < max(64, config.hop_length * 2):
        warnings.append("Audio stream is too short for onset detection.")
        empty = np.zeros(1, dtype=np.float32)
        return y, sr, duration_s, empty, empty, tuple(warnings)

    peak = float(np.max(np.abs(y)))
    if not math.isfinite(peak) or peak < 1e-6:
        warnings.append("Audio stream is silent; 0 hits detected.")
        empty = np.zeros(max(1, y.size // config.hop_length), dtype=np.float32)
        return y, sr, duration_s, empty, np.zeros_like(y, dtype=np.float32), tuple(warnings)

    # 1. Harmonic-Percussive Source Separation to suppress commentary & venue hum
    _y_harmonic, y_percussive = librosa.effects.hpss(y, margin=float(config.hpss_margin))

    # 2. Zero-phase 4th-order Butterworth bandpass (1500 Hz - 6000 Hz by default)
    nyquist = sr * 0.5
    low_hz = max(20.0, min(float(config.bandpass_low_hz), nyquist * 0.90))
    high_hz = max(low_hz + 50.0, min(float(config.bandpass_high_hz), nyquist * 0.96))
    sos = scipy_sig.butter(
        int(config.bandpass_order),
        [low_hz, high_hz],
        btype="bandpass",
        fs=float(sr),
        output="sos",
    )
    if y_percussive.size > 32:
        y_filtered = scipy_sig.sosfiltfilt(sos, y_percussive).astype(np.float32, copy=False)
    else:
        y_filtered = scipy_sig.sosfilt(sos, y_percussive).astype(np.float32, copy=False)

    # 3. Onset strength envelope
    onset_env = librosa.onset.onset_strength(
        y=y_filtered,
        sr=sr,
        hop_length=int(config.hop_length),
    ).astype(np.float32, copy=False)

    return y, sr, duration_s, onset_env, y_filtered, tuple(warnings)


def _pick_onsets_from_envelope(
    onset_env: Any,
    y_filtered: Any,
    *,
    sr: int,
    duration_s: float,
    video_id: str,
    config: RallyHudConfig,
    delta_override: float | None = None,
    warnings: tuple[str, ...] = (),
) -> tuple[RallyHitMetadata, AudioAnalysisDebugInfo]:
    """Detect crisp shuttle-racket impulses while rejecting commentator sibilants & applause.

    Combines librosa spectral-flux `onset_strength` with a 12ms linear-amplitude transient
    impulse gate (FWHM width, sharp attack & decay ratios, and local background prominence).
    """
    np, scipy_sig, _sf, librosa = _import_audio_stack()
    from scipy.ndimage import median_filter

    active_delta = float(config.delta if delta_override is None else delta_override)
    hop = int(config.hop_length)

    env_max = float(np.max(onset_env)) if onset_env.size else 0.0
    if env_max > 1e-8:
        norm_env = (onset_env / env_max).astype(np.float32, copy=False)
    else:
        norm_env = np.zeros_like(onset_env, dtype=np.float32)

    hit_times: list[float] = []
    entries: list[HitDebugEntry] = []

    win_s = max(16, int(round(0.012 * sr)))
    hop_e = max(8, int(round(0.004 * sr)))
    hop_e_sec = hop_e / float(sr)

    if env_max > 1e-8 and y_filtered.size > win_s * 3:
        # Fast rolling 12ms linear RMS envelope (4ms resolution)
        sq = np.square(y_filtered, dtype=np.float64)
        cs = np.concatenate(([0.0], np.cumsum(sq, dtype=np.float64)))
        idx_e = np.arange(0, y_filtered.size - win_s, hop_e)
        rms_fine = np.sqrt(np.maximum(0.0, (cs[idx_e + win_s] - cs[idx_e]) / float(win_s))).astype(np.float32)
        times_fine = idx_e / float(sr)
        max_rms = float(np.max(rms_fine)) if rms_fine.size else 0.0

        if max_rms > 1e-6:
            # Interpolate normalized librosa onset_strength onto the fine impulse grid
            frame_times = librosa.frames_to_time(np.arange(norm_env.size), sr=sr, hop_length=hop)
            oenv_fine = np.interp(times_fine, frame_times, norm_env).astype(np.float32)

            # ~0.6s rolling median background floor + pre-attack (-60..-20ms) & post-decay (+36..+96ms)
            bg_size = max(15, int(round(0.60 / hop_e_sec)) | 1)
            local_bg = median_filter(rms_fine, size=bg_size) + 1e-5
            pre_len = max(3, int(round(0.040 / hop_e_sec)))
            post_len = max(4, int(round(0.060 / hop_e_sec)))
            pre_mean = np.convolve(rms_fine, np.ones(pre_len, dtype=np.float32) / float(pre_len), mode="same")
            pre_shift = np.roll(pre_mean, max(2, int(round(0.040 / hop_e_sec))))
            pre_shift[: max(2, int(round(0.040 / hop_e_sec)))] = float(local_bg[0])
            post_mean = np.convolve(rms_fine, np.ones(post_len, dtype=np.float32) / float(post_len), mode="same")
            post_shift = np.roll(post_mean, -max(3, int(round(0.064 / hop_e_sec))))
            post_shift[-max(3, int(round(0.064 / hop_e_sec))) :] = float(local_bg[-1])

            # Candidate peaks separated by min_wait_sec
            min_dist = max(1, int(round(config.min_wait_sec / hop_e_sec)))
            p50_rms = float(np.median(rms_fine))
            # Scale amplitude floor smoothly with user's `delta` (default delta=0.15 -> ~0.090 * max_rms)
            min_abs_rms = max(p50_rms * 3.0, max_rms * max(0.03, active_delta * 0.60))
            cand_peaks, _ = scipy_sig.find_peaks(
                rms_fine,
                distance=min_dist,
                height=min_abs_rms,
                prominence=min_abs_rms * 0.55,
            )

            max_fwhm = float(config.max_impulse_fwhm_ms)
            min_atk = float(config.min_attack_ratio)
            min_dec = float(config.min_decay_ratio)
            min_oenv = min(0.85, max(0.06, active_delta))

            last_t: float | None = None
            for pk in cand_peaks:
                pk_i = int(pk)
                t_sec = float(times_fine[pk_i])
                if t_sec < 0.0 or (duration_s > 0.0 and t_sec > duration_s):
                    continue
                if last_t is not None and (t_sec - last_t) < config.min_wait_sec - 1e-6:
                    continue

                r_val = float(rms_fine[pk_i])
                sharpness = r_val / float(local_bg[pk_i])
                atk = r_val / (float(pre_shift[pk_i]) + 1e-5)
                dec = r_val / (float(post_shift[pk_i]) + 1e-5)

                # Local librosa onset confirmation within +/- 24ms
                o_lo = max(0, pk_i - 6)
                o_hi = min(oenv_fine.size, pk_i + 7)
                o_val = float(np.max(oenv_fine[o_lo:o_hi])) if o_hi > o_lo else 0.0

                # Measure impulse duration (FWHM in ms) to reject 60-220ms speech sibilants & crowd cheers
                half_val = 0.5 * r_val
                li = pk_i
                while li > 0 and rms_fine[li] >= half_val:
                    li -= 1
                ri = pk_i
                while ri < rms_fine.size - 1 and rms_fine[ri] >= half_val:
                    ri += 1
                fwhm_ms = (ri - li) * hop_e_sec * 1_000.0

                if (
                    fwhm_ms <= max_fwhm
                    and atk >= min_atk
                    and dec >= min_dec
                    and sharpness >= 4.5
                    and o_val >= min_oenv
                ):
                    gap = (t_sec - last_t) if last_t is not None else None
                    hit_times.append(round(t_sec, 3))
                    entries.append(
                        HitDebugEntry(
                            hit_number=len(hit_times),
                            timestamp_s=round(t_sec, 3),
                            gap_from_prev_s=round(gap, 3) if gap is not None else None,
                            onset_strength=round(o_val, 4),
                        )
                    )
                    last_t = t_sec

    metadata = RallyHitMetadata(
        video_id=video_id,
        duration=round(duration_s, 3),
        total_hits=len(hit_times),
        hit_timestamps=tuple(hit_times),
    )
    debug_info = AudioAnalysisDebugInfo(
        video_id=video_id,
        duration_s=round(duration_s, 3),
        sample_rate=sr,
        hpss_margin=float(config.hpss_margin),
        bandpass_low_hz=float(config.bandpass_low_hz),
        bandpass_high_hz=float(config.bandpass_high_hz),
        min_wait_sec=float(config.min_wait_sec),
        delta=active_delta,
        onset_env_min=float(np.min(norm_env)) if norm_env.size else 0.0,
        onset_env_median=float(np.median(norm_env)) if norm_env.size else 0.0,
        onset_env_p90=float(np.percentile(norm_env, 90)) if norm_env.size else 0.0,
        onset_env_max=float(np.max(norm_env)) if norm_env.size else 0.0,
        entries=tuple(entries),
        warnings=warnings,
    )
    return metadata, debug_info


def detect_rally_hits_from_wav(
    wav_path: Path,
    *,
    video_id: str,
    config: RallyHudConfig = RallyHudConfig(),
    duration_override: float | None = None,
) -> tuple[RallyHitMetadata, AudioAnalysisDebugInfo]:
    """Run HPSS + Butterworth bandpass + transient impulse onset picking on an extracted mono WAV."""
    _y, sr, wav_dur, onset_env, y_filtered, warnings = _extract_percussive_bandpassed_envelope(wav_path, config)
    duration_s = float(duration_override) if duration_override is not None and duration_override > 0 else wav_dur
    return _pick_onsets_from_envelope(
        onset_env,
        y_filtered,
        sr=sr,
        duration_s=duration_s,
        video_id=video_id,
        config=config,
        warnings=warnings,
    )


def sweep_delta_on_wav(
    wav_path: Path,
    *,
    video_id: str,
    deltas: Sequence[float],
    config: RallyHudConfig = RallyHudConfig(),
    duration_override: float | None = None,
) -> list[tuple[float, RallyHitMetadata, AudioAnalysisDebugInfo]]:
    """Run HPSS + bandpass ONCE and evaluate multiple `delta` thresholds for rapid tuning."""
    _y, sr, wav_dur, onset_env, y_filtered, warnings = _extract_percussive_bandpassed_envelope(wav_path, config)
    duration_s = float(duration_override) if duration_override is not None and duration_override > 0 else wav_dur
    results: list[tuple[float, RallyHitMetadata, AudioAnalysisDebugInfo]] = []
    for delta_val in deltas:
        meta, dbg = _pick_onsets_from_envelope(
            onset_env,
            y_filtered,
            sr=sr,
            duration_s=duration_s,
            video_id=video_id,
            config=config,
            delta_override=float(delta_val),
            warnings=warnings,
        )
        results.append((float(delta_val), meta, dbg))
    return results


def write_debug_click_track_wav(
    source_wav: Path,
    hit_timestamps: Sequence[float],
    output_wav: Path,
) -> Path:
    """Mix short 25ms 1200Hz audible beeps onto the extracted audio for ear-checking hit alignment."""
    np, _scipy_sig, sf, _librosa = _import_audio_stack()
    y, sr = sf.read(str(source_wav), dtype="float32", always_2d=False)
    if getattr(y, "ndim", 1) > 1:
        y = np.mean(y, axis=1, dtype=np.float32)
    mixed = np.asarray(y, dtype=np.float32).copy() * 0.75
    beep_len = max(16, int(round(sr * 0.025)))
    t = np.arange(beep_len, dtype=np.float32) / float(sr)
    envelope = np.hanning(beep_len).astype(np.float32)
    beep = (0.65 * np.sin(2.0 * math.pi * 1200.0 * t) * envelope).astype(np.float32)
    for ts in hit_timestamps:
        idx = int(round(ts * sr))
        if 0 <= idx < mixed.size:
            end = min(mixed.size, idx + beep_len)
            mixed[idx:end] += beep[: end - idx]
    mixed = np.clip(mixed, -0.98, 0.98)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output_wav), mixed, sr, subtype="PCM_16")
    return output_wav


def analyze_video_hits(
    video_path: Path,
    *,
    video_id: str | None = None,
    config: RallyHudConfig = RallyHudConfig(),
    ffmpeg_path: str | None = None,
    start_ms: int | None = None,
    duration_ms: int | None = None,
    duration_override: float | None = None,
    debug_dir: Path | None = None,
    write_click_track: bool = False,
    cancel_event: threading.Event | None = None,
) -> tuple[RallyHitMetadata, AudioAnalysisDebugInfo]:
    """Extract mono 22050Hz WAV from `video_path` and run full audio onset hit detection."""
    vid = video_id or video_path.stem or "rally"
    with tempfile.TemporaryDirectory(prefix=".rally_hud_wav_") as tmp_dir:
        wav_path = Path(tmp_dir) / f"{vid}.wav"
        extracted = extract_mono_wav(
            video_path,
            wav_path,
            ffmpeg_path=ffmpeg_path,
            sample_rate=config.sample_rate,
            start_ms=start_ms,
            duration_ms=duration_ms,
            cancel_event=cancel_event,
        )
        fallback_dur = (
            float(duration_override)
            if duration_override is not None and duration_override > 0
            else ((duration_ms / 1_000.0) if duration_ms else 0.0)
        )
        if extracted is None:
            meta = RallyHitMetadata(video_id=vid, duration=fallback_dur, total_hits=0, hit_timestamps=())
            dbg = AudioAnalysisDebugInfo(
                video_id=vid,
                duration_s=fallback_dur,
                sample_rate=config.sample_rate,
                hpss_margin=config.hpss_margin,
                bandpass_low_hz=config.bandpass_low_hz,
                bandpass_high_hz=config.bandpass_high_hz,
                min_wait_sec=config.min_wait_sec,
                delta=config.delta,
                onset_env_min=0.0,
                onset_env_median=0.0,
                onset_env_p90=0.0,
                onset_env_max=0.0,
                entries=(),
                warnings=("Source video has no decodable audio stream; 0 hits detected.",),
            )
            return meta, dbg

        meta, dbg = detect_rally_hits_from_wav(
            extracted,
            video_id=vid,
            config=config,
            duration_override=duration_override,
        )
        if debug_dir is not None:
            debug_dir.mkdir(parents=True, exist_ok=True)
            meta.save_json(debug_dir / f"{vid}.hits.json")
            (debug_dir / f"{vid}.debug.txt").write_text(dbg.format_report(), encoding="utf-8")
            if write_click_track:
                write_debug_click_track_wav(extracted, meta.hit_timestamps, debug_dir / f"{vid}.clicks.wav")
        return meta, dbg


def remap_source_hits_to_output_timeline(
    source_hit_seconds: Sequence[float],
    piecewise_map: Sequence[PiecewiseTimeMapping],
    final_duration_s: float,
    *,
    min_wait_sec: float = 0.0,
) -> tuple[float, ...]:
    """Map source-video hit timestamps through V1.1 PiecewiseTimeMapping (segments/slow-mo/freeze)."""
    if not piecewise_map:
        return tuple(round(t, 3) for t in source_hit_seconds if 0.0 <= t <= final_duration_s)

    mapped: list[float] = []
    for raw_t in source_hit_seconds:
        src_ms = raw_t * 1_000.0
        for piece in piecewise_map:
            if str(piece.mapping_kind) in {"freeze", "freeze_hold"}:
                continue
            s0 = piece.source_in.to_ms()
            s1 = piece.source_out.to_ms()
            if s0 - 1e-3 <= src_ms <= s1 + 1e-3:
                out_in = piece.output_in if piece.output_in is not None else piece.composition_in
                out_out = piece.output_out if piece.output_out is not None else piece.composition_out
                o0 = out_in.to_ms()
                o1 = out_out.to_ms()
                src_span = max(1e-6, s1 - s0)
                ratio = max(0.0, min(1.0, (src_ms - s0) / src_span))
                out_s = (o0 + ratio * (o1 - o0)) / 1_000.0
                if 0.0 <= out_s <= final_duration_s + 0.05:
                    mapped.append(round(min(final_duration_s, out_s), 3))
                break

    mapped.sort()
    if min_wait_sec <= 0.0:
        return tuple(mapped)
    deduped: list[float] = []
    for t in mapped:
        if not deduped or (t - deduped[-1]) >= min_wait_sec - 1e-6:
            deduped.append(t)
    return tuple(deduped)
