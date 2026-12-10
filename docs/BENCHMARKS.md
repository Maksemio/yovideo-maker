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
| FLUX.2-klein-4B | ⚠️ not yet benchmarked | Repo is 23.7 GB (transformer 7.75 GB + Qwen3 text encoder 8.05 GB + vae + single-file duplicate); pipeline files ≈16 GB. Two download attempts (30 + 60 min) were download-bound on this connection and never reached generation. MPS speed/memory still unmeasured — resume with `studio benchmark --kind image` (HF cache has partial files) or `STUDIO_IMAGE_MODEL=black-forest-labs/FLUX.2-klein-4B studio benchmark --kind image` |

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
  + Whisper [1.0 ×4], QC 100. Sample image: `data/benchmarks/image_smoke.png`.
