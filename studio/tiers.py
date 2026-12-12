"""Hardware tier matrix v2 — SINGLE SOURCE OF TRUTH for tiers.

RAM decides what FITS; chip/GPU/bandwidth only feed time estimates.
Consumed by: hardware.py (classify), install.sh (via `studio tiers --json`),
the wizard download step, and provider routing sanity checks.

Entry ≤16GB · Balanced ~24GB · Professional ~32GB · Studio 48GB+
"""
from __future__ import annotations

MODELS_BY_ID = {
    "mlx-qwen3-4b-4bit": {"hf_repo": "mlx-community/Qwen3-4B-4bit", "size_gb": 2.5, "kind": "llm", "benchmark_kind": "llm", "ram_gb": 3.5, "min_ram_gb": 0},
    "mlx-qwen3-8b-4bit": {"hf_repo": "mlx-community/Qwen3-8B-4bit", "size_gb": 5.0, "kind": "llm", "benchmark_kind": "llm", "ram_gb": 6, "min_ram_gb": 0},
    "mlx-qwen3-14b-4bit": {"hf_repo": "mlx-community/Qwen3-14B-4bit", "size_gb": 9.0, "kind": "llm", "benchmark_kind": "llm", "ram_gb": 10, "min_ram_gb": 16},
    "mlx-gemma-4-12b-4bit": {"hf_repo": "mlx-community/gemma-4-12B-it-4bit", "size_gb": 7.0, "kind": "llm", "benchmark_kind": "llm", "ram_gb": 8.5, "min_ram_gb": 12},
    "mlx-qwen3-30b-a3b-4bit": {"hf_repo": "mlx-community/Qwen3-30B-A3B-4bit", "size_gb": 17.0, "kind": "llm", "benchmark_kind": "llm", "ram_gb": 19, "min_ram_gb": 28},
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
        "models": ["mlx-gemma-4-12b-4bit", "kokoro-82m", "dreamlike-photoreal-2.0"],
        "default_llm": "mlx-gemma-4-12b-4bit",
        "notes": "Small quantized LLM, sequential stages, Lanczos upscale. Shorter videos recommended.",
    },
    "balanced": {
        "label": "Balanced (~24 GB)",
        "ram_band": (16, 28),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-gemma-4-12b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0"],
        "default_llm": "mlx-gemma-4-12b-4bit",
        "notes": "Sweet spot (~24GB): Gemma-4-12B universal brain, Dreamlike images, whisper verify. Connect OpenRouter + Brain Boost for stronger cloud writing anytime.",
    },
    "professional": {
        "label": "Professional (~32 GB)",
        "ram_band": (28, 40),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-gemma-4-12b-4bit", "kokoro-82m", "mlx-whisper", "flux.2-klein-4b"],
        "default_llm": "mlx-gemma-4-12b-4bit",
        "notes": "FLUX-class images + Gemma-4-12B universal brain. LLM unloads before image stage. Brain Boost (OpenRouter) for stronger writing.",
    },
    "studio": {
        "label": "Studio (48 GB+)",
        "ram_band": (40, None),
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-30b-a3b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0", "flux.2-klein-4b"],
        "default_llm": "mlx-qwen3-30b-a3b-4bit",
        "notes": "Studio only: Qwen3-30B-A3B MoE brain (near-32B writing at ~3B speed) + full quality set. Everyone else defaults to Gemma-4-12B.",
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
            "extras": t["extras"], "models": models, "total_gb": round(total, 1),
            "default_llm": t.get("default_llm")}
