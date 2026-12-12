# User Guide — YoVideo Maker

Everything runs **on your Mac**. Connections (YouTube, OpenRouter) are optional
accelerators — with none of them connected, the studio still researches
(RSS/import), writes, illustrates, narrates, renders and exports videos.

The app has four places: **Dashboard** (your channel, what's producing now,
your videos, what the AI studied), **Create** (Manual — you drive; Auto — the
studio runs itself), **Library** (your videos, QC detail, publish/download),
**Settings** (channel, design, connections — plus an Advanced section with
research/models/health for when you want to dig). The setup wizard only
appears on first run; reopen it anytime from Settings → Setup.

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

**Watching progress:** the Queue shows the live stage stepper, per-stage
progress (scenes done/total), elapsed time and estimated time remaining.
Scene thumbnails appear in the script editor as they're generated. Jobs are
checkpointed — closing the laptop pauses safely and resumes where it left off.
**Activity feed** (Overview) + macOS notifications tell you when videos
finish, publish, or need attention.

**Manual (AI Studio):** type a topic → Produce. Watch the **Queue**; edit any
scene's script or regenerate any scene image there. Finished video + thumbnail +
chapters land in **Library** (`data/videos/<id>/`).

**Researched (Research tab):** add competitor channels (URL or RSS — no key
needed), poll feeds, generate a deep research report for a topic, queue ideas.
Import CSVs (YouTube Studio exports) under Research → Import for private analytics.

**Autopilot (Create → Auto):** ONE master switch + ONE schedule ("Full auto
cycle": research → make → review). Turning Autopilot ON enables the cycle
schedule too — they're always kept in sync. Every cycle always attempts a
video (best competitor topic, or a niche topic when no competitors are
configured). It QCs the video, then uploads (if YouTube connected +
Auto-upload on) or exports locally — simulator receipts are labelled
"SIMULATED — not on YouTube", never passed off as uploads. **Emergency stop**
is one click and turns both switches off.

**Background service (recommended):** schedules only fire while the server
process is alive. `./service.sh install` registers a macOS launchd agent
(starts at login, auto-restarts, survives terminal close). `./service.sh
status` shows service + scheduler heartbeat. Settings → "Background service"
shows the same state in the UI. `./stop.sh` unloads the service too;
`./service.sh uninstall` removes it permanently.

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

Settings → OpenRouter: paste your key (stored in Keychain), pick a free model
from the live catalogue (e.g. Gemma 4 31B free), done. No env vars, no files.
Local MLX remains the default brain and automatic fallback; the Brain toggle
in Autopilot decides cloud-first vs local-first.

## Make it yours (designs, captions, voice, music)

- **Designs:** Settings → Design — five complete frontends (Midnight default,
  Minimalist, Modern, Tech, Hacker), not just color swaps. One click applies.
- **Captions:** Auto (channel defaults) or Manual per video (Create form):
  mode (burned-in / soft track / both / off), style presets (Classic, Bold
  Pop with word highlight, Minimal outline, Lower-third). Fonts are bundled
  Inter Bold — captions are word-timed from speech recognition.
- **Voice:** pick in Wizard/Settings/Create (Kokoro voices or macOS voices);
  preview any voice before producing.
- **Music:** seven generated moods (Calm/Upbeat/Cinematic/Corporate/Lo-fi) —
  every video's bed is uniquely seeded, generated by the app itself, so it is
  monetization-safe with no licence claims. You may also drop your own
  licensed tracks into `data/music/` and select them per channel (provenance
  recorded — you own that licence choice). YouTube Audio Library tracks are
  free *on YouTube* but can't be bundled by us; download them yourself into
  that folder if you want them.
- **Video style:** factory default is **2D graphic novel / dark comic** with
  psychological mystery & dark sci-fi topics for new channels. Change the
  style bible anytime in Settings → Channel; camera "slow zoom" doesn't exist
  anymore — motion comes from panel transitions, atmosphere (grain, rain,
  fog, embers, lightning), and full-frame compositions.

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
 **Mac sleeps:** scheduled cycles catch up on wake, exactly once. Nothing runs while asleep/off — by design. If the server was stopped (not just asleep), a due cycle fires on the next start (within ~60s of boot) — with the background service installed, that restart is automatic.
- **Reset everything:** stop server, delete `data/` (videos + DB) — models in HF cache stay for reuse.

## Honest limits

- Idea scores rank production choices; they are not view predictions.
- Competitor metrics without API are titles/dates/patterns (RSS) or your imports — view precision needs the API tier.
- FLUX.2-klein (~16 GB pipeline files) auto-promotes once its benchmark passes; until then Dreamlike SD1.5 is the image engine.
- Unverified Google OAuth apps face YouTube upload caps — check current limits in Google Cloud when you connect.
