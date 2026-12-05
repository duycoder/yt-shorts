"""Procedural, royalty-free subtle Smash Impact SFX accent track generator for peak rally hits."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence


def select_smash_timestamps(
    hit_timestamps: Sequence[float],
    hit_strengths: Sequence[float] = (),
    *,
    threshold: float = 0.78,
    max_sfx: int = 3,
    min_spacing_s: float = 2.5,
) -> tuple[float, ...]:
    """Select up to `max_sfx` strongest peak smash moments spaced at least `min_spacing_s` apart."""
    if not hit_timestamps or max_sfx <= 0:
        return ()

    if not hit_strengths:
        # When strengths are unavailable (e.g. plain .hits.json), accent only the final climax shot on longer rallies
        return (round(float(hit_timestamps[-1]), 3),) if len(hit_timestamps) >= 5 else ()

    paired = [
        (float(ts), float(st))
        for ts, st in zip(hit_timestamps, hit_strengths)
        if float(st) >= float(threshold) and float(ts) >= 0.0
    ]
    if not paired:
        return ()

    # Greedily select strongest peaks while respecting minimum spacing so the effect stays light & tasteful
    paired.sort(key=lambda item: (-item[1], item[0]))
    chosen: list[float] = []
    for ts, _st in paired:
        if all(abs(ts - existing) >= min_spacing_s for existing in chosen):
            chosen.append(round(ts, 3))
            if len(chosen) >= max_sfx:
                break

    chosen.sort()
    return tuple(chosen)


def render_smash_sfx_track_wav(
    duration_s: float,
    smash_timestamps: Sequence[float],
    output_wav: Path,
    *,
    sample_rate: int = 44_100,
    gain: float = 0.24,
) -> Path | None:
    """Synthesize a clean, royalty-free stereo WAV track placing a subtle low-end punch on peak smashes."""
    if not smash_timestamps or duration_s <= 0.05:
        return None

    import numpy as np
    import soundfile as sf

    sr = int(sample_rate)
    total_samples = max(64, int(round(float(duration_s) * sr)))
    track = np.zeros(total_samples, dtype=np.float32)

    # Synthesize one 95ms clean sports sub-punch (115Hz -> 46Hz pitch drop + soft transient click)
    sfx_len = max(64, int(round(0.095 * sr)))
    t = np.arange(sfx_len, dtype=np.float32) / float(sr)
    # Instantaneous frequency sweeping exponentially from 115 Hz to 46 Hz
    f_start, f_end, tau_f = 115.0, 46.0, 0.022
    phase = 2.0 * math.pi * (f_end * t + (f_start - f_end) * tau_f * (1.0 - np.exp(-t / tau_f)))
    sub_body = np.sin(phase).astype(np.float32)

    # Smooth 2.5ms attack + 30ms decay envelope (zero click)
    atk_samples = max(8, int(round(0.0025 * sr)))
    env = np.exp(-t / 0.030).astype(np.float32)
    env[:atk_samples] *= np.linspace(0.0, 1.0, atk_samples, dtype=np.float32)
    env[-16:] *= np.linspace(1.0, 0.0, 16, dtype=np.float32)

    # Light high-mid air snap (14ms) to give crisp transient definition
    rng = np.random.default_rng(2026)
    snap_env = np.exp(-t / 0.005).astype(np.float32)
    snap = (rng.normal(0.0, 1.0, size=sfx_len).astype(np.float32) * 0.14 * snap_env)

    pulse = (sub_body * env + snap).astype(np.float32)
    peak = float(np.max(np.abs(pulse)))
    if peak > 1e-6:
        pulse = (pulse / peak) * max(0.02, min(0.70, float(gain)))

    for ts in smash_timestamps:
        # Place impact slightly pre-aligned (-6ms) so the punch lands right on the racket crack
        idx = max(0, int(round((float(ts) - 0.006) * sr)))
        if idx >= total_samples:
            continue
        end = min(total_samples, idx + sfx_len)
        track[idx:end] += pulse[: end - idx]

    track = np.clip(track, -0.92, 0.92)
    stereo = np.stack((track, track), axis=1)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output_wav), stereo, sr, subtype="PCM_16")
    return output_wav
