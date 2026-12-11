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


class Autopilot:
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
            clusters = research_engine.topic_clusters(vids, top_n=3)
            for c in clusters:
                topic = f"How {c['term']} works explained for beginners"
                rep = research_engine.deep_research_report(topic, ch.get("niche", ""), "rss-import", vids, None, 10.0)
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
            job = self.store.create_job(channel_id, "produce_video", {
                "topic": idea["topic"], "niche": "", "target_minutes": 10.0,
                "force": False, "autopilot": True, "deep_score": idea.get("score")},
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
    def tick(self, pipeline_run=None) -> dict:
        out = {}
        if self.store.feature("AUTOPILOT_ENABLED", "0") != "1":
            return {"autopilot": "disabled"}
        now = time.time()
        for ch in self.store.list_channels():
            for sched in self.store.list_schedules(ch["id"]):
                if not sched.get("enabled"):
                    continue
                kind = sched["kind"]
                cfg = sched.get("config") or {}
                interval = float(cfg.get("interval_hours", 48))
                if not is_due(sched.get("last_run_at"), interval, now):
                    continue
                self.store.touch_schedule(sched["id"])  # claim BEFORE work (idempotent)
                try:
                    if kind == "research":
                        out[f"research:{ch['id']}"] = self.research_cycle(ch["id"])
                    elif kind == "snapshots":
                        out[f"snapshots:{ch['id']}"] = self.snapshot_cycle(ch["id"])
                    elif kind == "production" and pipeline_run is not None:
                        out[f"production:{ch['id']}"] = self.production_cycle(ch["id"], pipeline_run)
                except Exception as e:
                    out[f"{kind}:{ch['id']}"] = {"error": str(e)}
        return out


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
