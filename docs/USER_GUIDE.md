# User Guide — Autonomous YouTube Studio

Everything runs **on your Mac**. Connections (YouTube, OpenRouter) are optional
accelerators — with none of them connected, the studio still researches
(RSS/import), writes, illustrates, narrates, renders and exports videos.

## Start / stop

```bash
# install once (needs uv + ffmpeg: brew install ffmpeg)
uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper
brew install espeak-ng        # Kokoro voice text processing

# benchmark YOUR Mac (drives which models auto-select)
.venv/bin/studio benchmark

# start (foreground — keep the terminal open, Ctrl-C stops it)
.venv/bin/studio serve        # http://127.0.0.1:8765

# or in the background, and stop it later
nohup .venv/bin/studio serve > studio.log 2>&1 &
pkill -f "studio serve"       # stop
```

First run: open the **Setup Wizard** (Overview banner). All steps skippable.
Set channel/niche/brand/voice, autonomy, publishing toggles — done in ~2 minutes.

## Everyday use

**Manual (AI Studio):** type a topic → Produce. Watch the **Queue**; edit any
scene's script or regenerate an image there. Finished video + thumbnail +
chapters land in **Library** (`data/videos/<id>/`).

**Researched (Research tab):** add competitor channels (URL or RSS — no key
needed), poll feeds, generate a deep research report for a topic, queue ideas.
Import CSVs (YouTube Studio exports) under Research → Import for private analytics.

**Autopilot (Autopilot tab):** enable the scheduler, set cycles
(research/production/snapshots), let it run. It picks the best queued idea,
produces it, QCs it, then uploads (if connected + Auto-upload on) or exports
locally. **Emergency stop** is one click and always works.

## Feature toggles (Autopilot / Settings)

| Toggle | Effect |
|---|---|
| `STRICT_FREE_MODE` | Only proven-free/local models. Paid fallback is impossible. **Leave on.** |
| Research tier | Auto / API / RSS+import / heuristic-only |
| Brain boost | Local MLX brain, or cloud-first free models (needs OpenRouter key env) |
| Auto-upload | Upload after QC when YouTube connected; off = export-only |
| Visibility | private / unlisted / public for uploads |
| Autopilot scheduler | Scheduled study/produce/snapshot cycles |

## Connecting YouTube later (optional, ~10 min)

1. Google Cloud Console → create project → enable **YouTube Data API v3** + **YouTube Analytics API**.
2. OAuth consent screen (External; add yourself as test user) → **Desktop app** client → copy Client ID + Secret.
3. Settings → YouTube: paste both → *Get consent URL* → approve → paste the `code=` from the redirect → *Finish connecting*. Secret lands in your macOS Keychain.

Until then: publishing uses the built-in **simulator** (same codepath, local receipt) and files export to `data/videos/`.

## OpenRouter brain boost (optional)

Set `STUDIO_OPENROUTER_KEY` in your shell env. Free models (e.g. Gemma 4 31B
free) are fetched live and used for planning/script/prompt jobs per the Brain
toggle; MLX remains the offline fallback. No key = no change.

## Where things live

| What | Where |
|---|---|
| Videos, thumbnails, receipts | `data/videos/<id>/` |
| Database (channels, jobs, research, experiments) | `data/studio.sqlite3` (back up this file + `data/videos/`) |
| Downloaded models | `~/.cache/huggingface/` |
| Tokens | macOS Keychain (service `autonomous-youtube-studio`) |

## Troubleshooting

- **Job stuck / failed:** Queue → Retry/resume. Work is checkpointed; nothing restarts from zero.
- **"ffmpeg not found":** `brew install ffmpeg`, restart.
- **Model download slow:** downloads resume from cache — just re-run `studio benchmark`.
- **Low disk:** `data/` + HF cache sizes are in System Health; delete old videos freely (DB keeps provenance).
- **Quota exhausted (API/OpenRouter free):** the studio falls back to local providers automatically and logs it.
- **Mac sleeps:** scheduled cycles catch up on wake, exactly once. Nothing runs while asleep/off — by design.
- **Reset everything:** stop server, delete `data/` (videos + DB) — models in HF cache stay for reuse.

## Honest limits

- Idea scores rank production choices; they are not view predictions.
- Competitor metrics without API are titles/dates/patterns (RSS) or your imports — view precision needs the API tier.
- FLUX.2-klein (~16 GB pipeline files) auto-promotes once its benchmark passes; until then Dreamlike SD1.5 is the image engine.
- Unverified Google OAuth apps face YouTube upload caps — check current limits in Google Cloud when you connect.
