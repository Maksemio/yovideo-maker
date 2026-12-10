"""Hardware tier matrix: which models each Mac config gets.

Single source of truth for installer.sh, the wizard download step, and
provider auto-selection. Sizes are approximate download sizes (GB) shown to
the user BEFORE anything downloads — confirmed downloads only.
"""
from __future__ import annotations

# model_id -> {hf_repo, size_gb, kind, benchmark_kind}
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
        "label": "Entry (8 GB RAM)",
        "ram_max_exclusive": 16,
        "extras": ["dev", "mlx", "kokoro", "diffusers"],
        "models": ["mlx-qwen3-4b-4bit", "kokoro-82m", "dreamlike-photoreal-2.0"],
        "notes": "Small quantized LLM, sequential generation. 5-10 min videos recommended.",
    },
    "balanced": {
        "label": "Balanced (16 GB RAM)",
        "ram_max_exclusive": 32,
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-8b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0"],
        "notes": "Recommended for most MacBooks. 10-20 min videos.",
    },
    "studio": {
        "label": "Studio (32 GB+ RAM)",
        "ram_max_exclusive": None,
        "extras": ["dev", "mlx", "kokoro", "diffusers", "whisper"],
        "models": ["mlx-qwen3-8b-4bit", "kokoro-82m", "mlx-whisper", "dreamlike-photoreal-2.0", "flux.2-klein-4b"],
        "notes": "Full quality set. FLUX auto-promotes after its benchmark passes.",
    },
}


def tier_for_ram(ram_gb: float) -> str:
    if ram_gb < 16:
        return "entry"
    if ram_gb < 32:
        return "balanced"
    return "studio"


def tier_plan(tier: str) -> dict:
    t = TIERS[tier]
    models = []
    total = 0.0
    for mid in t["models"]:
        m = MODELS_BY_ID[mid]
        total += m["size_gb"]
        models.append({"id": mid, **m})
    return {"tier": tier, "label": t["label"], "notes": t["notes"],
            "extras": t["extras"], "models": models, "total_gb": round(total, 1)}
