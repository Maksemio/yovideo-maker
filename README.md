# YoVideo Maker

**The autonomous AI YouTube studio that lives on your Mac — free, local-first, zero mandatory cost.**

Research competitors → pick winning topics → write scripts → generate dark-comic art → narrate → edit → QC → publish. All locally, in one app. No subscriptions, no cloud required, no paid APIs — ever (enforced in code).

![CI](https://github.com/Maksemio/yovideo-maker/actions/workflows/ci.yml/badge.svg) ![Platform](https://img.shields.io/badge/macOS-Apple_Silicon-blue) ![Cost](https://img.shields.io/badge/cost-%240_mandatory-brightgreen) ![Tests](https://img.shields.io/badge/tests-71_passing-success) ![License](https://img.shields.io/badge/license-MIT-green)

## Screenshots — four designs, one app

Pick your frontend in Settings → Design. Midnight is the default.

<p>
  <img src="docs/screenshots/dashboard.png" width="360" alt="Midnight design — Dashboard">
  <img src="docs/screenshots/dashboard-minimalist.png" width="360" alt="Minimalist design — Dashboard">
</p>
<p>
  <img src="docs/screenshots/dashboard-tech.png" width="360" alt="Tech design — Dashboard">
  <img src="docs/screenshots/dashboard-hacker.png" width="360" alt="Hacker design — Dashboard">
</p>

## Quick start

**Requirements:** macOS on Apple Silicon (M1 or newer) · 18–38 GB free disk by tier · internet for first install only.

```bash
git clone https://github.com/Maksemio/yovideo-maker.git
cd yovideo-maker
./install.sh          # detects your Mac, installs everything, downloads tier models, benchmarks, launches
```

Then complete the Setup Wizard (channel → models for your Mac → brand & voice → autonomy — all skippable), and make your first video:

```bash
./start.sh            # http://127.0.0.1:8765 — Ctrl-C stops · ./stop.sh works from any terminal
./uninstall.sh        # remove the install when you're done (asks before touching your videos/models)
```

Manual or Auto, your choice in **Create**: type a topic (Manual) or flip on Auto and let the studio research, produce and publish/export on a schedule. Watch live stage progress with honest time estimates in the Queue. Finished videos land in **Library** (`data/videos/<id>/`).

## The four surfaces

| Surface | What's there |
|---|---|
| **Dashboard** | Your channel, what's producing now (stage + ETA), your latest videos, what the AI studied lately, activity. |
| **Create** | **Manual** — topic form (length, 720p–4K, captions, voice, music), live queue, script editor with per-scene image/voice regeneration. **Auto** — autopilot on/off, frequency, emergency stop. |
| **Library** | Every video: player, plain-language QC, thumbnail picker, downloads (MP4/subtitles), publish state with link. |
| **Settings** | Channel & defaults, Design, Connections (YouTube/OpenRouter), and collapsed Advanced (research, analytics, experiments, models, health). |

## Built for every Mac

RAM decides what fits; your chip only feeds time estimates. One tap in the wizard (auto-detected):

| Setup | Your Mac | Downloads | You get |
|---|---|---|---|
| **Low** | 16 GB Air/Pro | ~10 GB | Compact writer, comic pictures, Kokoro voice. Shorter videos. |
| **Medium** | 24 GB Air/Pro| ~14 GB | Full writer, narration verification, comfortable speed. **Most people.** |
| **High** | 32 GB Pro/Max | ~23 GB | FLUX-class ink-sharp comic art (4-step). |
| **Studio** | 48 GB+ MAX| ~30 GB | Everything, parallel renders, maximum quality. |

Every model is benchmarked on *your* hardware after download; the system auto-selects from those real numbers.

## Videos that don't look like slideshows

Factory style is **2D graphic novel / dark comic** (bold ink, teal/amber palette, halftone) with **psychological mystery & dark sci-fi** as default topics — change the style bible anytime in Settings. Motion is full-frame panel work (no crop-zoom): panel cuts, film grain, rain/fog/embers/lightning atmosphere, beat-split panels (~8 s), word-timed karaoke captions in bundled Inter Bold, generated music beds with ducking, chapter stings, loudness-normalized to −14 LUFS. QC v2 hard-gates publishing: decode, black/freeze, silence, loudness, caption completeness, duplicates, fact-check.

- **Voices** — 50+ local voices (Kokoro catalog by language + macOS voices), every picker has a ▶ Preview.
- **Captions** — Auto (channel defaults) or Manual per video: burned-in / soft / both / off × 6 presets, size/position control.
- **Music** — 7 generated moods (never repeats per video; monetization-safe) **or your own tracks**: Settings → Music library upload with licence notes + provenance. YouTube Audio Library files are free *on YouTube* — download them yourself into the library; we can't bundle them.

## Connections are optional accelerators

- **YouTube** — Settings → paste your free Google Desktop OAuth client (10-min walkthrough in [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)), approve in browser. Chunked resumable uploads, custom thumbnails, quota counters, real Analytics. Until connected: local simulator receipts, clearly badged — never faked.
- **OpenRouter brain boost** — paste a free-tier key, pick a model from the live free catalogue (Gemma-class included). Local MLX stays the default brain + fallback. `STRICT_FREE_MODE` (on by default) refuses any model whose price isn't provably zero.

## Privacy & costs

- **$0 mandatory.** Local open-licence models, FFmpeg, SQLite. Optional free tiers only.
- **Local-first:** binds `127.0.0.1` only; secrets in macOS Keychain; your data lives in `data/` (back it up, export it, delete it).
- **Honest by design:** metrics labelled actual/public/imported/estimate/unknown; idea scores are priors, not view predictions; a sleeping Mac pauses safely and resumes from checkpoints.

## Troubleshooting (short version)

| Symptom | Fix |
|---|---|
| "already running" on start | It's running — open the URL · restart with `./stop.sh && ./start.sh` |
| Port busy, app not responding | A suspended (Ctrl-Z) server — `start.sh` now offers to clear it |
| Job paused | Queue shows the plain reason · Force in Create, or reconnect the brain in Settings |
| Download slow/stuck | Re-running the wizard/installer resumes from cache |
| Full manual | [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) · measured numbers in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) |

## Developers

```bash
uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper
uv run pytest -q                       # 71 tests
cd apps/web && npm install && npm run build   # React frontend (install.sh does this)
```

Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · Model licences: [`docs/MODEL_REGISTRY.md`](docs/MODEL_REGISTRY.md) · Roadmap: [`docs/ROADMAP.md`](docs/ROADMAP.md) · Publishing releases: [`docs/PUBLISHING.md`](docs/PUBLISHING.md). Rules: local-first, providers behind interfaces, licences recorded — see [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

## Licence

Application code: **MIT** ([`LICENSE`](LICENSE)). Models, voices and fonts keep their own licences (see [`docs/MODEL_REGISTRY.md`](docs/MODEL_REGISTRY.md); bundled Inter is OFL-1.1). Music/artwork *generated by the app* is yours to monetize.

---

*YoVideo Maker — research it, write it, illustrate it, narrate it, edit it, publish it. On your Mac, for free.*
