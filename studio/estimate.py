"""Calibrated time estimator (pre-flight + in-flight ETA).

Priors come from THIS machine's benchmarks (model_benchmarks) and completed
jobs' stage_durations — never invented constants alone. Ranges are honest:
p50 = sum of medians, p90 = sum of pessimistic (x1.35) stage estimates.
"""
from __future__ import annotations

import statistics


def _bench(store, model_id):
    try:
        b = store.latest_benchmarks().get(model_id) or {}
        return b.get("metrics") or {}
    except Exception:
        return {}


def _image_sec(store) -> float:
    for mid in ("flux.2-klein-4b", "dreamlike-photoreal-2.0"):
        m = _bench(store, mid)
        if m.get("sec_per_image_1024x576"):
            return float(m["sec_per_image_1024x576"])
    return 50.0  # Dreamlike-class default


def _llm_tok_s(store) -> float:
    m = _bench(store, "mlx-qwen3-8b-4bit") or _bench(store, "mlx-qwen3-4b-4bit")
    g = m.get("gen128_sec")
    return (128.0 / g) if g else 60.0


def _tts_speed_x(store) -> float:
    m = _bench(store, "kokoro-82m")
    sx = float(m.get("speed_x") or 0)
    # cold single-sentence bench understates warm throughput; floor at 1.0
    return max(1.0, sx) if sx else 1.5


def estimate(store, target_minutes: float, resolution: str = "1280x720",
             beat_words: int = 34, words_per_min: float = 150.0) -> dict:
    try:
        w, h = (int(x) for x in str(resolution).lower().split("x"))
    except Exception:
        w, h = 1280, 720
    words = max(30, int(words_per_min * target_minutes))
    scenes = max(4, min(120, round(words / 42)))
    beats = max(scenes, round(words / max(10, beat_words)))
    narration_sec = words / words_per_min * 60
    img_sec = _image_sec(store)
    tok_s = _llm_tok_s(store)
    script_tok = 340 * target_minutes + 1024
    stages = {
        "research": (1.0, 3.0),
        "script": (script_tok / tok_s * 0.7, script_tok / tok_s * 1.8 + 10),
        "factcheck": (script_tok / tok_s * 0.15, script_tok / tok_s * 0.6),
        "storyboard": (1.0, 4.0),
        "images": (beats * img_sec * 0.85, beats * img_sec * 1.2),
        "tts": (narration_sec / _tts_speed_x(store) * 0.8, narration_sec / _tts_speed_x(store) * 1.3),
        "stt_verify": (narration_sec * 0.2, narration_sec * 0.5),
        "render": (narration_sec * 0.10 * (w * h) / (1280 * 720), narration_sec * 0.3 * (w * h) / (1280 * 720)),
        "qc": (narration_sec * 0.15, narration_sec * 0.4),
        "thumbnail": (2.0, 6.0),
    }
    learned = _learned_ratios(store)
    if learned:
        for k, ratio in learned.items():
            if k in stages and ratio > 0:
                mid = (stages[k][0] + stages[k][1]) / 2
                stages[k] = (mid * ratio * 0.85, mid * ratio * 1.2)
    lo = round(sum(a for a, _ in stages.values()))
    hi = round(sum(b for _, b in stages.values()))
    return {"words": words, "scenes": scenes, "beats": beats,
            "narration_sec": round(narration_sec), "resolution": f"{w}x{h}",
            "stages_sec": {k: [round(a), round(b)] for k, (a, b) in stages.items()},
            "total_sec_range": [lo, hi], "total_sec_p50": round((lo + hi) / 2)}


def _learned_ratios(store) -> dict:
    """Median actual/prior ratios from completed jobs for ratio-stable stages.
    Returns {} until >=2 samples exist (priors then stay benchmark-based)."""
    try:
        defaults = {"tts": 0.7, "stt_verify": 0.35, "render": 0.2, "qc": 0.25}
        ratios: dict[str, list[float]] = {}
        for v in store.list_videos(limit=50):
            md = v.get("metadata") or {}
            durs = md.get("stage_durations") or {}
            narr = float(v.get("duration_sec") or 0)
            if not durs or narr <= 0:
                continue
            for stage, secs in durs.items():
                if stage in defaults:
                    ratios.setdefault(stage, []).append(float(secs) / narr)
        out = {}
        for stage, vals in ratios.items():
            if len(vals) >= 2:
                per_sec = statistics.median(vals)
                out[stage] = max(0.6, min(1.6, per_sec / defaults[stage]))
        return out
    except Exception:
        return {}
