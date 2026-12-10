# Changelog

## [Unreleased]

### Added
- Full local production system: hardware profiler, durable checkpointed job
  queue, provider layer (MLX LLM, Kokoro TTS, Dreamlike/FLUX image slot,
  mlx-whisper verification, OpenRouter free-model dynamic catalogue) with
  `STRICT_FREE_MODE`.
- Deep-research tiers: heuristic → RSS/import (no key) → API; competitor
  store, topic clusters, niche discovery, own-channel auto-study.
- Publishing operator: simulator (default, local) + YouTube OAuth/resumable
  upload (optional, toggle-gated, Keychain tokens).
- Autopilot scheduler (idempotent cycles), learning snapshots, experiments.
- Complete web frontend: setup wizard, AI Studio with script/scene editors,
  Research, Autopilot feature toggles, Analytics, Strategy, Models &
  Hardware with on-device benchmarks, System Health, Settings with 5 themes.
- On-device benchmark harness (`studio benchmark`) driving provider
  auto-selection.
