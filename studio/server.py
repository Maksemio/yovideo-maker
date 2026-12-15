"""Local API server. Binds 127.0.0.1 by default. Serves the SPA + JSON API.
Run: `studio serve` or `python -m studio.server` (port 8765)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time as _time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import hardware as hw
from . import autopilot as _autopilot_mod
from .autopilot import start_background
from .db import Store, default_data_dir
from .pipeline import ProductionPipeline
from .providers import OpenRouterProvider, ProviderUnavailable
from .publishing import (YouTubeProvider, build_auth_url, exchange_code,
                         load_token, publish_video, save_token)
from .registry import list_models
from . import research_engine

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
logger = logging.getLogger("yovideo.server")
store = Store()
_recovered_ids = store.recover_interrupted()
if _recovered_ids:
    logger.info("recovered %d interrupted job(s) to queued", len(_recovered_ids))
# Snapshot dispatchable ids NOW, before the scheduler thread can create new
# jobs (boot race: dispatching a job the tick also owns = duplicate run).
_BOOT_DISPATCH_IDS = list(_recovered_ids or []) + [
    j["id"] for j in store.list_jobs(limit=200) if j["state"] == "queued" and j["id"] not in (_recovered_ids or [])]
pipeline = ProductionPipeline(store, store.data_dir)
_autopilot_thread = start_background(store, lambda jid: pipeline.run(jid))


def _sync_cycle_schedules(channel_id: str | None, enabled: bool) -> int:
    """ONE master switch: AUTOPILOT_ENABLED and every channel's cycle schedule
    always agree. Returns number of schedule rows changed/created."""
    n = 0
    channels = [channel_id] if channel_id and store.get_channel(channel_id) else \
        [c["id"] for c in store.list_channels()]
    for cid in channels:
        if not cid:
            continue
        existing = next((s for s in store.list_schedules(cid) if s["kind"] == "cycle"), None)
        if existing:
            if bool(existing.get("enabled")) != enabled:
                store.upsert_schedule(cid, "cycle", existing.get("config") or {}, enabled=enabled)
                n += 1
        elif enabled:
            store.upsert_schedule(cid, "cycle", {"interval_days": 2, "hour": 18, "minute": 0}, enabled=True)
            n += 1
    return n


def _ensure_default_schedules() -> None:
    try:
        store.cleanup_orphan_schedules()
        if not store.list_channels():
            return
        ch = store.ensure_default_channel()
        existing = {s["kind"] for s in store.list_schedules(ch["id"])}
        ap_on = store.feature("AUTOPILOT_ENABLED", "0") == "1"
        if "research" not in existing:
            store.upsert_schedule(ch["id"], "research", {"interval_hours": 24}, enabled=True)
        if "production" not in existing:
            store.upsert_schedule(ch["id"], "production", {"interval_hours": 48}, enabled=ap_on)
        if "snapshots" not in existing:
            store.upsert_schedule(ch["id"], "snapshots", {"interval_hours": 24}, enabled=True)
        # One-schedule simplicity: the unified cycle (every 2 days at 18:00 by
        # default) — when enabled it supersedes the legacy per-kind schedules.
        if "cycle" not in existing:
            store.upsert_schedule(ch["id"], "cycle", {"interval_days": 2, "hour": 18}, enabled=ap_on)
    except Exception:
        logger.exception("_ensure_default_schedules failed")


def _auto_install_models() -> None:
    """Background: download this Mac's tier models on first server start after
    install (user never manages installs manually; wizard is preferences-only).
    Skipped under pytest and when STUDIO_AUTO_INSTALL_MODELS=0.
    Default-schedule creation is NOT coupled to this (it always runs)."""
    import sys as _sys
    _ensure_default_schedules()
    # ESRGAN weights preflight (background, atomic download) — never mid-production
    try:
        import threading as _th
        def _preflight():
            try:
                from .providers import preflight_esrgan_weights
                preflight_esrgan_weights()
            except Exception:
                pass
        _th.Thread(target=_preflight, daemon=True).start()
    except Exception:
        pass
    if os.environ.get("STUDIO_AUTO_INSTALL_MODELS", "1") == "0" or "pytest" in _sys.modules:
        return
    try:
        from .downloads import missing_tier_models, start_downloads
        from .tiers import tier_for_ram
        tier = tier_for_ram(hw.probe().total_ram_gb)
        missing = missing_tier_models(store, tier)
        if missing:
            store.log_event("models_auto_install",
                            f"Installing {len(missing)} tier models for this Mac ({tier}) in the background",
                            actor="system")
            start_downloads(missing, store)
    except Exception:
        logger.exception("boot model auto-install failed")


threading.Thread(target=_auto_install_models, daemon=True).start()

app = FastAPI(title="YoVideo Maker", version="0.1.0")


@app.middleware("http")
async def _no_store_api(request: Request, call_next):
    """API GETs must never be served stale by a browser/proxy cache (that made
    schedule edits appear to not stick)."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

# Quiet logs: startup/errors visible, per-request access spam suppressed
LOG_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"default": {"fmt": "%(levelname)s: %(message)s"}},
    "handlers": {"default": {"formatter": "default", "class": "logging.StreamHandler", "stream": "ext://sys.stdout"}},
    "loggers": {
        "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.access": {"handlers": ["default"], "level": "WARNING", "propagate": False},
    },
}


def _check_token(request: Request):
    tok = os.environ.get("STUDIO_API_TOKEN", "")
    if tok and request.headers.get("X-Studio-Token") != tok:
        raise HTTPException(401, "bad or missing X-Studio-Token")


class ChannelIn(BaseModel):
    name: str
    niche: str = ""
    language: str = "en"


class ProduceIn(BaseModel):
    topic: str
    channel_id: str | None = None
    niche: str | None = None
    target_minutes: float = 1.0
    force: bool = False
    resolution: str | None = None
    captions: dict | None = None
    music: dict | None = None
    voice: str | None = None
    beat_words: int | None = None


class SettingsIn(BaseModel):
    strict_free_mode: bool | None = None


@app.get("/api/health")
def health():
    _st = dict(_autopilot_mod.SCHEDULER_STATE)
    _st["thread_alive"] = bool(_autopilot_thread and _autopilot_thread.is_alive())
    _st["tick_age_sec"] = round(_time.time() - _st["last_tick_at"], 1) if _st["last_tick_at"] else None
    # ok = server responding; scheduler staleness is exposed via tick_age_sec/note
    return {"ok": True, "strict_free_mode": store.strict_free_mode,
            "ffmpeg": _hardware_cached()["ffmpeg_available"],
            "scheduler": _st,
            "autopilot_enabled": store.feature("AUTOPILOT_ENABLED", "0") == "1"}


@app.get("/api/service")
def service_status():
    """Background-service (launchd) state: schedules only fire while the
    server lives, so the UI must say honestly whether the always-on
    service is installed."""
    import subprocess as _sp
    label = "com.yovideo.studio"
    plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    loaded = running = False
    if os.name == "posix" and _sp.run(["which", "launchctl"], capture_output=True).returncode == 0:
        r = _sp.run(["launchctl", "list"], capture_output=True, text=True, timeout=10)
        loaded = label in (r.stdout or "")
        if loaded:
            r2 = _sp.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"],
                         capture_output=True, text=True, timeout=10)
            running = "state = running" in (r2.stdout or "")
    return {"platform": os.name, "label": label, "plist_installed": plist.exists(),
            "launchd_loaded": loaded, "running": running,
            "install_hint": "./service.sh install"}


