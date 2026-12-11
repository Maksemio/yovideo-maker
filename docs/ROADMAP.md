# Roadmap (from the full blueprint, Deliverables A–O)

## Done in this build
- [x] Phase 1 foundation: repo, hardware profiler, FastAPI sidecar, SQLite +
      durable checkpointed job queue, model registry, web dashboard shell
- [x] Phase 2 partial: provider abstraction, OpenRouter live free catalogue +
      STRICT_FREE_MODE router, MLX/Kokoro/Diffusers gated providers
- [x] Phase 4 partial: explainable idea scoring + research gate, template
      script/storyboard, chapters/metadata generation
- [x] Phase 5 partial: procedural + Diffusers image providers, macOS/Kokoro/mock
      TTS, subtitle burn-in + ASS, FFmpeg compositor, QC gates, thumbnails
- [x] Phase 6 partial: manual Studio workflow in the web UI (produce → queue → library)

## Next
- [x] **Stage 1 benchmark spike** — MLX Qwen3-8B, Kokoro-82M, mlx-whisper and
      Dreamlike SD1.5 measured on this M2 Pro (docs/BENCHMARKS.md); results drive
      auto-selection. FLUX.2-klein-4B download (~16 GB pipeline files) did not
      finish in two attempts — MPS generation still unmeasured.
- [x] **Stage 2 real providers wired** — LLM JSON scripts w/ fact-check+repair,
      cached diffusion pipe (auto-dispatch by config), Kokoro cached pipeline,
      one-pass Whisper verification w/ word timestamps. Demo videos produced
      end-to-end with auto-selected providers, QC 100.
- [x] **Stage 3 wizard + complete frontend** — 12-step setup wizard (all
      connections skippable), all workspaces incl. Research/Autopilot/Analytics/
      Strategy/Health, 5 themes, script + scene editors, feature toggles.
- [x] **Stage 4 publishing (optional layer)** — OAuth loopback + Keychain tokens
      + resumable upload code-complete; simulator provider is the default until
      the user connects their own Google Desktop client (live test is user-gated).
- [x] **Stage 5 autopilot** — idempotent scheduler (research/production/
      snapshots), emergency stop, niche lock in spec + idea gates, catch-up.
- [x] **Stage 6 learning + GitHub-ready** — snapshots/baselines/experiments,
      user guide, CI, security/contributing docs, start/stop scripts.
- [x] **Craft v2** — word-timed captions, transitions, music bed + ducking,
      thumbnail variants, QC v2 gating (black/silence/loudness/captions/dupes).
- [x] **Optimization stack** — LLM singleton + batched prompts, VideoToolbox
      A/B (libx264 measured faster → default), video-only parallel resumable
      segments, small-gen→upscale ladder, source-aware motion filter.
- [x] **Intelligence closure** — competitor velocity/breakout math, published_at
      snapshots, niche-lock enforcement, fact-check publishing gate,
      autopilot retry semantics.
- [x] **React frontend rebuild** — apps/web (Vite+React+TS, Lucide, SSE),
      all workspaces, wizard with tier downloads, resolution selector.
- [x] **Deep-review fixes (persona audits)** — wizard state persistence,
      brand/voice/resolution wiring, per-scene progress + ETA + stage history,
      activity feed + macOS notifications, publish dedup + idempotent queue,
      recovery dispatcher, cancellation, duration gate, quota pause.
- [x] **Subtitles/music/voice v2** — bundled Inter Bold, pixel wrap, caption
      modes/presets (auto+manual), voice wiring + preview, music variety
      engine (7 moods, per-video seeds) + import library w/ provenance.
- [x] **Connections simplified** — OpenRouter paste-key + model picker
      (Keychain), YouTube loopback callback route, disconnects.
- [x] **Themes/layouts** — 5 design skins (Midnight default), layout axis removed (Sidebar/Topbar/Focus).
- [x] **Tiers v2 + installer hardening** — Entry/Balanced/Professional/Studio
      (≤16/24/32/48+ GB) single-source; persisted downloads w/ bench-check.
- [x] **Frontend simplification** — 4 surfaces (Dashboard/Create/Library/
      Settings), wizard first-run only (+ Settings replay), 5 design skins
      (Midnight default), Advanced hidden in Settings, live progress/ETA.
- [x] **Dark-comic video overhaul** — slow zoom deleted; full-frame panel/
      atmosphere motion, beat splitting, comic style factory defaults
      (psychological mystery & dark sci-fi), fiction-aware fact-check.
- [ ] GitHub publication — prep complete (`docs/PUBLISHING.md`); publish when ready (`gh auth login` → create `yovideo-maker` public → CI → tag).
- [x] FLUX.2-klein-4B benchmark completion (72.2s/img incl. load on M2 Pro; selected for Professional/Studio)
- [x] Tauri scaffold removed from repo (web app is the product form; desktop wrapper deferred)
- [ ] Live YouTube upload verification (needs user's Google credentials)

## Explicitly not now
- AI video generation (stills + 2.5D motion is the quality/cost sweet spot)
- Voice cloning (requires recorded authorisation workflow first)
- Web scraping of any kind; vidIQ has no assumed public API (manual/provider slot)
