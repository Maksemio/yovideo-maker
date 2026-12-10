# YoVideo Maker

**Autonomous YouTube Studio** — a free, local-first AI YouTube production studio for Apple Silicon.

A **free, local-first** AI YouTube production studio for Apple Silicon. It runs the
whole cycle on your Mac — research scoring → script → storyboard → visuals →
narration → subtitles → render → QC → thumbnail/metadata — with **zero mandatory
operating cost** and a `STRICT_FREE_MODE` that makes paid-model fallback impossible.

> Status: **complete local system (ready to use, ready for GitHub)**. With zero
> connections it researches (RSS/import tiers), writes (local MLX brain),
> illustrates, narrates (Kokoro), verifies narration (Whisper), renders
> (FFmpeg), QCs, and exports — tested end-to-end. Optional layers slot in via
> toggles: OpenRouter free-model brain boost, YouTube auto-upload (OAuth,
> Keychain; simulator until you connect), FLUX images (auto-promotes when its
> benchmark passes), Tauri desktop wrapper. Full guide: `docs/USER_GUIDE.md`.
> Benchmarks on the dev M2 Pro: `docs/BENCHMARKS.md`.

## Quick start (this Mac: Apple M2 Pro, 32 GB, macOS)

```bash
uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper
brew install ffmpeg espeak-ng
.venv/bin/studio benchmark    # measure YOUR Mac -> drives auto-selection
./start.sh                    # http://127.0.0.1:8765  (Ctrl-C stops; ./stop.sh for background)
```

Then open the **Setup Wizard** once (all connection steps skippable), or produce from the CLI:

```bash
.venv/bin/studio produce --topic "How gravity works explained for beginners" \
  --niche "science explained" --minutes 10
```

Output lands in `data/videos/<id>/` (`final.mp4`, `thumbnail.png`, scene assets,
`subs.ass`), with full provenance in `data/studio.sqlite3`.

## What works today

- **Hardware profiler** — chip/RAM/disk/ffmpeg detection → entry/balanced/studio tier.
- **Durable job queue** — SQLite-backed, checkpointed per stage; kill/sleep/restore
  resumes instead of restarting. One channel object from day 1; schema is
  multi-channel ready with enforced isolation.
- **Provider layer** — LLM / image / TTS / STT behind interfaces + model registry
  with licences. `STRICT_FREE_MODE` (default ON): any model whose price cannot be
  *proven* zero is refused before any network call. There is no paid fallback path.
- **Research gate** — explainable idea scoring (relevance, search-intent proxy,
  evergreen, competition risk, difficulty). Weak ideas pause instead of burning hours.
- **Production pipeline** — script → storyboard → procedural stills (or Diffusers
  when installed) → narration (macOS `say`, or Kokoro when installed) → burned-in
  Pillow subtitles + ASS soft track → FFmpeg Ken Burns/pan composite → loudness
  normalisation (−14 LUFS) → QC (duration/audio/resolution/scenes) → thumbnail,
  title options, description with chapters.
- **Web dashboard** — Overview, AI Studio, Production Queue, Library (with playable
  previews), Models & Hardware (incl. live OpenRouter free catalogue), Settings.
