# YoVideo Maker

### The autonomous AI YouTube studio that lives on your Mac — free, local-first, zero mandatory cost.

**Research competitors → pick winning topics → write scripts → generate dark-comic art → narrate → edit → QC → publish. All on your own Mac. No subscriptions. No cloud required. No paid APIs, ever (enforced in code).**

![Platform](https://img.shields.io/badge/macOS-Apple_Silicon-blue) ![Cost](https://img.shields.io/badge/cost-%240_mandatory-brightgreen) ![Tests](https://img.shields.io/badge/tests-71_passing-success) ![License](https://img.shields.io/badge/license-MIT-green)

---

## Why YoVideo Maker exists

Most "AI video generators" make slideshows with robotic voices. YoVideo Maker is a **production company in an app**: it studies your niche competitors, scores ideas before spending a minute of GPU time, writes retention-structured scripts with fact-checking, generates a consistent **2D graphic-novel / dark-comic** visual style, narrates with a real local voice, verifies the narration against the script with speech recognition, edits with panel transitions, atmosphere, music and word-timed captions — then quality-gates everything before it can publish.

It runs **100% locally by default**. Optional connections (your YouTube channel, free OpenRouter models) only *add* capabilities — disconnect them and nothing breaks.

## Highlights

- **Autonomous by default, assisted when you want it** — Manual mode for full control, Auto mode that researches, produces, QC-checks and publishes/exports on a schedule. Emergency stop always works.
- **Dark-comic video engine** — beat-split panels (not held stills), panel cuts, film grain, rain/fog/embers/lightning atmosphere, generated music beds with ducking (monetization-safe, never repeats), karaoke captions in bundled Inter Bold.
- **A brain that learns** — competitor velocity/breakout detection, idea scoring calibrated by your own results, performance snapshots at 24 h / 7 d / 14 d / 30 d, controlled experiments ledger, niche lock so the AI can't wander off your topic.
- **Honest by design** — every metric labelled actual / public / imported / estimate / unknown. QC blocks bad publishes. `STRICT_FREE_MODE` makes paid-model fallback *structurally impossible* (a model whose price can't be proven zero is refused before any network call).
- **Beautiful & simple** — four surfaces (Dashboard · Create · Library · Settings), five complete design skins (Midnight default, Minimalist, Modern, Tech, Hacker), live stage progress with realistic time estimates, macOS notifications + activity feed.
- **Every Mac from M1 to M6-class** — auto-detected tier (16 / 24 / 32 / 48+ GB) installs the right models for your machine after one confirmation. Resumable downloads, benchmarked on *your* hardware before use.

## Screenshots

Four surfaces, five completely different design skins. Pick yours in Settings → Design (Midnight is the default).

| Dashboard | Create (Manual/Auto) |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Create](docs/screenshots/create.png) |
| **Library** | **Settings** |
| ![Library](docs/screenshots/library.png) | ![Settings](docs/screenshots/settings.png) |

**Same Dashboard, five skins:**

| Midnight (default) | Minimalist | Modern |
|---|---|---|
| ![Midnight](docs/screenshots/dashboard.png) | ![Minimalist](docs/screenshots/dashboard-minimalist.png) | ![Modern](docs/screenshots/dashboard-modern.png) |

| Tech | Hacker |
|---|---|
| ![Tech](docs/screenshots/dashboard-tech.png) | ![Hacker](docs/screenshots/dashboard-hacker.png) |

> Skin deep-link trick: append `?design=hacker|tech|modern|minimalist|midnight` to any URL to preview a skin instantly.

## Quick start (5 minutes to your first video)

**Requirements:** macOS on Apple Silicon · ~15–35 GB free disk (by tier) · internet for first install only.

```bash
# 1 · get the code + run the installer (detects your Mac, installs tools, downloads tier models, benchmarks, launches)
git clone https://github.com/<you>/yovideo-maker.git
cd yovideo-maker
./install.sh            # or --dry-run to preview the plan, --no-models to skip downloads
```

> No Homebrew? `install.sh` tells you exactly what to do. Intel Mac? The installer stops with a clear message (local MLX models need Apple Silicon).

```bash
# 2 · start (opens your browser at http://127.0.0.1:8765)
./start.sh
# stop anytime: Ctrl-C in that terminal, or ./stop.sh from anywhere
```

**First run:** the Setup Wizard walks you through channel → models for your Mac → brand & voice → autonomy. Every connection step is skippable — skip them all and you're still fully operational.

**Your first video (fastest path):** Dashboard → **Create → Manual** → type a topic → Produce → watch live progress with ETA → Library. CLI equivalent:

```bash
.venv/bin/studio produce --topic "The signal from Europa: a psychological mystery" \
  --niche "Psychological mystery & dark sci-fi stories" --minutes 2
```

Output: `data/videos/<id>/final.mp4` + thumbnail variants + `subs.ass` + full production provenance in `data/studio.sqlite3`.

## The four surfaces

| Surface | What you do there |
|---|---|
| **Dashboard** | Your channel at a glance: what's producing right now (stage, progress, ETA), your latest videos, what the AI studied lately, recent activity. |
| **Create** | **Manual** — topic form (length, resolution 720p–4K, captions, voice, music), live queue with script editor + per-scene image/voice regeneration. **Auto** — enable autopilot, pick frequency, emergency stop. |
| **Library** | Every video: player, QC checklist in plain language, fact-check state, chapters, thumbnail picker, downloads (MP4/subtitles), publish state with link. |
| **Settings** | Channel & brand defaults, **Design** (5 skins), Connections (YouTube, OpenRouter), and collapsed **Advanced** (research, analytics, experiments, models/benchmarks, health) plus Setup replay. |

## Mac tiers — pick yours (or let us detect it)

| Setup | Your Mac | Downloads | What you get |
|---|---|---|---|
| **Low** | 16 GB Air/Pro | ~10 GB | Compact writer brain, comic pictures, Kokoro voice. Sequential, shorter videos. |
| **Medium** | 24 GB | ~14 GB | Full writer, narration verification, comfortable speed. **Most people land here.** |
| **High** | 32 GB Pro/Max | ~23 GB | FLUX-class pictures (ink-sharp comic art, 4-step fast). |
| **Studio** | 48 GB+ | ~30 GB | Everything: FLUX + fallback engine, parallel renders, maximum quality. |

RAM decides what *fits*; your chip only affects time estimates. Every model is benchmarked on your machine after download — auto-selection uses those real numbers, never marketing claims.

## Interfaces, explained once

- **Voices** — 50+ local voices (Kokoro catalog by language/gender + macOS voices), every picker has a **▶ Preview** button. Channel default or per-video override; rate control for macOS voices.
- **Captions** — Auto (channel defaults) or Manual per video: burned-in / soft track / both / off × presets (Classic, Bold Pop, Karaoke word-highlight, Minimal, Lower-third, Cinematic letterbox), rendered in bundled Inter Bold at your output resolution. No more illegible letters.
- **Music** — 7 generated moods (Calm, Upbeat, Cinematic, Corporate, Lo-fi, Dark, Inspirational), uniquely seeded per video — generated by the app, so it's **monetization-safe with zero licence risk**. Or open **Settings → Music library**, upload your own tracks (license note recorded), and set them per channel/video. (YouTube Audio Library tracks are free *on YouTube* but can't be redistributed — download them yourself into the library if you want them.)
- **Designs** — Midnight (default), Minimalist, Modern, Tech, Hacker. Complete redesigns — fonts, corners, density, nav treatment — one click, instant.