_HW_CACHE: dict = {"at": 0.0, "data": None}


def _hardware_cached() -> dict:
    """Hardware probe spawns sysctl subprocesses — cache 60s (UI polls it)."""
    now = _time.time()
    if _HW_CACHE["data"] is None or now - _HW_CACHE["at"] > 60:
        _HW_CACHE["data"] = hw.probe().to_dict()
        _HW_CACHE["at"] = now
    return _HW_CACHE["data"]


@app.get("/api/hardware")
def hardware():
    return _hardware_cached()


@app.get("/api/models")
def models(kind: str | None = None):
    return list_models(kind)


@app.get("/api/benchmarks")
def benchmarks():
    return store.latest_benchmarks()


@app.get("/api/tiers")
def tiers():
    from .tiers import tier_for_ram, tier_plan, TIERS
    ram = _hardware_cached()["total_ram_gb"]
    return {"detected_tier": tier_for_ram(ram), "ram_gb": ram,
            "plans": [tier_plan(t) for t in TIERS]}


class DownloadsIn(BaseModel):
    model_ids: list[str]


@app.post("/api/downloads")
def start_downloads_ep(body: DownloadsIn, request: Request):
    _check_token(request)
    from .downloads import start_downloads
    return start_downloads(body.model_ids, store)


@app.get("/api/downloads")
def list_downloads():
    from .downloads import list_jobs
    return list_jobs(store)


@app.post("/api/downloads/{job_id}/cancel")
def cancel_download(job_id: str, request: Request):
    _check_token(request)
    from .downloads import cancel_job
    cancel_job(job_id, store)
    return {"ok": True}


class BenchRunIn(BaseModel):
    kind: str = "llm"


@app.post("/api/benchmarks/run")
def benchmark_run(body: BenchRunIn, request: Request):
    _check_token(request)
    import subprocess as _sp, sys as _sys
    if body.kind not in ("llm", "tts", "whisper", "image"):
        raise HTTPException(400, "kind must be llm|tts|whisper|image")
    def _run():
        _sp.run([_sys.executable, "-m", "studio.benchmark", body.kind],
                capture_output=True, text=True, timeout=7200)
    threading.Thread(target=_run, daemon=True).start()
    return {"started": body.kind, "note": "running in background; refresh benchmarks shortly"}


@app.get("/api/settings")
def get_settings():
    return {"STRICT_FREE_MODE": store.strict_free_mode}


@app.post("/api/settings")
def post_settings(body: SettingsIn, request: Request):
    _check_token(request)
    if body.strict_free_mode is not None:
        store.set_setting("STRICT_FREE_MODE", "1" if body.strict_free_mode else "0")
    return {"STRICT_FREE_MODE": store.strict_free_mode}


@app.get("/api/channels")
def channels():
    return store.list_channels()


@app.post("/api/channels")
def create_channel(body: ChannelIn, request: Request):
    _check_token(request)
    return store.create_channel(body.name, body.niche, body.language)


def _run_job(job_id: str):
    try:
        result = pipeline.run(job_id)
        # If this job came from an autopilot idea (boot-resumed jobs bypass
        # production_cycle), close the idea loop here so it never strands
        # in "producing" forever.
        try:
            j = store.get_job(job_id)
            if j and (j.get("payload") or {}).get("autopilot"):
                for idea in store.list_ideas(j["channel_id"]):
                    if idea.get("status") == "producing" and idea.get("topic") == (j.get("payload") or {}).get("topic"):
                        st = "produced" if (result or {}).get("status") == "done" else \
                            ("queued" if str((result or {}).get("status", "")).startswith("paused") else "failed")
                        store.update_idea_status(idea["id"], st)
        except Exception:
            logger.exception("idea status sync after job %s failed", job_id)
    except Exception:
        # state/error persisted on the job row by the pipeline; log loudly too
        logger.exception("job %s failed", job_id)


def _dispatch_queued():
    """Resume recovered + queued jobs at boot, serialized by the pipeline
    production lock (one at a time). Cancelled jobs are never dispatched;
    the user's cancel button clears the queue, so nothing resurrects
    against their will."""
    # stranded producing ideas: reset ONLY those with no queued/running job
    # for the same topic (a live job will close its own idea loop in _run_job)
    try:
        _live_topics = {(j.get("payload") or {}).get("topic") for j in store.list_jobs(limit=200)
                        if j["state"] in ("queued", "running")}
        for ch in store.list_channels():
            for idea in store.list_ideas(ch["id"]):
                if idea.get("status") == "producing" and idea.get("topic") not in _live_topics:
                    store.update_idea_status(idea["id"], "queued")
    except Exception:
        logger.exception("stranded-idea reset failed")
    for jid in _BOOT_DISPATCH_IDS:
        j = store.get_job(jid)
        if j and j["state"] == "queued":
            threading.Thread(target=_run_job, args=(jid,), daemon=True).start()
            logger.info("dispatching queued job %s", jid)


_dispatch_queued()


@app.post("/api/produce")
def produce(body: ProduceIn, request: Request):
    _check_token(request)
    # Friendly gate: if real AI models are still installing, say so clearly
    # instead of silently producing template/procedural fallbacks.
    _llm_env = os.environ.get("STUDIO_LLM_PROVIDER", "auto")
    _img_env = os.environ.get("STUDIO_IMAGE_PROVIDER", "auto")
    _forced_builtin = _llm_env == "template" and _img_env == "procedural"
    if not _forced_builtin:
        try:
            from .downloads import is_model_downloaded
            from .tiers import tier_for_ram
            _tier = tier_for_ram(_hardware_cached()["total_ram_gb"])
            _core = [m for m in ("mlx-qwen3-8b-4bit", "mlx-qwen3-4b-4bit") if is_model_downloaded(m, store)]
            _img = [m for m in ("flux.2-klein-4b", "dreamlike-photoreal-2.0") if is_model_downloaded(m, store)]
            if not _core or not _img:
                raise HTTPException(409, "AI models are still installing on this Mac — watch progress on the Dashboard "
                                         "(Settings → Advanced → Models shows details). "
                                         "You can prepare settings meanwhile; video creation unlocks automatically when downloads finish.")
        except HTTPException:
            raise
        except Exception:
            pass
    channel = store.get_channel(body.channel_id) if body.channel_id else store.ensure_default_channel()
    if not channel:
        raise HTTPException(404, "channel not found")
    job = store.create_job(channel["id"], "produce_video", {
        "topic": body.topic, "niche": body.niche or channel.get("niche"),
        "target_minutes": body.target_minutes, "force": body.force,
        "resolution": body.resolution, "captions": body.captions, "music": body.music,
        "voice": body.voice, "beat_words": body.beat_words,
    })
    threading.Thread(target=_run_job, args=(job["id"],), daemon=True).start()
    return {"job_id": job["id"], "channel_id": channel["id"], "status": "queued"}


@app.get("/api/jobs")
def jobs():
    return store.list_jobs()


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    return j


