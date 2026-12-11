# On-device benchmarks — Apple M2 Pro, 32 GB unified memory (this Mac)

Measured with `studio benchmark` (each model in an isolated subprocess).
Stored in the `model_benchmarks` table; provider auto-selection reads them
(`providers._bench_ok`). Re-run any time: `studio benchmark [--kind llm|image|tts|whisper]`.

| Model | Result | Measured |
|---|---|---|
| Qwen3-8B-4bit (MLX) | ✅ selected (LLM) | load (warm cache) 3.0 s · 128 tokens in 1.3 s · RSS 5.1 GB · clean non-thinking output after `enable_thinking=False` + `<think>` stripping |
| Kokoro-82M | ✅ selected (TTS) | first call 16.2 s incl. pipeline/spaCy load; warm-process 7.3 s for 3.85 s audio (single sentence incl. in-process load) · RSS 1.6 GB. Per-scene generation in a long-lived process is faster (pipeline cached) |
| mlx-whisper | ✅ selected (STT verify) | 135 s first run incl. model download; transcript overlap 1.0 on the probe sentence · production passes transcribe the joined narration once with word timestamps |
| dreamlike-photoreal-2.0 (SD1.5) | ✅ selected (image, interim) | 53.0 s/image @1024×576 incl. load (25 steps ≈ 46 s, 1.8 s/step MPS) · MPS allocated 2.15 GB |
| FLUX.2-klein-4B | ✅ selected (Professional/Studio) | 72.2 s/image @1024×576 incl. pipe load (4-step distilled, warm subsequent images faster) · MPS allocated 16.08 GB · RSS 12.0 GB. Repo 23.7 GB, pipeline files ≈16 GB — download via wizard/installer, resumable. Sample: `data/benchmarks/image_smoke.png` |

## Bugs this spike caught (already fixed + tested)

1. **Forced pipeline class** — `DiffusersImageProvider` always used `Flux2KleinPipeline`;
   now `DiffusionPipeline.from_pretrained` auto-dispatches by repo config.
2. **Whisper word assignment** — mlx-whisper returns no word timestamps by default, so all
   heard words landed in scene 0 (overlaps 0.0). Now requests `word_timestamps=True` and
   falls back to proportional assignment (`assign_heard`). Re-verified: overlaps 0.95–1.0.
3. **Qwen3 `<think>` leakage** — stripped in JSON parsing; generation prompt disables thinking.
4. **Per-scene model reloads** — MLX LLM, Kokoro pipeline, and the diffusion pipe are now
   cached singletons per process.

## End-to-end proof (auto-selected providers, this Mac)

- *“How gravity works explained for beginners”* (2 min target): MLX script (7 scenes),
  Kokoro voice, Whisper overlaps [1.0, 0.95, 1.0, 1.0, 1.0, 1.0, 1.0], fact-check clean, QC 100.
- *“Why the sky is blue explained for beginners”* (1 min): MLX + Dreamlike images + Kokoro
  + Whisper [1.0 ×4], QC 100. Sample image: `data/benchmarks/image_smoke.png` (local file, not in repo).

## Optimization stack v2 (measured)

- **Encoder A/B** (10 s 720p zoompan clip, M2 Pro): libx264 veryfast CRF18 **0.58 s / 577 KB** vs
  h264_videotoolbox **1.01 s / 1843 KB** (8 Mbps). Filter-bound, not encoder-bound → default is
  libx264; VideoToolbox opt-in via `STUDIO_ENCODER=videotoolbox`.
- **Timed production** (*“How vaccines work…”*, 5-min target, 18 scenes, actual narration 118.6 s):
  **16m32s wall** total — images stage 888 s (≈49 s/scene Dreamlike), render+QC to 990 s.
  QC v2: 12/12 checks pass (decode, black, silence, loudness, caption completeness,
  no duplicates, real narration). Whisper overlaps 0.92–1.0. Simulator publish recorded.
  Projection: a true 20-min narration (~55 scenes) ≈ 45 min images + ~15 min rest ≈ **~75 min**,
  far inside the 6-hour budget — before FLUX (4-step) replaces Dreamlike.
- **Prompt batching**: one LLM call prompts all scenes (was: 1 call + model reload per scene).
- **Render**: video-only segments (single AAC encode), parallel workers, segment resume,
  word-timed caption overlays, size-aware motion filter (no wasteful 2× pre-scale).