## Optional connections (all off until you say so)

- **YouTube** *(auto-upload)* — Settings → YouTube: create a free Google Cloud Desktop OAuth client (10-min walkthrough in `docs/USER_GUIDE.md`), paste ID+secret (Keychain only), approve in browser. Chunked resumable uploads, quota tracking, real Analytics ingestion, custom thumbnails. Until connected, "publish" produces a local simulated receipt — clearly badged, never faked.
- **OpenRouter brain boost** — paste a free-tier key in Settings, pick a model from the live free catalogue (Gemma 4 31B-class included). Local MLX stays the default brain and automatic fallback. `STRICT_FREE_MODE` guarantees no paid model can ever be selected.

## Autopilot, honestly

When enabled, the scheduler runs idempotent cycles — research (competitor polling + idea generation) → production (best qualifying idea, niche-lock enforced) → QC gate → upload/export → performance snapshots. Missed cycles catch up once after sleep; failures retry with backoff and raise macOS notifications; nothing publishes without passing QC v2 (decode, black/freeze, silence, loudness, caption completeness, duplicates, fact-check). A sleeping/off Mac pauses everything safely — wake it and work resumes from checkpoints.

## Privacy & costs

- **$0 mandatory.** Local models (Apache/MIT/OFL-licensed), FFmpeg, SQLite. Optional free tiers only (OpenRouter free models, YouTube API free quota).
- **Local-first:** backend binds `127.0.0.1` only; secrets live in macOS Keychain; research uses public RSS/imports without any key; LLM/cloud calls send only the task text you configure.
- **Your data:** `data/` (videos + DB) is yours — back it up, export it, delete it. Nothing phones home.

## Troubleshooting (the short version)

| Symptom | Fix |
|---|---|
| "already running" on start | It's running — open http://127.0.0.1:8765 · restart with `./stop.sh && ./start.sh` |
| Download stuck | Re-running the wizard/installer resumes from cache · Cancel button works |
| Job paused (weak idea/quota) | Queue shows the reason plainly · "Force" in Create, or reconnect the brain in Settings |
| Disk low | Settings → Advanced → Health shows sizes · delete old renders in `data/videos/` |
| Full manual | [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) · [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) for measured numbers on an M2 Pro 32 GB |

## For developers

```bash
uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper
uv run pytest -q            # 71 tests: pipeline, gates, tiers, concurrency, installer…
cd apps/web && npm install && npm run build   # React frontend (install.sh does this for you)
```

Architecture, model licences, benchmarks and roadmap: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/MODEL_REGISTRY.md`](docs/MODEL_REGISTRY.md) · [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) · [`docs/ROADMAP.md`](docs/ROADMAP.md). Contributing rules (local-first, providers-behind-interfaces, licences recorded): [`CONTRIBUTING.md`](CONTRIBUTING.md). Security model: [`SECURITY.md`](SECURITY.md).

## Licence

Application code: **MIT** (`LICENSE`). Model weights, voices and fonts keep their own licences (registry in `docs/MODEL_REGISTRY.md`; bundled Inter is OFL-1.1). Generated music/artwork produced *by* the app is yours to monetize.

---

*YoVideo Maker — research it, write it, illustrate it, narrate it, edit it, publish it. On your Mac, for free.*
