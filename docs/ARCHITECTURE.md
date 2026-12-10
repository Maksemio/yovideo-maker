# Architecture (summary)

Full blueprint: see the planning deliverable (Deliverables A–O) produced before
implementation. This page records the *as-built* decisions and where each lives.

## Shape

```
Tauri desktop shell (apps/desktop — packaging step, not yet built)
└─ Web UI (studio/static) ──HTTP/WS──► Python sidecar (FastAPI, 127.0.0.1)
     ├─ hardware.py   profiler → entry/balanced/studio tier + RAM budget
     ├─ db.py        SQLite: channels, jobs (checkpointed), videos, assets, settings
     ├─ providers.py  LLM/Image/TTS/STT interfaces + STRICT_FREE_MODE router
     ├─ registry.py   model catalogue w/ licences (never hardcoded in pipeline)
     ├─ research.py   explainable idea scoring (heuristic prior, labelled as such)
     ├─ pipeline.py   durable orchestrator: research→…→qc→thumbnail/metadata
     ├─ render.py     FFmpeg compositor + Pillow subtitle burn-in + ASS soft track
     └─ server.py     API + media serving (127.0.0.1, optional token)
```

## Invariants (enforced in code + tests)

1. **STRICT_FREE_MODE**: a model is eligible only if its price is *proven* zero
   (`providers.is_free`); unknown pricing = paid = refused. No paid fallback path exists.
2. **Durable jobs**: every stage checkpoints into the job row; startup recovery
   requeues `running → queued` with the checkpoint intact. Assets are never regenerated.
3. **Quality gate**: weak idea score (<55, unless forced) pauses before production;
   QC failure blocks `publish_ready`. Publishing is manual/private-export in this build.
4. **Provenance**: every asset row stores provider + prompt; every video stores
   idea score breakdown, providers used, QC report, chapters.
5. **Honest metrics**: heuristic scores carry an evidence note; competitor/public
   data (future) will be labelled observed vs estimated vs unknown.
6. **No silent degradation**: provider failure falls back to the guaranteed local
   provider and records it; budget overruns pause with a reason (roadmap).

## Rendering note

Scene stills carry burned-in Pillow subtitles because minimal FFmpeg builds may
lack libass (`subtitles` filter) — verified on the dev machine (ffmpeg 9.1,
'Unknown filter subtitles'). The same timings are muxed as a mov_text soft track.
Camera motion is FFmpeg zoompan/crop; audio is loudnormed to −14 LUFS (YouTube).
Remotion is deliberately **not** a dependency (licence cost, see MODEL_REGISTRY).
