# Changelog

All notable changes are documented here. Format follows [Keep a Changelog](https://keepachangelog.com/).

## [0.1.0] — 2026-12-11

First public release of **YoVideo Maker** — a free, local-first autonomous AI
YouTube studio for Apple Silicon.

### Added
- Complete local production pipeline: hardware profiler + 4-tier model matrix
  (Entry/Balanced/Professional/Studio), durable checkpointed job queue,
  provider layer (MLX LLM, Kokoro TTS, FLUX/Dreamlike images, Whisper
  verification, OpenRouter free-model dynamic catalogue) with
  `STRICT_FREE_MODE`.
- Dark-comic craft engine: beat-split panels, full-frame atmosphere motion
  (grain/rain/fog/embers/flicker, panel transitions — no crop-zoom),
  word-timed captions in bundled Inter Bold (6 presets, burned/soft modes),
  generated music beds (7 moods, per-video seeds) + importable music library
  with provenance, comic thumbnail studio, QC v2 publish gates.
- Tiered deep research (heuristic → competitor RSS/import → YouTube API),
  idea scoring/queue, niche discovery, own-channel auto-study with
  performance snapshots and an experiments ledger.
- Optional publishing operator: local simulator (default) + YouTube OAuth
  (loopback callback, Keychain tokens), chunked resumable uploads, quota
  counters, Analytics ingestion, auto-upload/visibility toggles.
- Autopilot scheduler (idempotent cycles, emergency stop, niche lock) and
  macOS notifications + in-app activity feed.
- Frontend: four surfaces (Dashboard / Create Auto+Manual / Library /
  Settings) in React + TypeScript, live stage progress with calibrated
  time estimates, 5 design skins (Midnight default, Minimalist, Modern,
  Tech, Hacker), first-run setup wizard with per-tier model downloads.
- One-command installer (`./install.sh`), resumable benchmarking downloads,
  and `./start.sh` / `./stop.sh` daily drivers.

[0.1.0]: https://github.com/Maksemio/yovideo-maker/releases/tag/v0.1.0
