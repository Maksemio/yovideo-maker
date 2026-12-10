# Model & Licence Registry

Application code is MIT. Everything below is a *downloadable model/asset* with its
own licence — `studio/registry.py` is the machine-readable source of truth.
**A free download does not imply commercial use is permitted.** Verify per-repo
before shipping a public release.

| Model / voice | Kind | Provider | Licence (verify per repo) | RAM | Status in this build |
|---|---|---|---|---|---|
| Built-in template writer | LLM | builtin | MIT (ours) | 0 | ✅ default, offline |
| Qwen3 4B/8B/32B 4-bit (MLX) | LLM | mlx | Apache-2.0 (Qwen3 weights) | 3.5–20 GB | Optional extra `[mlx]` |
| OpenRouter free catalogue | LLM | openrouter | Per-model, fetched live | 0 | ✅ live fetch; free-only enforced |
| Procedural stills | Image | builtin | MIT (ours) | 0.2 GB | ✅ default fallback |
| FLUX.2-klein-4B | Image | diffusers | Apache-2.0; **9B sibling non-commercial — excluded** | ~14 GB | Optional extra `[diffusers]`; needs MPS benchmark |
| macOS `say` voices | TTS | builtin | macOS system voices | 0.1 GB | ✅ default on macOS |
| Kokoro-82M | TTS | kokoro | Apache-2.0 (model); **check each voice pack** | ~1 GB | Optional extra `[kokoro]` + espeak-ng |
| Mock tone TTS | TTS | builtin | MIT (ours) | 0 | Tests/timing only — never publish |
| Script-aligned STT | STT | builtin | MIT (ours) | 0 | ✅ default (known-text alignment) |
| mlx-whisper | STT | mlx | MIT | ~2 GB | Provider stub; swap-in for verification |

Sources checked during planning (Dec 2026): ml-explore/mlx (MIT),
black-forest-labs/FLUX.2-klein-4B (Apache-2.0), hexgrad/kokoro (Apache-2.0),
openrouter.ai/models?max_price=0 (dynamic catalogue), remotion.dev/license
(free ≤3 people; Automators $0.01/render, $100/mo min — hence not a dependency).
