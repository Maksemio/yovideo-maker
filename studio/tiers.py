"""Hardware tier matrix v2 — SINGLE SOURCE OF TRUTH for tiers.

RAM decides what FITS; chip/GPU/bandwidth only feed time estimates.
Consumed by: hardware.py (classify), install.sh (via `studio tiers --json`),
the wizard download step, and provider routing sanity checks.

Entry ≤16GB · Balanced ~24GB · Professional ~32GB · Studio 48GB+
"""
from __future__ import annotations

MODELS_BY_ID = {
    "mlx-qwen3-4b-4bit": {"hf_repo": "mlx-community/Qwen3-4B-4bit", "size_gb": 2.5, "kind": "llm", "benchmark_kind": "llm"},
    "mlx-qwen3-8b-4bit": {"hf_repo": "mlx-community/Qwen3-8B-4bit", "size_gb": 5.0, "kind": "llm", "benchmark_kind": "llm"},
    "kokoro-82m": {"hf_repo": "hexgrad/Kokoro-82M", "size_gb": 0.4, "kind": "tts", "benchmark_kind": "tts"},
    "mlx-whisper": {"hf_repo": "mlx-community/whisper-large-v3-turbo", "size_gb": 1.6, "kind": "stt", "benchmark_kind": "whisper"},
    "dreamlike-photoreal-2.0": {"hf_repo": "dreamlike-art/dreamlike-photoreal-2.0", "size_gb": 7.0, "kind": "image", "benchmark_kind": "image"},
    "flux.2-klein-4b": {"hf_repo": "black-forest-labs/FLUX.2-klein-4B", "size_gb": 16.0, "kind": "image", "benchmark_kind": "image"},
}

TIERS = {
    "entry": {
        "label": "Entry (≤16 GB)",
        "ram_band": (0, 16),
        "extras": ["dev", "mlx", "kokoro", "diffusers"],
        "models": ["mlx-qwen3-4b-4bit", "kokoro-82m", "dreamlike-photoreal-2.0"],
        "notes": "Small quantized LLM, sequential stages, Lanczos upscale. Shorter videos recommended.",
    },
    "balanced": {
        "label": "Balanced (~24 GB)",
        "ram_band": (16, 28),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-8b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0"],
        "notes": "The sweet spot for most MacBooks. Images+voice can overlap.",
    },
    "professional": {
        "label": "Professional (~32 GB)",
        "ram_band": (28, 40),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-8b-4bit", "kokoro-82m", "mlx-whisper", "flux.2-klein-4b"],
        "notes": "FLUX-class images with slicing; balanced quality/speed.",
    },
    "studio": {
        "label": "Studio (48 GB+)",
        "ram_band": (40, None),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-8b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0", "flux.2-klein-4b"],
        "notes": "Full quality set, parallel render workers, native-res option.",
    },
}

# Back-compat aliases
TIER_ORDER = ["entry", "balanced", "professional", "studio"]


def tier_for_ram(ram_gb: float) -> str:
    if ram_gb <= 16:
        return "entry"
    if ram_gb <= 28:
        return "balanced"
    if ram_gb <= 40:
        return "professional"
    return "studio"


def inference_budget_gb(ram_gb: float) -> float:
    """RAM available to models after OS/frontend reserve + safety headroom."""
    return max(1.0, ram_gb - 2.0 - 0.25 * ram_gb)


def tier_plan(tier: str) -> dict:
    t = TIERS[tier]
    models, total = [], 0.0
    for mid in t["models"]:
        m = MODELS_BY_ID[mid]
        total += m["size_gb"]
        models.append({"id": mid, **m})
    return {"tier": tier, "label": t["label"], "notes": t["notes"],
            "extras": t["extras"], "models": models, "total_gb": round(total, 1)}