- **Research engine (tiered)** — Tier 0 heuristic; Tier 1 competitor RSS polling + CSV import (no key); Tier 2 YouTube API when connected. Deep reports, topic clusters, niche discovery, idea queue — provenance-labelled, never dressed-up estimates.
- **Brain routing** — local MLX default; OpenRouter free models (live catalogue, e.g. Gemma 4 31B free) boost planning/script/prompt-engineering when a key is set, with automatic local fallback.
- **Publishing operator (optional)** — simulator by default (identical codepath, local receipts); real YouTube OAuth + resumable upload when *you* connect a Desktop client (tokens in Keychain). Auto-upload + Visibility toggles; QC failure can never publish.
- **Autopilot + learning** — idempotent scheduler (research/production/snapshots), emergency stop, niche lock, performance snapshots, baselines, experiment ledger.
- **Frontend ALL** — Setup Wizard, AI Studio (script/scene editors), Research, Autopilot feature toggles, Queue, Library, Analytics (auto-study), Strategy & Learning, Models & Hardware (benchmarks), System Health, Settings (5 themes). Responsive.
- **Frontend (React)** — React 19 + TypeScript app (`apps/web`, built by `install.sh`): Setup Wizard with per-tier model downloads, AI Studio with resolution selector (720p–4K), Queue with script/scene editors, Research, Autopilot toggles, Library with QC detail, Analytics charts, Strategy & Learning, Models & Hardware with benchmarks, System Health, Settings (light/dark themes). Live job updates via SSE. Vanilla UI remains as fallback if Node is unavailable.
- **Craft v2** — word-timed captions (no truncation), real transitions, generated music bed with ducking, chapter stings, thumbnail studio (3 variants from scene stills), QC v2 gating (decode/black/silence/loudness/captions/duplicates block publishing).
- **Tests** — 46 tests incl. end-to-end render, STRICT_FREE_MODE guardrails, RSS/CSV tiers, publish gates, scheduler, concurrency stress, installer tiers:
  `.venv/bin/python -m pytest -q`

Verified on the dev machine: `How gravity works…` → 28.6 s, 1280×720, H.264 + AAC +
mov_text subtitles, QC 100/100. (Full transcript of runs in the project log/docs.)

## Using the real AI providers

Providers are **auto-selected from on-device benchmarks** (env defaults to `auto`):

```bash
uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper
brew install espeak-ng            # Kokoro G2P
.venv/bin/studio benchmark        # measure YOUR Mac -> drives auto-selection
.venv/bin/studio produce --topic "…" --niche "…" --minutes 10
```

Measured on the dev M2 Pro (32 GB): MLX 128 tokens/1.3 s · Kokoro warm ·
Whisper verification · Dreamlike 53 s/image. FLUX.2-klein-4B pending (16 GB
download). Details: `docs/BENCHMARKS.md`. Explicit overrides still exist
(`STUDIO_LLM_PROVIDER=mlx|openrouter|template`, `STUDIO_TTS_PROVIDER=kokoro|say|mock`,
`STUDIO_IMAGE_PROVIDER=diffusers|procedural`, `STUDIO_IMAGE_MODEL=<hf repo>`,
`STUDIO_VERIFY_STT=mlx-whisper|auto|off`, `STUDIO_OPENROUTER_KEY=…`).
Without extras installed the built-in providers still produce a complete video.

## Configuration

Env vars: `STUDIO_DATA_DIR` (default `./data`), `STUDIO_HOST`/`STUDIO_PORT`
(default `127.0.0.1:8765`), `STUDIO_API_TOKEN` (if set, write API calls need
header `X-Studio-Token`), `STUDIO_LLM_PROVIDER` (`template|openrouter|mlx`),
`STUDIO_TTS_PROVIDER` (`auto|say|kokoro|mock`), `STUDIO_IMAGE_PROVIDER`
(`procedural|diffusers`). Secrets belong in env/Keychain at packaging time —
never commit them (see `.gitignore`).

## Project layout

```
studio/            Python backend (hardware, db, providers, research, pipeline, render, server, cli)
studio/static/     Web dashboard (served at /)
tests/             pytest suite
docs/              ARCHITECTURE · MODEL_REGISTRY · ROADMAP
apps/desktop/      Tauri 2 shell scaffold (packaging step — see its README)
data/              local DB + rendered videos (gitignored)
```

## Licence

Application code: MIT (`LICENSE`). Model weights, voices and assets keep their
own licences — the registry in `docs/MODEL_REGISTRY.md` records each one.
Rendering uses an LGPL FFmpeg build; no Remotion dependency (its Automator
licence carries a per-render/runtime cost incompatible with this project's
zero-mandatory-cost rule).

## Honest limitations (by design, tracked on the roadmap)

- Script quality with the built-in template writer is structural, not editorial —
  install MLX/OpenRouter for real writing.
- Idea scores are phrasing/niche heuristics, **not** view predictions; the YouTube
  Data API research provider (competitor observation) is Phase 3 polish.
- Publishing is manual/private-export only in this build; OAuth upload is next.
- A sleeping/off Mac schedules nothing — jobs resume on wake by design.
