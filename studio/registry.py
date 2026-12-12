"""Model registry: every model/voice/provider the studio may use, with licence,
footprint, tier gating, and benchmark slots. No hardcoded 'the model' anywhere
in the pipeline — providers resolve through here + the router.
Licence note: app code is MIT; model weights/voices keep their own licences.
"""
from __future__ import annotations

MODELS: list[dict] = [
    # --- LLM (local) ---
    {"id": "local-template-llm", "kind": "llm", "provider": "builtin", "local": True,
     "license": "MIT (builtin)", "ram_gb": 0, "disk_gb": 0, "tier_min": "entry",
     "notes": "Deterministic template writer/driver. Always available, works offline, zero downloads."},
    {"id": "mlx-qwen3-8b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Qwen3 weights, verify per-repo)", "ram_gb": 6, "disk_gb": 5, "tier_min": "balanced",
     "notes": "Recommended balanced local LLM. Requires: pip install 'yovideo-maker[mlx]'"},
    {"id": "mlx-qwen3-4b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Qwen3 weights, verify per-repo)", "ram_gb": 3.5, "disk_gb": 2.5, "tier_min": "entry",
     "notes": "Entry-tier local LLM."},
    {"id": "mlx-gemma-4-12b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Gemma weights, verify per-repo)", "ram_gb": 8.5, "disk_gb": 7, "tier_min": "entry",
     "notes": "UNIVERSAL default brain for Entry/Balanced/Professional (16/24/32GB): Gemma-4-12B-it 4bit. Good overall writing on every Mac; Studio uses Qwen3-30B-A3B instead. Brain Boost via OpenRouter for stronger cloud models."},
    {"id": "mlx-qwen3-14b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Qwen3 weights, verify per-repo)", "ram_gb": 10, "disk_gb": 9, "tier_min": "balanced",
     "notes": "Balanced-tier default brain (~24GB Macs): good overall writing, ~30-50 tok/s on M-series."},
    {"id": "mlx-qwen3-30b-a3b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Qwen3 weights, verify per-repo)", "ram_gb": 19, "disk_gb": 17, "tier_min": "professional",
     "notes": "Professional/Studio default brain: 30B MoE (3B active) — near-32B writing at ~35-60 tok/s. Unloaded before the FLUX stage so it coexists with 16GB image pipeline on 32GB."},
    {"id": "mlx-qwen3-32b-4bit", "kind": "llm", "provider": "mlx", "local": True,
     "license": "Apache-2.0 (Qwen3 weights, verify per-repo)", "ram_gb": 20, "disk_gb": 18, "tier_min": "studio",
     "notes": "Studio-tier planning/research model (optional manual download; not in default tier sets)."},
    # --- LLM (remote, free only, dynamically catalogued) ---
    {"id": "openrouter-free-dynamic", "kind": "llm", "provider": "openrouter", "local": False,
     "license": "Per-model (fetched live)", "ram_gb": 0, "disk_gb": 0, "tier_min": "entry",
     "notes": "Catalogue fetched at runtime from openrouter.ai/api/v1/models; only price==0 models eligible under STRICT_FREE_MODE."},
    # --- Image ---
    {"id": "procedural-pillow", "kind": "image", "provider": "builtin", "local": True,
     "license": "MIT (builtin)", "ram_gb": 0.2, "disk_gb": 0, "tier_min": "entry",
     "notes": "Deterministic art-directed stills (gradients, shapes, typography). Guaranteed to work everywhere; used for tests/demos and as fallback."},
    {"id": "flux.2-klein-4b", "kind": "image", "provider": "diffusers", "local": True,
     "license": "Apache-2.0 (weights); 9B sibling is non-commercial — excluded by design", "ram_gb": 14, "disk_gb": 16, "tier_min": "balanced",
     "notes": "Primary quality image model IF on-device MPS smoke test passes. Repo is 23.7GB (transformer 7.75GB + Qwen text encoder 8.05GB + single-file duplicate); pipeline downloads ~16GB. Benchmark on this Mac was download-bound (see docs/BENCHMARKS.md) — not yet selected."},
    {"id": "dreamlike-photoreal-2.0", "kind": "image", "provider": "diffusers", "local": True,
     "license": "CreativeML OpenRAIL-M (SD1.5 fine-tune; use restrictions apply)", "ram_gb": 4, "disk_gb": 4, "tier_min": "entry",
     "notes": "Lightweight SD1.5 fallback while FLUX download/MPS validation completes. 512px native; upscaled in composite."},
    # --- TTS ---
    {"id": "macos-say", "kind": "tts", "provider": "builtin", "local": True,
     "license": "macOS built-in voices (system)", "ram_gb": 0.1, "disk_gb": 0, "tier_min": "entry",
     "notes": "Zero-install narration via macOS 'say'. Real voice, intelligible, not studio quality."},
    {"id": "kokoro-82m", "kind": "tts", "provider": "kokoro", "local": True,
     "license": "Apache-2.0 (model); check each voice pack licence in registry before commercial use", "ram_gb": 1, "disk_gb": 0.4, "tier_min": "entry",
     "notes": "Recommended quality TTS. Requires: pip install 'yovideo-maker[kokoro]' + espeak-ng."},
    {"id": "mock-tone-tts", "kind": "tts", "provider": "builtin", "local": True,
     "license": "MIT (builtin)", "ram_gb": 0, "disk_gb": 0, "tier_min": "entry",
     "notes": "Silent/tone wav with script-accurate durations. For tests and timing previews only — never published."},
    # --- STT ---
    {"id": "script-aligned-stt", "kind": "stt", "provider": "builtin", "local": True,
     "license": "MIT (builtin)", "ram_gb": 0, "disk_gb": 0, "tier_min": "entry",
     "notes": "Aligns subtitles to known narration text (valid when TTS input == approved script). Swap for mlx-whisper to verify arbitrary audio."},
    {"id": "mlx-whisper", "kind": "stt", "provider": "mlx", "local": True,
     "license": "MIT (Whisper weights MIT)", "ram_gb": 2, "disk_gb": 1.5, "tier_min": "entry",
     "notes": "Real verification: transcribe narration, diff vs script, catch mispronunciations/missing sentences."},
]


def list_models(kind: str | None = None) -> list[dict]:
    return [m for m in MODELS if kind is None or m["kind"] == kind]
