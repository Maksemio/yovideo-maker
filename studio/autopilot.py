"""Autopilot scheduler + learning loop (WS5).

Tick-based and idempotent: each schedule kind has a last_run_at; cycles are
claimed by touching the row BEFORE work starts, so sleep/restart can never
duplicate a production run. Assisted-by-default: AUTOPILOT_ENABLED gates
production; AUTO_UPLOAD/VISIBILITY (publishing.py) gate publication.
"""
from __future__ import annotations

import threading
import time

from . import research_engine


def is_due(last_run_at: float | None, interval_hours: float, now: float | None = None) -> bool:
    now = now or time.time()
    if last_run_at is None:
        return True
    return (now - last_run_at) >= interval_hours * 3600


def _weekly_target(now: float, weekday: int = 0, hour: int = 9, minute: int = 0) -> float:
    """Epoch of the most recent (weekday,hour:minute) local time ≤ now. Mon=0..Sun=6 (weekday() convention)."""
    import datetime as _dt
    lt = _dt.datetime.fromtimestamp(now)
    days_back = (lt.weekday() - weekday) % 7
    cand = (lt - _dt.timedelta(days=days_back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cand.timestamp() > now:
        cand -= _dt.timedelta(days=7)
    return cand.timestamp()


def _weekdays_recent_slot(now: float, weekdays: list[int], hour: int, minute: int = 0) -> float | None:
    """Most recent selected-weekday slot ≤ now (local), or None if no valid days."""
    import datetime as _dt
    days = {d for d in weekdays if isinstance(d, int) and 0 <= d <= 6}
    if not days:
        return None
    lt = _dt.datetime.fromtimestamp(now)
    for back in range(8):
        d = lt - _dt.timedelta(days=back)
        if d.weekday() in days:
            cand = d.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()
            if cand <= now:
                return cand
    return None


def _weekdays_next_slot(now: float, weekdays: list[int], hour: int, minute: int = 0) -> float | None:
    """First selected-weekday slot strictly after now."""
    import datetime as _dt
    days = {d for d in weekdays if isinstance(d, int) and 0 <= d <= 6}
    if not days:
        return None
    lt = _dt.datetime.fromtimestamp(now)
    for fwd in range(8):
        d = lt + _dt.timedelta(days=fwd)
        if d.weekday() in days:
            cand = d.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()
            if cand > now:
                return cand
    return None


def _weekdays_due(cfg: dict, last_run_at: float | None, now: float) -> bool:
    """Multi-weekday mode: due when a selected weekday's slot has passed
    since the last run (never-run: due at today's slot if today is selected)."""
    import datetime as _dt
    days = [d for d in (cfg.get("weekdays") or [0]) if isinstance(d, int) and 0 <= d <= 6]
    if not days:
        return False
    hr, mn = int(cfg.get("hour", 18)), int(cfg.get("minute", 0))
    if last_run_at is None:
        lt = _dt.datetime.fromtimestamp(now)
        slot = lt.replace(hour=hr, minute=mn, second=0, microsecond=0).timestamp()
        return lt.weekday() in set(days) and now >= slot
    recent = _weekdays_recent_slot(now, days, hr, mn)
    return recent is not None and last_run_at < recent


def _cycle_next(cfg: dict, last_run_at: float | None, now: float) -> float:
    """Next run epoch for the single 'cycle' schedule.
    Modes: weekdays {weekdays:[0..6], hour, minute}; weekly {weekday, hour};
    interval {interval_days: N, hour, minute} = every N days at HH:MM local."""
    import datetime as _dt
    cfg = cfg or {}
    if cfg.get("mode") == "weekdays":
        if _weekdays_due(cfg, last_run_at, now):
            return now
        nxt = _weekdays_next_slot(now, list(cfg.get("weekdays") or [0]), int(cfg.get("hour", 18)), int(cfg.get("minute", 0)))
        return nxt if nxt is not None else now + 86400
    if cfg.get("mode") == "weekly":
        wd, hr, mn = int(cfg.get("weekday", 0)), int(cfg.get("hour", 9)), int(cfg.get("minute", 0))
        nxt = _weekly_target(now, wd, hr, mn)
        if last_run_at is not None and last_run_at >= nxt:
            nxt += 7 * 86400
        elif nxt <= now and last_run_at is not None:
            nxt += 7 * 86400
        return nxt
    days = max(1, int(cfg.get("interval_days", 2)))
    hour = int(cfg.get("hour", 18)); minute = int(cfg.get("minute", 0))
    lt = _dt.datetime.fromtimestamp(now)
    if last_run_at is None:
        cand = lt.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return cand.timestamp() if cand.timestamp() > now else cand.timestamp() + 86400
    last_dt = _dt.datetime.fromtimestamp(last_run_at)
    cand = (last_dt + _dt.timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    cts = cand.timestamp()
    if cts <= last_run_at:
        cts += days * 86400
    return cts


def schedule_due(cfg: dict, last_run_at: float | None, now: float | None = None) -> bool:
    now = now or time.time()
    cfg = cfg or {}
    if cfg.get("mode") == "weekdays":
        return _weekdays_due(cfg, last_run_at, now)
    if "interval_days" in cfg or cfg.get("mode") == "cycle":
        if last_run_at is None:
            import datetime as _dt
            lt = _dt.datetime.fromtimestamp(now)
            slot = lt.replace(hour=int(cfg.get("hour", 18)), minute=int(cfg.get("minute", 0)), second=0, microsecond=0).timestamp()
            return now >= slot
        return now >= _cycle_next(cfg, last_run_at, now)
    if cfg.get("mode") == "weekly":
        if last_run_at is None:
            return True
        return last_run_at < _weekly_target(now, int(cfg.get("weekday", 0)), int(cfg.get("hour", 9)), int(cfg.get("minute", 0)))
    return is_due(last_run_at, float(cfg.get("interval_hours", 48)), now)


def next_run_at(cfg: dict, last_run_at: float | None, now: float | None = None) -> float | None:
    now = now or time.time()
    cfg = cfg or {}
    if cfg.get("mode") == "weekdays" or "interval_days" in cfg or cfg.get("mode") == "cycle":
        return _cycle_next(cfg, last_run_at, now)
    if cfg.get("mode") == "weekly":
        wd, hr, mn = int(cfg.get("weekday", 0)), int(cfg.get("hour", 9)), int(cfg.get("minute", 0))
        nxt = _weekly_target(now, wd, hr, mn)
        if nxt <= now:
            nxt += 7 * 86400
        if last_run_at is not None and last_run_at >= _weekly_target(now, wd, hr, mn):
            return nxt
        return now if last_run_at is None else nxt
    interval = float(cfg.get("interval_hours", 48)) * 3600
    if last_run_at is None:
        return now
    return last_run_at + interval


CYCLE_INFO = {
    "cycle": ("Full auto cycle", "Research → make the best video → review results. One schedule runs everything."),
    "research": ("Research", "Studies competitors and finds your next video ideas automatically."),
    "production": ("Production", "Makes the best queued video, quality-checks it, then uploads or exports it."),
    "snapshots": ("Review", "Checks how published videos perform (24 h / 7 d / 14 d / 30 d) and learns from results."),
}


class Autopilot:
    _tick_lock = threading.Lock()  # class-level: background + endpoint instances share it

    def __init__(self, store):
        self.store = store

    # ------------------------------------------------------------- cycles -
    def research_cycle(self, channel_id: str) -> dict:
        """Poll every competitor RSS feed; refresh topic clusters; auto-create
        ideas from clusters so the queue can't silently starve."""
        results = []
        for comp in self.store.list_competitors(channel_id):
            results.append(research_engine.poll_competitor_rss(self.store, comp))
        created = 0
        try:
            vids = self.store.list_competitor_videos(channel_id)
            ch = self.store.get_channel(channel_id) or {}
            # own-history for scoring feedback (real views from snapshots)
            own_rows = []
            try:
                own_rows = research_engine.analyze_performance(
                    self.store.list_videos(limit=200), self.store.list_snapshots())["videos"]
            except Exception:
                own_rows = []
            # phrase-based topics (preserve real competitor topics) + cluster fallback, deduped
            phrases = research_engine.topic_phrases(vids, top_n=3)
            seeds = [f"The mystery of {p['phrase']}" for p in phrases]
            if not seeds:
                seeds = [f"How {c['term']} works explained for beginners"
                         for c in research_engine.topic_clusters(vids, top_n=3)]
            existing_topics = {i.get("topic", "") for i in self.store.list_ideas(channel_id)}
            existing_topics |= {(v.get("topic") or "") for v in self.store.list_videos(limit=200)}
            for topic in seeds:
                if topic in existing_topics:
                    continue  # already queued/produced — never duplicate
                rep = research_engine.deep_research_report(topic, ch.get("niche", ""), "rss-import", vids, own_rows, 10.0)
                self.store.add_research_report(channel_id, topic, "rss-import", rep)
                if rep["score"] >= 55:
                    self.store.add_idea(channel_id, topic, rep["score"], rep)
                    created += 1
            if created == 0:
                self.store.log_event("research_starvation",
                                     "Research cycle produced no qualifying ideas (queue may starve)",
                                     channel_id=channel_id, actor="autopilot")
        except Exception as e:
            self.store.log_event("research_error", f"Research cycle error: {e}", channel_id=channel_id, actor="autopilot")
        return {"cycle": "research", "competitors": len(results),
                "ok": sum(1 for r in results if r.get("ok")), "ideas_created": created, "results": results}

    def snapshot_cycle(self, channel_id: str) -> dict:
        """Create due checkpoints (24h/7d/14d/30d) per published video.
        With YouTube connected these carry REAL stats (Data API); otherwise
        they are honestly labelled local placeholders."""
        now = time.time()
        created = 0
        checkpoints = [("24h", 24), ("7d", 7 * 24), ("14d", 14 * 24), ("30d", 30 * 24)]
        existing = {(s["video_id"], s["checkpoint"]) for s in self.store.list_snapshots()}
        # optional real stats, fetched once
        api_stats: dict = {}
        try:
            from .publishing import YouTubeProvider
            _yt = YouTubeProvider(self.store)
            if _yt.connected():
                ext_ids = {}
                for rec in self.store.list_publish_records():
                    if rec["status"] == "uploaded" and rec.get("external_id"):
                        ext_ids[rec["external_id"]] = rec["video_id"]
                if ext_ids:
                    by_ext = _yt.fetch_video_stats(list(ext_ids.keys()))
                    api_stats = {ext_ids[e]: s for e, s in by_ext.items() if e in ext_ids}
        except Exception:
            api_stats = {}
        for v in self.store.list_videos(limit=500):
            if v.get("channel_id") not in (None, channel_id):
                continue
            # checkpoints are timed from PUBLISH time (published_at or first
            # publish record); unpublished videos get NO placeholder snapshots.
            born = v.get("published_at")
            if not born:
                recs = [r for r in self.store.list_publish_records(v["id"]) if r["status"] in ("uploaded", "simulated")]
                born = recs[0]["created_at"] if recs else None
            if not born:
                continue
            for name, hrs in checkpoints:
                if now - born >= hrs * 3600 and (v["id"], name) not in existing:
                    real = api_stats.get(v["id"])
                    if real:
                        self.store.add_snapshot(v["id"], name, real, source="youtube-analytics-api")
                    else:
                        self.store.add_snapshot(v["id"], name,
                                                {"status_at_checkpoint": v.get("status"),
                                                 "quality_score": v.get("quality_score"),
                                                 "note": "no external metrics source connected/imported for this checkpoint"},
                                            source="autopilot-local")
                    created += 1
        return {"cycle": "snapshots", "created": created}

    def production_cycle(self, channel_id: str, pipeline_run) -> dict:
        """Pick the best queued idea (score>=55) or the configured fallback
        topics, produce it, then publish/export per toggles."""
        ideas = [i for i in self.store.list_ideas(channel_id) if i.get("status") == "queued"]
        ideas.sort(key=lambda i: -(i.get("score") or 0))
        if not ideas:
            try:
                self.store.log_event("idea_starvation", "No queued ideas — run Research or add ideas manually",
                                     channel_id=channel_id, actor="autopilot")
            except Exception:
                pass
        from .publishing import publish_video
        for idea in ideas:
            if (idea.get("score") or 0) < 55:
                continue
            _ch = self.store.get_channel(channel_id) or {}
            job = self.store.create_job(channel_id, "produce_video", {
                "topic": idea["topic"], "niche": _ch.get("niche") or "", "target_minutes": 10.0,
                "force": False, "autopilot": True, "deep_score": idea.get("score"),
                "research_context": idea.get("report") or {}},
                idempotency_key=f"autopilot-{idea['id']}")
            self.store.update_idea_status(idea["id"], "producing")
            try:
                result = pipeline_run(job["id"])
            except Exception as e:
                # retry next cycle (schedule was already claimed, so no hot loop);
                # idea returns to queued instead of stranding in "producing".
                self.store.update_idea_status(idea["id"], "queued")
                return {"cycle": "production", "idea_id": idea["id"], "job_id": job["id"],
                        "result_status": "error", "error": str(e)[:300]}
            self.store.update_idea_status(idea["id"], "produced" if result.get("status") == "done" else "failed")
            pub = None
            if result.get("status") == "done" and result.get("video_id"):
                v = self.store.get_video(result["video_id"])
                if v:
                    pub = publish_video(self.store, v)
            return {"cycle": "production", "idea_id": idea["id"], "job_id": job["id"],
                    "result_status": result.get("status"), "publish": pub}
        return {"cycle": "production", "skipped": "no queued idea >= 55 (quality over frequency) — see Activity for starvation alerts"}

    # -------------------------------------------------------------- tick --
    def run_one(self, sched: dict, channel_id: str, pipeline_run=None) -> dict:
        kind = sched["kind"]
        if kind == "cycle":
            return self.run_full_cycle(channel_id, pipeline_run)
        if kind == "research":
            return self.research_cycle(channel_id)
        if kind == "snapshots":
            return self.snapshot_cycle(channel_id)
        if kind == "production" and pipeline_run is not None:
            return self.production_cycle(channel_id, pipeline_run)
        return {"skipped": f"no runner for {kind}"}

    def run_full_cycle(self, channel_id: str, pipeline_run=None) -> dict:
        """The one-schedule flow: research → production → review, in order."""
        out: dict = {}
        try:
            out["research"] = self.research_cycle(channel_id)
        except Exception as e:
            out["research"] = {"error": str(e)}
        try:
            out["production"] = self.production_cycle(channel_id, pipeline_run) if pipeline_run else {"skipped": "no pipeline"}
        except Exception as e:
            out["production"] = {"error": str(e)}
        try:
            out["snapshots"] = self.snapshot_cycle(channel_id)
        except Exception as e:
            out["snapshots"] = {"error": str(e)}
        return {"cycle": "full", **out}

    def status(self, channel_id: str) -> dict:
        now = time.time()
        schedules = []
        next_prod = None
        for s in self.store.list_schedules(channel_id):
            cfg = s.get("config") or {}
            nxt = next_run_at(cfg, s.get("last_run_at"), now) if s.get("enabled") else None
            if s["kind"] in ("production", "cycle") and nxt:
                if next_prod is None or nxt < next_prod:
                    next_prod = nxt
            schedules.append({**s, "label": CYCLE_INFO.get(s["kind"], (s["kind"], ""))[0],
                              "description": CYCLE_INFO.get(s["kind"], ("", ""))[1],
                              "next_run_at": nxt})
        ideas = [i for i in self.store.list_ideas(channel_id) if i.get("status") == "queued"]
        best = max(ideas, key=lambda i: i.get("score") or 0) if ideas else None
        learning = {}
        try:
            from .research_engine import analyze_performance
            analysis = analyze_performance(self.store.list_videos(limit=200), self.store.list_snapshots())
            with_views = [v for v in analysis["videos"] if v.get("latest_views") is not None]
            learning = {
                "best_video": (max(with_views, key=lambda v: v["latest_views"]) if with_views else None),
                "weakest_video": (min(with_views, key=lambda v: v["latest_views"]) if with_views else None),
                "insights": analysis["insights"][:3],
                "videos_tracked": len(analysis["videos"]),
            }
        except Exception:
            pass
        exps = self.store.list_experiments(channel_id)
        return {"enabled": self.store.feature("AUTOPILOT_ENABLED", "0") == "1",
                "schedules": schedules,
                "next_production_at": next_prod,
                "queue": {"ideas_queued": len(ideas),
                          "best_idea": ({"topic": best["topic"], "score": best.get("score")} if best else None)},
                "learning": learning,
                "experiments_decided": sum(1 for e in exps if e.get("decision"))}

    def tick(self, pipeline_run=None, force: bool = False) -> dict:
        """Run due cycles — or, with force=True (the 'Do all steps now' button),
        EVERY enabled cycle regardless of schedule, in research→production→review
        order so freshly researched ideas can be produced immediately.
        Lock-guarded: a second concurrent tick returns {busy} instead of
        double-running productions."""
        if not self._tick_lock.acquire(blocking=False):
            return {"busy": True, "note": "cycles already running — watch the cards update"}
        try:
            return self._tick_locked(pipeline_run, force)
        finally:
            self._tick_lock.release()

    def _tick_locked(self, pipeline_run=None, force: bool = False) -> dict:
        out = {}
        if self.store.feature("AUTOPILOT_ENABLED", "0") != "1" and not force:
            return {"autopilot": "disabled"}
        if self.store.feature("AUTOPILOT_ENABLED", "0") != "1" and force:
            # explicit user command overrides the enabled flag for this run only
            out["_note"] = "autopilot is OFF — running once because you pressed Do all steps now"
        now = time.time()
        order = {"cycle": 0, "research": 1, "production": 2, "snapshots": 3}
        for ch in self.store.list_channels():
            scheds = sorted(self.store.list_schedules(ch["id"]), key=lambda s: order.get(s["kind"], 9))
            # One-schedule simplicity: a 'cycle' schedule supersedes legacy per-kind ones
            has_cycle = any(s["kind"] == "cycle" and s.get("enabled") for s in scheds)
            for sched in scheds:
                if not sched.get("enabled"):
                    continue
                if has_cycle and sched["kind"] != "cycle":
                    continue
                kind = sched["kind"]
                cfg = sched.get("config") or {}
                if not force and not schedule_due(cfg, sched.get("last_run_at"), now):
                    continue
                self.store.touch_schedule(sched["id"])  # claim BEFORE work (idempotent)
                try:
                    result = self.run_one(sched, ch["id"], pipeline_run)
                    out[f"{kind}:{ch['id']}"] = result
                    outcome = self._friendly_outcome(kind, result)
                except Exception as e:
                    out[f"{kind}:{ch['id']}"] = {"error": str(e)}
                    outcome = f"error: {e}"[:300]
                # persist outcome for the UI (last outcome per schedule)
                try:
                    cfg2 = {**cfg, "_last_outcome": outcome, "_last_at": round(now, 1)}
                    self.store.upsert_schedule(ch["id"], kind, cfg2, enabled=bool(sched.get("enabled")))
                except Exception:
                    pass
                try:
                    self.store.log_event(f"cycle_{kind}", f"{kind}: {outcome}",
                                         channel_id=ch["id"], actor="autopilot" if not force else "user")
                except Exception:
                    pass
        return out

    @staticmethod
    def _friendly_outcome(kind: str, result: dict) -> str:
        if not isinstance(result, dict):
            return str(result)[:200]
        if kind == "cycle":
            parts = []
            r = result.get("research") or {}
            p = result.get("production") or {}
            s = result.get("snapshots") or {}
            if r.get("ideas_created") is not None:
                parts.append(f"studied {r.get('competitors', 0)} competitor(s), {r.get('ideas_created', 0)} new idea(s)")
            if p.get("skipped"):
                parts.append("no video to make yet (no idea scored high enough)")
            elif p.get("result_status") == "done":
                parts.append("video made ✓")
            if s.get("created") is not None:
                parts.append(f"reviewed results ({s.get('created', 0)} checkpoints)")
            return "; ".join(parts)[:300] or str(result)[:200]
        if kind == "research":
            return (f"studied {result.get('competitors', 0)} competitor(s), "
                    f"created {result.get('ideas_created', 0)} new idea(s)")
        if kind == "production":
            if result.get("skipped"):
                return f"nothing to make yet — {result['skipped']}"
            pub = (result.get("publish") or {}).get("status", "")
            return f"video made (job {result.get('job_id','')[:6]}), publish: {pub or '—'}"
        if kind == "snapshots":
            return f"reviewed results, {result.get('created', 0)} new checkpoint(s)"
        return str(result)[:200]


def start_background(store, pipeline_run, interval_sec: float = 60.0) -> threading.Thread:
    ap = Autopilot(store)
    def loop():
        while True:
            try:
                ap.tick(pipeline_run)
            except Exception:
                pass
            time.sleep(interval_sec)
    t = threading.Thread(target=loop, daemon=True, name="autopilot-scheduler")
    t.start()
    return t
