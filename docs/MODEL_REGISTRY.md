# Model & Licence Registry

Application code is MIT (`LICENSE`). Everything below is a model, voice, font, or
asset with **its own licence** — `studio/registry.py` + `studio/tiers.py` are the
machine-readable sources of truth. A free *download* does not automatically mean
commercial use is permitted; the licence column is what we verified at integration
time (re-verify per-repo before redistributing weights).

| Model / voice | Kind | Provider | Licence | Tier | Status |
|---|---|---|---|---|---|
| Built-in template writer | LLM | builtin | MIT (ours) | all | ✅ offline fallback |
| Qwen3-4B-4bit (MLX) | LLM | mlx | Apache-2.0 (Qwen3 weights) | Entry | ✅ tier download |
| Qwen3-8B-4bit (MLX) | LLM | mlx | Apache-2.0 (Qwen3 weights) | Balanced+ | ✅ tier download |
| OpenRouter free catalogue | LLM | openrouter | Per-model, fetched live | optional | ✅ only provably-free (`:free`, price = 0) models eligible |
| Procedural stills | Image | builtin | MIT (ours) | all | ✅ guaranteed fallback |
| Dreamlike Photoreal 2.0 (SD1.5 fine-tune) | Image | diffusers | **CreativeML OpenRAIL-M** (use restrictions apply — see registry) | Entry/Balanced interim | ✅ benchmarked; being superseded by FLUX |
| FLUX.2-klein-4B | Image | diffusers | **Apache-2.0** (weights; incl. Qwen3 text encoder) — the 9B sibling is non-commercial and excluded by design | Professional/Studio | ✅ benchmarked on M2 Pro (72 s/img incl. load, 16.1 GB MPS) |
| RealESRGAN x4plus | Upscaler | realesrgan (optional) | BSD-3-Clause (code + weights per upstream) | optional | Gated; Lanczos fallback always available |
| macOS `say` voices | TTS | builtin | macOS system voices | all (macOS) | ✅ zero-install fallback |
| Kokoro-82M + voices | TTS | kokoro | Apache-2.0 (model + voices per upstream repo) | all | ✅ default quality voice |
| Mock tone TTS | TTS | builtin | MIT (ours) | — | Tests/timing only — never publishable |
| Script-aligned STT | STT | builtin | MIT (ours) | Entry | ✅ known-text alignment |
| mlx-whisper (large-v3-turbo) | STT | mlx | MIT (Whisper weights MIT) | Balanced+ | ✅ narration verification |

Bundled assets:
- **Inter Bold** (`studio/assets/fonts/Inter-Bold.ttf`) — SIL Open Font License 1.1, full text in `studio/assets/fonts/OFL.txt`.
- **Generated music/SFX** — synthesized by the app's own engine (`studio/render.py`); original work, no third-party samples.
- **User-imported music** — recorded with a per-track licence note (`data/music/*.license.json`); licence responsibility is the user's.

Sources checked at integration: ml-explore/mlx (MIT), black-forest-labs/FLUX.2-klein-4B (Apache-2.0),
hexgrad/Kokoro-82M (Apache-2.0), dreamlike-art/dreamlike-photoreal-2.0 (CreativeML OpenRAIL-M),
xinntao/Real-ESRGAN (BSD-3-Clause), rsms/inter (OFL-1.1), openrouter.ai live catalogue (dynamic).
Remotion is deliberately **not** a dependency: its Automator licence carries per-render/monthly costs
incompatible with this project's zero-mandatory-cost rule.