@app.post("/api/jobs/{job_id}/retry")
def retry(job_id: str, request: Request):
    _check_token(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    store.update_job(job_id, state="queued", error=None)
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/videos")
def videos():
    return store.list_videos()


@app.get("/api/videos/{video_id}")
def video(video_id: str):
    v = store.get_video(video_id)
    if not v:
        raise HTTPException(404, "video not found")
    return v


@app.get("/api/videos/{video_id}/assets")
def assets(video_id: str):
    return store.list_assets(video_id)


@app.get("/api/openrouter/free-models")
def free_models():
    try:
        return OpenRouterProvider(strict_free=store.strict_free_mode).fetch_free_models()
    except Exception as e:
        return JSONResponse(status_code=502, content={"error": str(e),
                                                      "note": "local MLX/template providers remain available offline"})


# ======================================================================
# WS1 Research / WS4 Publishing / WS5 Autopilot+Learning / Studio editors
# ======================================================================
FEATURE_DEFAULTS = {"AUTO_UPLOAD": "1", "VISIBILITY": "private", "AUTOPILOT_ENABLED": "0",
                    "RESEARCH_TIER": "auto", "BRAIN_BOOST": "auto", "DEV_TOKEN_FILE": "0",
                    "WIZARD_DONE": "0", "OPENROUTER_MODEL": ""}


def _tier(channel_id: str | None) -> str:
    pref = store.feature("RESEARCH_TIER", "auto")
    if pref != "auto":
        return pref
    yt = YouTubeProvider(store)
    if yt.connected():
        return "api"
    if store.list_competitor_videos(channel_id, limit=1):
        return "rss-import"
    return "heuristic"


class FeatureIn(BaseModel):
    key: str
    value: str


@app.get("/api/features")
def features():
    out = {"STRICT_FREE_MODE": store.strict_free_mode}
    for k, d in FEATURE_DEFAULTS.items():
        out[k] = store.feature(k, d)
    return out


@app.post("/api/features")
def set_feature(body: FeatureIn, request: Request):
    _check_token(request)
    store.set_feature(body.key, body.value)
    synced = 0
    if body.key == "AUTOPILOT_ENABLED":
        # ONE master switch: the cycle schedules follow it (creating a default
        # cycle schedule on first ON), so UI state can never lie.
        try:
            synced = _sync_cycle_schedules(None, body.value == "1")
            store.log_event("autopilot_toggle",
                            f"Autopilot {'ON' if body.value == '1' else 'OFF'} (master switch; {synced} cycle schedule(s) synced)",
                            actor="user")
        except Exception:
            logger.exception("autopilot master-switch sync failed")
    return {"ok": True, "key": body.key, "value": body.value, "schedules_synced": synced}


class ChannelPatch(BaseModel):
    name: str | None = None
    niche: str | None = None
    language: str | None = None
    locked: bool | None = None
    brand: dict | None = None
    schedule: dict | None = None
    permissions: dict | None = None


@app.patch("/api/channels/{channel_id}")
def patch_channel(channel_id: str, body: ChannelPatch, request: Request):
    _check_token(request)
    kw = {}
    if body.name is not None:
        kw["name"] = body.name
    if body.niche is not None:
        kw["niche"] = body.niche
    if body.language is not None:
        kw["language"] = body.language
    if body.locked is not None:
        kw["locked"] = 1 if body.locked else 0
    if body.brand is not None:
        kw["brand_json"] = body.brand
    if body.schedule is not None:
        kw["schedule_json"] = body.schedule
    if body.permissions is not None:
        kw["permissions_json"] = body.permissions
    ch = store.update_channel(channel_id, **kw)
    if not ch:
        raise HTTPException(404, "channel not found")
    return ch


# ---- competitors / research -------------------------------------------
class CompetitorIn(BaseModel):
    name: str
    channel_url: str = ""
    rss_url: str = ""
    channel_id: str | None = None


@app.get("/api/competitors")
def competitors(channel_id: str | None = None):
    return store.list_competitors(channel_id)


@app.post("/api/competitors")
def create_competitor(body: CompetitorIn, request: Request):
    _check_token(request)
    ch = store.ensure_default_channel()
    rss = body.rss_url or research_engine.competitor_rss_url(body.channel_url)
    return store.add_competitor(body.channel_id or ch["id"], body.name, body.channel_url, rss, "manual")


@app.post("/api/competitors/{cid}/poll")
def poll_competitor(cid: str, request: Request):
    _check_token(request)
    comp = store.get_competitor(cid)
    if not comp:
        raise HTTPException(404, "competitor not found")
    return research_engine.poll_competitor_rss(store, comp)


@app.post("/api/competitors/poll-all")
def poll_all(request: Request):
    _check_token(request)
    return [research_engine.poll_competitor_rss(store, c) for c in store.list_competitors()]


@app.get("/api/competitor-videos")
def competitor_videos(channel_id: str | None = None):
    return store.list_competitor_videos(channel_id)


class CsvIn(BaseModel):
    text: str
    competitor_id: str | None = None


@app.post("/api/import/competitor-csv")
def import_comp_csv(body: CsvIn, request: Request):
    _check_token(request)
    if not body.competitor_id:
        raise HTTPException(400, "competitor_id required")
    return research_engine.import_competitor_csv(store, body.competitor_id, body.text)


@app.post("/api/import/own-metrics-csv")
def import_own_csv(body: CsvIn, request: Request):
    _check_token(request)
    return research_engine.import_own_metrics_csv(store, body.text)


class ResearchIn(BaseModel):
    topic: str
    niche: str = ""
    channel_id: str | None = None
    target_minutes: float = 10.0
    queue: bool = False


@app.post("/api/research/report")
def research_report(body: ResearchIn, request: Request):
    _check_token(request)
    ch = store.get_channel(body.channel_id) if body.channel_id else store.ensure_default_channel()
    niche = body.niche or (ch or {}).get("niche", "")
    tier = _tier(ch["id"] if ch else None)
    vids = store.list_competitor_videos(ch["id"] if ch else None)
    try:
        _own_rows = research_engine.analyze_performance(store.list_videos(limit=200), store.list_snapshots())["videos"]
    except Exception:
        _own_rows = []
    _prof = {}
    try:
        _prof = json.loads(store.feature(f"CHANNEL_PROFILE:{ch['id']}", "") or "{}") if ch else {}
    except Exception:
        _prof = {}
    report = research_engine.deep_research_report(body.topic, niche, tier, vids,
                                                   _own_rows, body.target_minutes, profile=_prof)
    rid = store.add_research_report(ch["id"], body.topic, tier, report)
    idea_id = None
    if body.queue:
        idea_id = store.add_idea(ch["id"], body.topic, report["score"], report)
    return {"report_id": rid, "idea_id": idea_id, "report": report}


class NicheIn(BaseModel):
    seeds: list[str]
    niche: str = ""
    channel_id: str | None = None


@app.post("/api/research/niche-discovery")
def niche_discovery(body: NicheIn, request: Request):
    _check_token(request)
    ch = store.get_channel(body.channel_id) if body.channel_id else store.ensure_default_channel()
    tier = _tier(ch["id"] if ch else None)
    vids = store.list_competitor_videos(ch["id"] if ch else None)
    seeds = body.seeds
    if not seeds:
        # auto-suggest: derive seeds from tracked competitor topic clusters
        clusters = research_engine.topic_clusters(vids, top_n=8)
        seeds = [f"How {c['term']} works explained for beginners" for c in clusters] or \
                ["How things work explained for beginners", "Beginner mistakes explained", "Science explained simply"]
    return research_engine.niche_discovery(seeds, body.niche or (ch or {}).get("niche", ""), tier, vids)


@app.get("/api/ideas")
def ideas(channel_id: str | None = None):
    return store.list_ideas(channel_id)


@app.get("/api/research/reports")
def reports(channel_id: str | None = None):
    return store.list_research_reports(channel_id)


# ---- schedules / autopilot ---------------------------------------------
class ScheduleIn(BaseModel):
    channel_id: str | None = None
    kind: str
    config: dict = {}
    enabled: bool = True


@app.get("/api/schedules")
def schedules(channel_id: str | None = None):
    from .autopilot import next_run_at as _nra, CYCLE_INFO
    if channel_id and not store.get_channel(channel_id):
        channel_id = store.ensure_default_channel()["id"]  # stale id -> real channel (reads match writes)
    out = []
    for s in store.list_schedules(channel_id):
        nxt = _nra(s.get("config") or {}, s.get("last_run_at")) if s.get("enabled") else None
        label, desc = CYCLE_INFO.get(s["kind"], (s["kind"], ""))
        out.append({**s, "next_run_at": nxt, "label": label, "description": desc})
    return out


@app.delete("/api/schedules/{sid}")
def delete_schedule(sid: str, request: Request):
    _check_token(request)
    sched = store.get_schedule(sid)
    if not sched:
        raise HTTPException(404, "schedule not found")
    store.conn.execute("DELETE FROM schedules WHERE id=?", (sid,))
    store.conn.commit()
    store.log_event("schedule_deleted", f"Deleted {sched['kind']} schedule", channel_id=sched["channel_id"], actor="user")
    return {"deleted": sid, "kind": sched["kind"]}


@app.post("/api/schedules/{sid}/run-now")
def schedule_run_now(sid: str, request: Request):
    """Run one cycle immediately ('do it now'), wherever it is in its schedule."""
    _check_token(request)
    sched = store.get_schedule(sid)
    if not sched:
        raise HTTPException(404, "schedule not found")

    def _run():
        from .autopilot import Autopilot
        try:
            result = Autopilot(store).run_one(sched, sched["channel_id"], lambda jid: pipeline.run(jid))
            cfg = {**(sched.get("config") or {}), "_last_outcome": str(result)[:300], "_last_at": _time.time()}
            _rs = (result.get("production") or {}).get("result_status") or result.get("result_status")
            _transient = bool(result.get("error")) or (isinstance(_rs, str) and (_rs.startswith("paused") or _rs == "error"))
            if _transient:
                _rc = int((sched.get("config") or {}).get("_retry_count", 0)) + 1
                cfg["_retry_count"] = _rc
                cfg["_retry_at"] = round(_time.time() + min(900 * (2 ** (_rc - 1)), 7200), 1)
            else:
                cfg.pop("_retry_at", None)
                cfg.pop("_retry_count", None)
                store.touch_schedule(sid)
            store.upsert_schedule(sched["channel_id"], sched["kind"], cfg, enabled=bool(sched.get("enabled")))
            store.log_event("schedule_run_now", f"Ran {sched['kind']} cycle now: {str(result)[:160]}",
                            channel_id=sched["channel_id"], actor="user")
        except Exception as e:
            store.log_event("schedule_run_now_failed", f"{sched['kind']} run-now failed: {e}",
                            channel_id=sched["channel_id"], actor="user")

    threading.Thread(target=_run, daemon=True).start()
    return {"started": sid, "kind": sched["kind"]}


@app.get("/api/autopilot/status")
def autopilot_status(channel_id: str | None = None):
    from .autopilot import Autopilot
    # Stale channel ids (e.g. browser localStorage after a data wipe) must
    # never 500: fall back to the default channel.
    ch = (store.get_channel(channel_id) if channel_id else None) or store.ensure_default_channel()
    return Autopilot(store).status(ch["id"])


@app.post("/api/schedules")
def upsert_schedule(body: ScheduleIn, request: Request):
    _check_token(request)
    # Symmetric with reads: invalid/stale channel ids resolve to the default
    # channel instead of silently writing orphan rows nobody can read back.
    ch = (store.get_channel(body.channel_id) if body.channel_id else None) or store.ensure_default_channel()
    _sched_keys = ("interval_days", "interval_hours", "hour", "minute", "mode", "weekday", "weekdays")
    _prev = next((x for x in store.list_schedules(ch["id"]) if x["kind"] == body.kind), None)
    _changed = _prev is None or any((_prev.get("config") or {}).get(k) != (body.config or {}).get(k)
                                    for k in _sched_keys)
    row = store.upsert_schedule(ch["id"], body.kind, body.config, body.enabled,
                                reset_run=bool(_changed and _prev))
    if body.kind == "cycle":
        # Enabling the cycle card turns the master switch ON too (and vice
        # versa) — the two can never disagree again.
        try:
            store.set_feature("AUTOPILOT_ENABLED", "1" if body.enabled else "0")
            _sync_cycle_schedules(ch["id"], bool(body.enabled))
        except Exception:
            logger.exception("cycle/master switch sync failed")
    if row:
        row["channel_id"] = ch["id"]  # effective channel, so the UI can self-heal
    return row


class TickIn(BaseModel):
    force: bool = False


@app.post("/api/autopilot/tick")
def autopilot_tick(body: TickIn | None = None, request: Request = None):  # type: ignore[assignment]
    _check_token(request)
    from .autopilot import Autopilot
    force = bool(body and body.force)

    def _run():
        try:
            Autopilot(store).tick(lambda jid: pipeline.run(jid), force=force)
        except Exception:
            logger.exception("manual autopilot tick failed")

    threading.Thread(target=_run, daemon=True).start()
    return {"started": True, "force": force,
            "note": "cycles running in background — cards below update live" if force
            else "due cycles running in background"}


@app.post("/api/autopilot/emergency-stop")
def emergency_stop(request: Request):
    _check_token(request)
    store.set_feature("AUTOPILOT_ENABLED", "0")
    try:
        _sync_cycle_schedules(None, False)
    except Exception:
        logger.exception("emergency-stop schedule sync failed")
    cancelled = 0
    for j in store.list_jobs(limit=200):
        if j["state"] in ("running", "queued"):
            store.update_job(j["id"], state="cancelled", error="emergency stop")
            cancelled += 1
    try:
        from .providers import kill_all_workers
        kill_all_workers()
    except Exception:
        logger.exception("worker kill on emergency stop failed")
    store.log_event("emergency_stop", f"Emergency stop — cancelled {cancelled} running/queued job(s)", actor="user")
    return {"autopilot": "stopped", "cancelled_running": cancelled}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    """Cancel means STOP: cancel this job AND every other queued job for the
    channel (a backlog must never keep the GPU busy right after cancelling).
    The running pipeline notices at its next checkpoint (≤1 image / 1 chunk)."""
    _check_token(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    store.update_job(job_id, state="cancelled", error="cancelled by user")
    try:
        from .providers import kill_all_workers
        kill_all_workers()  # instant: terminate generation workers (<5s GPU idle)
    except Exception:
        logger.exception("worker kill on cancel failed")
    cleared = 0
    for other in store.list_jobs(limit=200):
        if other["id"] != job_id and other.get("channel_id") == j.get("channel_id") and other["state"] == "queued":
            store.update_job(other["id"], state="cancelled", error="cancelled by user (queue cleared)")
            cleared += 1
    store.log_event("job_cancelled",
                    f"Job cancelled: {(j.get('payload') or {}).get('topic', job_id)}"
                    + (f" (+{cleared} queued cleared)" if cleared else ""),
                    channel_id=j.get("channel_id"), job_id=job_id, actor="user")
    return {"ok": True, "state": "cancelled", "queued_cleared": cleared}


# ---- analytics / experiments --------------------------------------------
@app.get("/api/analytics")
def analytics():
    return research_engine.analyze_performance(store.list_videos(limit=500), store.list_snapshots())


@app.get("/api/snapshots")
def snapshots(video_id: str | None = None):
    return store.list_snapshots(video_id)


class ExperimentIn(BaseModel):
    channel_id: str | None = None
    hypothesis: str
    changed_variable: str = ""
    expected: str = ""


@app.get("/api/experiments")
def experiments(channel_id: str | None = None):
    return store.list_experiments(channel_id)


@app.post("/api/experiments")
def create_experiment(body: ExperimentIn, request: Request):
    _check_token(request)
    ch = store.ensure_default_channel()
    eid = store.add_experiment(body.channel_id or ch["id"], body.hypothesis,
                               body.changed_variable, body.expected)
    return {"id": eid}


class ExperimentUpdate(BaseModel):
    observed: str | None = None
    decision: str | None = None


@app.post("/api/experiments/{eid}/update")
def update_experiment(eid: str, body: ExperimentUpdate, request: Request):
    _check_token(request)
    kw = {k: v for k, v in body.model_dump().items() if v is not None}
    store.update_experiment(eid, **kw)
    return {"ok": True}


# ---- publishing / youtube ------------------------------------------------
@app.get("/api/publish-records")
def publish_records(video_id: str | None = None):
    return store.list_publish_records(video_id)


@app.post("/api/publish/{video_id}")
def publish(video_id: str, request: Request):
    _check_token(request)
    v = store.get_video(video_id)
    if not v:
        raise HTTPException(404, "video not found")
    return publish_video(store, v)


@app.get("/api/youtube/status")
def youtube_status():
    yt = YouTubeProvider(store)
    conn = yt.connected()
    return {"connected": conn, "has_client_id": bool(yt.client_id),
            "analytics_error": store.get_setting("YT_ANALYTICS_ERROR", "") or None,
            "features": "youtube" if conn else "simulator",
            "quota_units_today": int(float(store.get_setting("YT_QUOTA_UNITS", "0") or 0)),
            "quota_date": store.get_setting("YT_QUOTA_DATE", ""),
            "note": ("Connected — uploads go to YouTube." if conn else
                     "Connect with your own Google Desktop OAuth client; until then publishing uses the local simulator.")}


@app.post("/api/youtube/analytics/refresh")
def yt_analytics_refresh(request: Request):
    """Pull real Analytics + per-video stats into snapshots."""
    _check_token(request)
    yt = YouTubeProvider(store)
    if not yt.connected():
        raise HTTPException(400, "YouTube not connected")
    out = {"channel": yt.fetch_analytics(28)}
    ext_ids = {}
    for rec in store.list_publish_records():
        if rec["status"] == "uploaded" and rec.get("external_id"):
            ext_ids[rec["external_id"]] = rec["video_id"]
    if ext_ids:
        stats = yt.fetch_video_stats(list(ext_ids.keys()))
        for ext, vid in ext_ids.items():
            if ext in stats:
                store.add_snapshot(vid, "api", stats[ext], source="youtube-analytics-api")
        out["videos_updated"] = len(stats)
    store.log_event("analytics_refresh", "YouTube analytics refreshed", actor="user", detail=out)
    return out


class YtAuthIn(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None


@app.post("/api/youtube/auth-url")
def yt_auth_url(body: YtAuthIn, request: Request):
    _check_token(request)
    if body.client_id:
        store.set_setting("GOOGLE_CLIENT_ID", body.client_id)
    if body.client_secret:
        # client secrets are sensitive: Keychain only, never the DB
        save_token(store, "google-client-secret", body.client_secret,
                   dev_fallback=store.feature("DEV_TOKEN_FILE", "0") == "1")
    cid = store.get_setting("GOOGLE_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID", "")
    if not cid:
        raise HTTPException(400, "client_id required (paste it in Settings > YouTube)")
    return {"auth_url": build_auth_url(cid)}


class YtExchangeIn(BaseModel):
    code: str


@app.post("/api/youtube/exchange")
def yt_exchange(body: YtExchangeIn, request: Request):
    _check_token(request)
    cid = store.get_setting("GOOGLE_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID", "")
    secret = load_token(store, "google-client-secret") or os.environ.get("GOOGLE_CLIENT_SECRET", "")
    if not cid or not secret:
        raise HTTPException(400, "Google client id/secret not configured")
    tok = exchange_code(cid, secret, body.code)
    if tok.get("refresh_token"):
        save_token(store, "youtube-refresh-token", tok["refresh_token"],
                   dev_fallback=store.feature("DEV_TOKEN_FILE", "0") == "1")
    return {"connected": bool(tok.get("refresh_token")), "has_access_token": bool(tok.get("access_token"))}


@app.get("/oauth/callback")
def yt_callback(code: str = ""):
    """Real loopback callback: browser lands here after consent (no copy-paste)."""
    from fastapi.responses import HTMLResponse
    if not code:
        return HTMLResponse("<h2>Missing code</h2><p>Close this tab and try connecting again from YoVideo Maker Settings.</p>")
    cid = store.get_setting("GOOGLE_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID", "")
    secret = load_token(store, "google-client-secret") or os.environ.get("GOOGLE_CLIENT_SECRET", "")
    try:
        tok = exchange_code(cid, secret, code)
        if tok.get("refresh_token"):
            save_token(store, "youtube-refresh-token", tok["refresh_token"],
                       dev_fallback=store.feature("DEV_TOKEN_FILE", "0") == "1")
            store.log_event("youtube_connected", "YouTube connected via OAuth callback", actor="user")
            return HTMLResponse(
                "<html><body style='font-family:-apple-system,sans-serif;text-align:center;padding:48px 24px'>"
                "<h2>✅ YoVideo Maker connected to YouTube</h2>"
                "<p>You're connected — this tab closes automatically.</p>"
                "<script>setTimeout(function(){window.close();},1500);</script></body></html>")
    except Exception as e:
        return HTMLResponse(f"<h2>Connection failed</h2><p>{e}</p><p>Close this tab and try again from Settings.</p>")
    return HTMLResponse("<h2>Connected without refresh token</h2><p>Please revoke and reconnect once more.</p>")


@app.post("/api/publish/{video_id}/thumbnail-retry")
def thumbnail_retry(video_id: str, request: Request):
    """Re-push the custom thumbnail to an already-uploaded video (e.g. after
    channel phone-verification). Publish dedup otherwise blocks retries."""
    _check_token(request)
    from .publishing import upload_custom_thumbnail
    v = store.get_video(video_id)
    if not v:
        raise HTTPException(404, "video not found")
    rec = next((r for r in store.list_publish_records(video_id)
                if r["status"] == "uploaded" and r.get("external_id")), None)
    if not rec:
        raise HTTPException(409, "no uploaded YouTube video to attach a thumbnail to")
    result = upload_custom_thumbnail(store, v, rec["external_id"])
    return {"video_id": video_id, "external_id": rec["external_id"], "thumbnail": result}


@app.post("/api/youtube/disconnect")
def yt_disconnect(request: Request):
    _check_token(request)
    from .publishing import delete_token
    delete_token(store, "youtube-refresh-token")
    return {"connected": False}


# ---- OpenRouter (paste key + pick model) --------------------------------
class OpenRouterConnectIn(BaseModel):
    api_key: str


@app.get("/api/openrouter/status")
def openrouter_status():
    from .providers import _or_connected
    return {"connected": _or_connected(store),
            "model": store.feature("OPENROUTER_MODEL", ""),
            "source": "keychain" if load_token(store, "openrouter-api-key") else ("env" if os.environ.get("STUDIO_OPENROUTER_KEY") else "none")}


@app.post("/api/openrouter/connect")
def openrouter_connect(body: OpenRouterConnectIn, request: Request):
    _check_token(request)
    key = (body.api_key or "").strip()
    if not key:
        raise HTTPException(400, "api_key required")
    where = save_token(store, "openrouter-api-key", key,
                       dev_fallback=store.feature("DEV_TOKEN_FILE", "0") == "1")
    from .providers import clear_llm_cache
    clear_llm_cache()
    store.log_event("openrouter_connected", "OpenRouter key connected", actor="user")
    return {"connected": True, "stored": where}


@app.post("/api/openrouter/disconnect")
def openrouter_disconnect(request: Request):
    _check_token(request)
    from .publishing import delete_token
    delete_token(store, "openrouter-api-key")
    from .providers import clear_llm_cache
    clear_llm_cache()
    return {"connected": False}


class OpenRouterModelIn(BaseModel):
    model_id: str


@app.post("/api/openrouter/model")
def openrouter_set_model(body: OpenRouterModelIn, request: Request):
    _check_token(request)
    store.set_feature("OPENROUTER_MODEL", body.model_id)
    from .providers import clear_llm_cache
    clear_llm_cache()
    return {"model": body.model_id}


# ---- health / wizard -------------------------------------------------------
@app.get("/api/health/full")
def health_full():
    import shutil as _sh
    jobs = store.list_jobs(limit=200)
    data_bytes = sum(p.stat().st_size for p in store.data_dir.rglob("*") if p.is_file())
    return {"hardware": _hardware_cached(), "benchmarks": store.latest_benchmarks(),
            "counts": {"channels": len(store.list_channels()), "videos": len(store.list_videos(limit=1000)),
                       "jobs": len(jobs), "failed_jobs": sum(1 for j in jobs if j["state"] == "failed"),
                       "competitors": len(store.list_competitors()), "ideas": len(store.list_ideas())},
            "data_dir": str(store.data_dir), "data_size_gb": round(data_bytes / 1e9, 3),
            "youtube_quota": {"units_today": int(float(store.get_setting("YT_QUOTA_UNITS", "0") or 0)),
                              "date": store.get_setting("YT_QUOTA_DATE", ""), "default_limit": 10000},
            "free_disk_gb": round(_sh.disk_usage(str(store.data_dir)).free / 1e9, 1),
            "features": features()}


@app.get("/api/wizard")
def wizard_state():
    return {"done": store.feature("WIZARD_DONE", "0") == "1"}


@app.post("/api/wizard/complete")
def wizard_complete(request: Request):
    _check_token(request)
    # Skipping/completing the wizard must still leave a usable channel behind
    # (previously: skip with no channel → Settings form silently dead-ended).
    ch = store.ensure_default_channel()
    # Default unattended schedules (idempotent): research, production, snapshots.
    _ensure_default_schedules()
    store.set_feature("WIZARD_DONE", "1")
    return {"done": True}


# ---- studio editors ---------------------------------------------------------
@app.get("/api/jobs/{job_id}/script")
def job_script(job_id: str):
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    return {"script": (j.get("checkpoint") or {}).get("script"),
            "storyboard": (j.get("checkpoint") or {}).get("storyboard")}


class ScriptEditIn(BaseModel):
    scenes: list[dict]


@app.post("/api/jobs/{job_id}/script")
def edit_script(job_id: str, body: ScriptEditIn, request: Request):
    """Granular edit: only scenes whose narration/brief changed lose their
    cached audio/image assets. One typo ≠ full redo of the whole video."""
    _check_token(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    cp = dict(j.get("checkpoint") or {})
    old_scenes = {s.get("index"): s for s in (cp.get("storyboard") or [])}
    script = cp.get("script") or {}
    new_scenes = []
    for i, sc in enumerate(body.scenes):
        sc = dict(sc)
        sc.setdefault("index", i)
        new_scenes.append(sc)
    script["scenes"] = new_scenes
    from .pipeline import split_beats
    storyboard = split_beats(new_scenes, int((j.get("payload") or {}).get("beat_words") or 34))
    cp["script"] = script
    cp["storyboard"] = storyboard
    def _unchanged(idx, fields):
        old = old_scenes.get(idx)
        new = storyboard[idx] if idx < len(storyboard) else {}
        return old is not None and all((old.get(f) or "") == (new.get(f) or "") for f in fields)
    cp["scene_assets"] = [a for a in (cp.get("scene_assets") or [])
                          if _unchanged(a["index"], ["visual_brief", "image_prompt"])]
    cp["tts_assets"] = [a for a in (cp.get("tts_assets") or [])
                        if _unchanged(a["index"], ["narration"])]
    enh = cp.get("enhanced_prompts") or {}
    cp["enhanced_prompts"] = {k: v for k, v in enh.items()
                              if _unchanged(int(k), ["visual_brief", "image_prompt"]) if str(k).isdigit()}
    for k in ("stt_verify", "rendered_path", "qc"):
        cp.pop(k, None)
    store.update_job(job_id, checkpoint=cp, state="queued")
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return {"ok": True, "status": "requeued",
            "kept_images": len(cp["scene_assets"]), "kept_audio": len(cp["tts_assets"])}


@app.post("/api/jobs/{job_id}/scenes/{idx}/regen-image")
def regen_image(job_id: str, idx: int, request: Request):
    _check_token(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    cp = dict(j.get("checkpoint") or {})
    sb = cp.get("storyboard") or []
    if idx >= len(sb):
        raise HTTPException(404, "scene not found")
    from .providers import (get_image_provider, ProceduralImageProvider, get_upscaler, stable_seed,
                            sanitize_brief, clean_panel_edges, center_crop_image, scene_seed, matched_character)
    vdir = store.data_dir / "videos" / cp.get("video_id", "")
    img_path = vdir / f"scene_{idx:04d}.png"
    raw_path = vdir / f"scene_{idx:04d}_raw.png"
    provider = get_image_provider(store=store)
    _brand = (store.get_channel(j["channel_id"]) or {}).get("brand_json") or {}
    _prompt = (cp.get("enhanced_prompts_v2") or cp.get("enhanced_prompts") or {}).get(str(idx)) or sb[idx]["image_prompt"]
    _prompt = sanitize_brief(_prompt)
    _vid = store.get_video(cp.get("video_id", "")) or {}
    _res = (_vid.get("metadata") or {}).get("resolution") or "1280x720"
    try:
        _tw, _th = (int(x) for x in _res.lower().split("x"))
    except Exception:
        _tw, _th = 1280, 720
    _bible = cp.get("character_bible") or []
    _char = matched_character(_prompt, sb[idx].get("narration", ""), _bible)
    _prior = len([a for a in store.list_assets(cp.get("video_id", "")) if a.get("kind") == "image" and a.get("scene_index") == idx])
    _seed = scene_seed(cp.get("video_id", ""), idx, _char, _prior + 1)
    try:
        try:
            provider.generate(_prompt, raw_path, width=1152, height=648, seed=_seed)
        except TypeError:
            provider.generate(_prompt, raw_path, width=1152, height=648)
        center_crop_image(raw_path, 1024, 576)
        clean_panel_edges(raw_path)
        used = getattr(provider, "id", "diffusers")
        get_upscaler().upscale(raw_path, _tw, _th, img_path)
    except Exception:
        ProceduralImageProvider().generate(sb[idx]["image_prompt"], img_path, width=_tw, height=_th)
        used = "procedural-pillow (fallback)"
    # invalidate downstream render so a retry re-composites with the new image
    assets = [a for a in cp.get("scene_assets", []) if a.get("index") != idx]
    assets.append({"index": idx, "image": str(img_path), "provider": used})
    cp["scene_assets"] = assets
    for k in ("rendered_path", "qc"):
        cp.pop(k, None)
    store.update_job(job_id, checkpoint=cp, state="queued")
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return {"ok": True, "provider": used, "path": str(img_path), "rerendering": True}


@app.post("/api/jobs/{job_id}/scenes/{idx}/regen-audio")
def regen_audio(job_id: str, idx: int, request: Request):
    """Re-synthesize ONE scene's narration (voice fix without full redo)."""
    _check_token(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(404, "job not found")
    cp = dict(j.get("checkpoint") or {})
    sb = cp.get("storyboard") or []
    if idx >= len(sb):
        raise HTTPException(404, "scene not found")
    from .providers import get_tts_provider, MockTTSProvider
    ch = store.get_channel(j["channel_id"]) or {}
    brand = ch.get("brand_json") if isinstance(ch.get("brand_json"), dict) else {}
    provider = get_tts_provider(store=store, brand=brand or {})
    vdir = store.data_dir / "videos" / cp.get("video_id", "")
    audio_path = vdir / f"scene_{idx:04d}.wav"
    try:
        res = provider.synthesize(sb[idx]["narration"], audio_path)
        used = res.get("provider", getattr(provider, "id", "?"))
    except Exception:
        res = MockTTSProvider().synthesize(sb[idx]["narration"], audio_path)
        used = "mock-tone-tts (fallback)"
    audio_path = Path(res.get("path", audio_path))
    store.add_asset(cp.get("video_id", ""), "audio", str(audio_path), idx, {"provider": used, "regen": True})
    tts_assets = [a for a in cp.get("tts_assets", []) if a.get("index") != idx]
    tts_assets.append({"index": idx, "audio": str(audio_path), "duration_sec": res["duration_sec"], "provider": used})
    cp["tts_assets"] = tts_assets
    cp["tts_provider_used"] = used
    for k in ("rendered_path", "qc", "stt_verify"):
        cp.pop(k, None)
    store.update_job(job_id, checkpoint=cp, state="queued")
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return {"ok": True, "provider": used, "duration_sec": res["duration_sec"], "rerendering": True}


def _resolve_media(p: str | None) -> Path | None:
    if not p:
        return None
    path = Path(p)
    if path.exists():
        return path
    # legacy relative paths recorded before absolute normalization
    for cand in (path, store.data_dir / path, Path.cwd() / path):
        if cand.exists():
            return cand
    return None


class EstimateIn(BaseModel):
    target_minutes: float = 5.0
    resolution: str = "1280x720"
    beat_words: int = 34


@app.post("/api/estimate")
def estimate_ep(body: EstimateIn):
    from .estimate import estimate
    return estimate(store, body.target_minutes, body.resolution, body.beat_words)


@app.get("/api/events/stream")
async def events_stream():
    """SSE: enriched job snapshots every 2s. ASYNC generator — a sync one
    would pin a threadpool thread per connected tab forever (observed:
    headless screenshot browsers starved the API threadpool)."""
    import asyncio
    import json as _json
    from fastapi.responses import StreamingResponse

    def _eta(job):
        cp = job.get("checkpoint") or {}
        prog = cp.get("progress") or {}
        stage = cp.get("stage")
        stage_elapsed = max(0.0, _time.time() - float(cp.get("stage_started_at") or job.get("updated_at") or _time.time()))
        eta = eta_lo = eta_hi = None
        # current countable stage: own-rate extrapolated (skip first unit: includes model load)
        keymap = {"images": ("images_done", "images_total"), "tts": ("tts_done", "tts_total"),
                  "render": ("render_done", "render_total")}
        if stage in keymap:
            dk, tk = keymap[stage]
            done_n, total_n = prog.get(dk) or 0, prog.get(tk) or 0
            if total_n:
                if done_n >= 2:
                    rate = stage_elapsed / done_n
                    rem = rate * (total_n - done_n)
                else:
                    rem = stage_elapsed + (total_n - done_n) * 10
                eta = int(rem)
                eta_lo, eta_hi = int(rem * 0.8), int(rem * 1.3)
        # future stages via calibrated estimator priors
        try:
            from .estimate import estimate as _est
            payload = job.get("payload") or {}
            est = _est(store, float(payload.get("target_minutes") or 1.0),
                       str(payload.get("resolution") or "1280x720"))
            order = ["research", "script", "factcheck", "storyboard", "images", "tts", "stt_verify", "render", "qc", "thumbnail"]
            fut = 0.0; fut_hi = 0.0
            if stage in order:
                for sname in order[order.index(stage) + 1:]:
                    lohi = est["stages_sec"].get(sname, [0, 0])
                    fut += (lohi[0] + lohi[1]) / 2
                    fut_hi += lohi[1]
            if eta is not None:
                eta = int(eta + fut)
                eta_lo = int((eta_lo or eta) + fut * 0.8)
                eta_hi = int((eta_hi or eta) + fut_hi)
            elif stage:
                eta = int(fut); eta_lo = int(fut * 0.7); eta_hi = int(fut_hi)
        except Exception:
            pass
        elapsed = max(0.0, _time.time() - (job.get("created_at") or _time.time()))
        return {"id": job["id"], "state": job["state"], "stage": stage,
                "progress": prog, "elapsed_sec": round(elapsed), "eta_sec": eta,
                "eta_range": [eta_lo, eta_hi] if eta is not None else None,
                "updated_at": job.get("updated_at"), "topic": (job.get("payload") or {}).get("topic")}

    async def gen():
        last = None
        while True:
            snap = _json.dumps({"jobs": [_eta(j) for j in store.list_jobs(limit=10)]})
            if snap != last:
                yield f"data: {snap}\n\n"
                last = snap
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/activity")
def activity(limit: int = 100):
    return store.list_events(limit)


@app.get("/media/{video_id}/thumbnail_{n}.png")
def media_thumb_variant(video_id: str, n: int):
    v = store.get_video(video_id)
    thumbs = (v.get("metadata") or {}).get("thumbnails") or []
    f = _resolve_media(thumbs[n]) if 0 <= n < len(thumbs) else None
    if not f:
        raise HTTPException(404, "thumbnail variant not found")
    return FileResponse(f, media_type="image/png")


class ThumbPickIn(BaseModel):
    index: int


@app.post("/api/videos/{video_id}/thumbnail")
def pick_thumbnail(video_id: str, body: ThumbPickIn, request: Request):
    _check_token(request)
    v = store.get_video(video_id)
    if not v:
        raise HTTPException(404, "video not found")
    thumbs = (v.get("metadata") or {}).get("thumbnails") or []
    if not (0 <= body.index < len(thumbs)):
        raise HTTPException(404, "thumbnail variant not found")
    store.update_video(video_id, thumbnail_path=thumbs[body.index])
    return {"ok": True, "thumbnail_path": thumbs[body.index]}


@app.get("/media/{video_id}/scene_{idx}.png")
def media_scene(video_id: str, idx: int):
    for a in store.list_assets(video_id):
        if a["kind"] == "image" and a.get("scene_index") == idx:
            f = _resolve_media(a["path"])
            if f:
                return FileResponse(f, media_type="image/png")
    raise HTTPException(404, "scene image not found")


@app.get("/media/{video_id}/subs.ass")
def media_subs(video_id: str):
    v = store.get_video(video_id)
    if v and v.get("path"):
        f = Path(v["path"]).parent / "subs.ass"
        if f.exists():
            return FileResponse(f, media_type="text/plain")
    raise HTTPException(404, "subs not found")


@app.get("/api/voices")
def voices():
    from .providers import list_kokoro_voices
    mac = [{"id": "say:Samantha", "name": "Samantha", "provider": "say", "language": "American", "gender": "female"},
           {"id": "say:Daniel", "name": "Daniel", "provider": "say", "language": "British", "gender": "male"},
           {"id": "say:Karen", "name": "Karen", "provider": "say", "language": "Australian", "gender": "female"},
           {"id": "say:Alex", "name": "Alex", "provider": "say", "language": "American", "gender": "male"}]
    return {"kokoro": list_kokoro_voices(), "macos": mac}


@app.get("/api/music")
def music_library():
    mdir = store.data_dir / "music"
    mdir.mkdir(parents=True, exist_ok=True)
    tracks = []
    for p in sorted(mdir.iterdir()):
        if p.suffix.lower() in (".wav", ".mp3", ".ogg", ".m4a", ".flac"):
            note = ""
            side = p.with_suffix(p.suffix + ".license.json")
            if side.exists():
                try:
                    note = json.loads(side.read_text()).get("license_note", "")
                except Exception:
                    note = ""
            tracks.append({"name": p.name, "size_kb": p.stat().st_size // 1024, "license_note": note})
    from .render import MUSIC_MOODS
    return {"tracks": tracks, "generated_moods": list(MUSIC_MOODS),
            "note": "Generated beds are original synthesis (monetization-safe). Imported tracks: provenance is your responsibility."}


class MusicUploadIn(BaseModel):
    name: str
    data_b64: str
    license_note: str = ""


@app.post("/api/music/upload")
def music_upload(body: MusicUploadIn, request: Request):
    _check_token(request)
    import base64 as _b64
    from pathlib import Path as _P
    safe = _P(body.name).name
    if _P(safe).suffix.lower() not in (".wav", ".mp3", ".ogg", ".m4a", ".flac"):
        raise HTTPException(400, "unsupported audio extension")
    try:
        raw = _b64.b64decode(body.data_b64, validate=True)
    except Exception:
        raise HTTPException(400, "invalid base64 data")
    if len(raw) > 30 * 1024 * 1024:
        raise HTTPException(400, "file too large (max 30 MB)")
    mdir = store.data_dir / "music"
    mdir.mkdir(parents=True, exist_ok=True)
    dest = mdir / safe
    dest.write_bytes(raw)
    (mdir / (safe + ".license.json")).write_text(json.dumps(
        {"license_note": body.license_note, "source": "user-upload", "file": safe}))
    store.log_event("music_uploaded", f"Music track added: {safe}", actor="user")
    return {"ok": True, "name": safe, "size_kb": len(raw) // 1024}


class TtsPreviewIn(BaseModel):
    voice: str = "kokoro:af_heart"
    text: str = "Hello, this is a voice preview from YoVideo Maker."


@app.post("/api/tts/preview")
def tts_preview(body: TtsPreviewIn, request: Request):
    _check_token(request)
    from .providers import get_tts_provider
    pdir = store.data_dir / "previews"
    pdir.mkdir(parents=True, exist_ok=True)
    out = pdir / "preview.wav"
    provider = get_tts_provider(store=store, brand={"voice": body.voice})
    res = provider.synthesize(body.text, out)
    return {"ok": True, "provider": res.get("provider"), "url": "/media/preview.wav",
            "duration_sec": res.get("duration_sec")}


@app.get("/media/preview.wav")
def media_preview():
    f = store.data_dir / "previews" / "preview.wav"
    if not f.exists():
        raise HTTPException(404, "no preview yet")
    return FileResponse(f, media_type="audio/wav")


@app.get("/media/{video_id}/final.mp4")
def media_video(video_id: str):
    v = store.get_video(video_id)
    f = _resolve_media(v.get("path") if v else None)
    if not f:
        raise HTTPException(404, "no rendered file")
    return FileResponse(f, media_type="video/mp4")


@app.get("/media/{video_id}/thumbnail.png")
def media_thumb(video_id: str):
    v = store.get_video(video_id)
    f = _resolve_media(v.get("thumbnail_path") if v else None)
    if not f:
        raise HTTPException(404, "no thumbnail")
    return FileResponse(f, media_type="image/png")


if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

_WEB_DIST = BASE.parent / "apps" / "web" / "dist"
if (_WEB_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=_WEB_DIST / "assets"), name="assets")


@app.get("/favicon.ico")
def favicon():
    svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%235b8cff'/><path d='M35 28 L78 50 L35 72 Z' fill='white'/></svg>"
    return Response(svg, media_type="image/svg+xml")


@app.get("/")
def root():
    # no-store: a rebuilt frontend must never be masked by a stale cached shell
    idx = _WEB_DIST / "index.html"
    if idx.exists():
        return FileResponse(idx, headers={"Cache-Control": "no-store"})
    idx = STATIC / "index.html"
    return FileResponse(idx, headers={"Cache-Control": "no-store"}) if idx.exists() else JSONResponse({"app": "YoVideo Maker", "ui": "missing"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("STUDIO_HOST", "127.0.0.1"),
                port=int(os.environ.get("STUDIO_PORT", "8765")), log_config=LOG_CONFIG)
