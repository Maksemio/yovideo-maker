# Architecture (summary)

This page records the as-built decisions and where each lives.

## Shape

```
Web UI — React 19 + TypeScript (apps/web, built to apps/web/dist;
         legacy vanilla UI in studio/static kept as a no-Node fallback)
  └─ HTTP + SSE ──► Python backend (FastAPI, 127.0.0.1 only)
       ├─ hardware.py    profiler → tier (via tiers.py) + RAM budget
       ├─ tiers.py       SINGLE SOURCE: Entry/Balanced/Professional/Studio matrix
       ├─ db.py          SQLite (thread-local conns): channels, jobs (checkpointed),
       │                 videos, assets, settings, competitors, snapshots, activity…
       ├─ providers.py   LLM/Image/TTS/STT/upscaler interfaces + STRICT_FREE_MODE router
       ├─ registry.py    model catalogue w/ licences (never hardcoded in pipeline)
       ├─ research_engine.py  tiered research: heuristic → RSS/import → API
       ├─ pipeline.py    durable orchestrator: research→script→factcheck→storyboard
       │                 →images→tts→stt_verify→render→qc→thumbnail/publish
       ├─ render.py      FFmpeg compositor: full-frame segments, timed caption
       │                 overlays, atmosphere, generated/imported music + ducking
       ├─ publishing.py  simulator + YouTube OAuth/resumable upload (optional)
       ├─ autopilot.py   idempotent scheduler + learning cycles
       └─ server.py      API + SSE + media serving (127.0.0.1, optional token)
```

## Invariants (enforced in code + tests)

1. **STRICT_FREE_MODE** (on by default): a remote model is eligible only if its price
   is *proven* zero (`providers.is_free`); unknown pricing = refused. It is a user
   toggle — turning it off still only selects `:free` catalogue models.
2. **Durable jobs**: every stage checkpoints into the job row (with progress +
   stage history); startup recovery requeues and *dispatches* interrupted jobs.
   Assets are never regenerated unless explicitly invalidated by an edit.
3. **Quality gates**: weak ideas pause; QC v2 + fact-check + duration checks gate
   `publish_ready`; publishing re-checks the gate and is idempotent per video.
   Uploads are private by default (visibility toggle); simulator until connected.
4. **Provenance**: every asset row stores provider + prompt + seed; every video
   stores idea breakdown, providers used, QC report, stage durations, chapters.
5. **Honest metrics**: scores carry evidence notes; competitor/own data labelled
   observed vs estimated vs unknown; simulator states are badged, never faked.
6. **No silent degradation**: provider failures fall back to guaranteed local
   providers *and* record it; quota/auth death pauses instead of publishing junk.

## Rendering note

Captions are Pillow-rendered timed overlays using the bundled Inter Bold (OFL),
because minimal FFmpeg builds may lack libass (`subtitles` filter) — verified on
the dev machine (ffmpeg 9.1, 'Unknown filter subtitles'). Camera motion is
**full-frame only** (no crop-zoom): panel cuts, atmosphere overlays (grain,
rain, fog, embers, flicker), transitions, and generated/imported music with
sidechain ducking; audio loudnormed to −14 LUFS. Remotion is deliberately
**not** a dependency (licence cost, see MODEL_REGISTRY).
