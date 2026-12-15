"""Autopilot scheduler + learning loop (WS5).

Tick-based and idempotent: each schedule kind has a last_run_at, stamped only
AFTER a recorded attempt (a crashed cycle retries next tick, never silently
waits a full interval). A cycle always attempts a video (guaranteed-attempt
fallback topics), and every failure is logged — never swallowed.
AUTOPILOT_ENABLED (master switch) and the per-schedule enabled flag are kept
in sync by the API/storage layer (see server.py set_feature/upsert_schedule).
"""
from __future__ import annotations

import logging
import threading
import time

from . import research_engine

logger = logging.getLogger("yovideo.autopilot")

# Scheduler heartbeat, surfaced via /api/health + /api/autopilot/status so a
# dead/stuck scheduler is VISIBLE instead of silently doing nothing.
SCHEDULER_STATE: dict = {"last_tick_at": 0.0, "last_error": "", "ticks": 0, "note": "", "thread_alive": False}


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
    # Anchor to the scheduled SLOT DATE, not the finish time: a run finishing
    # after midnight must still catch today's slot (old math skipped a day).
    last_dt = _dt.datetime.fromtimestamp(last_run_at)
    base_date = last_dt.date()
    if last_dt.hour * 60 + last_dt.minute < hour * 60 + minute:
        base_date = base_date - _dt.timedelta(days=1)  # finished before today's slot: next is base+days
    for fwd in range(0, days + 2):
        d = base_date + _dt.timedelta(days=fwd)
        if (d - base_date).days % days != 0:
            continue
        cand = _dt.datetime(d.year, d.month, d.day, hour, minute).timestamp()
        if cand > last_run_at and fwd > 0:
            return cand
    return last_run_at + days * 86400


def schedule_due(cfg: dict, last_run_at: float | None, now: float | None = None) -> bool:
    now = now or time.time()
    cfg = cfg or {}
    _retry_at = cfg.get("_retry_at")
    if _retry_at and now < float(_retry_at):
        return False  # transient-failure backoff: slot NOT consumed, retry later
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
    def _channel_profile(self, channel_id: str) -> dict:
        try:
            raw = self.store.feature(f"CHANNEL_PROFILE:{channel_id}", "")
            return research_engine.json.loads(raw) if raw else {}
        except Exception:
            return {}

    def _brief_story(self, channel_id: str, niche: str, existing_topics, attempt: int) -> dict | None:
        """Creative-brief story generation (Orbit-of-Whispers style channels):
        rotates the brief's story categories, invents a new planet + mystery.
        Records the type used so the next cycle rotates away from it."""
        if not research_engine.is_brief_channel(niche):
            return None
        try:
            _used_raw = self.store.feature(f"STORY_TYPES_USED:{channel_id}", "[]")
            _used = research_engine.json.loads(_used_raw or "[]")
        except Exception:
            _used = []
        story = research_engine.brief_story_topic(niche, existing_topics, _used, attempt=attempt)
        if story.get("story_type"):
            _used.append(story["story_type"])
            try:
                self.store.set_feature(f"STORY_TYPES_USED:{channel_id}", research_engine.json.dumps(_used[-24:]))
            except Exception:
                pass
        return story

    def research_cycle(self, channel_id: str) -> dict:
        """Discover competitors (weekly) + poll RSS + refresh API stats;
        auto-create ideas from evidence-ranked seeds."""
        results = []
        # Fresh profile BEFORE scoring (learning from the last cycle applies now)
        try:
            _prof_now = research_engine.compute_channel_profile(
                self.store.list_videos(limit=200), self.store.list_snapshots())
            if _prof_now.get("videos_analyzed"):
                self.store.set_feature(f"CHANNEL_PROFILE:{channel_id}", research_engine.json.dumps(_prof_now))
        except Exception as e:
            logger.warning("pre-research profile refresh failed: %s", e)
        # Weekly auto-discovery (quota-guarded inside): zero competitors is
        # no longer a permanent blind spot.
        try:
            _ch0 = self.store.get_channel(channel_id) or {}
            _last_disc = float(self.store.feature(f"LAST_DISCOVERY:{channel_id}", "0") or 0)
            if time.time() - _last_disc > 6 * 86400:
                _added = research_engine.discover_competitors(self.store, channel_id, _ch0.get("niche", ""))
                if _added is not None:  # None = quota-skipped; retry next cycle, don't stamp
                    self.store.set_feature(f"LAST_DISCOVERY:{channel_id}", str(time.time()))
                if _added:
                    results.append({"discovered": len(_added)})
        except Exception as e:
            logger.warning("competitor discovery failed: %s", e)
        for comp in self.store.list_competitors(channel_id):
            results.append(research_engine.poll_competitor_rss(self.store, comp))
        # API-tier stats refresh: real views/likes -> velocity & breakouts
        try:
            research_engine.refresh_competitor_stats(self.store, channel_id)
        except Exception as e:
            logger.warning("competitor stats refresh failed: %s", e)
        created = 0
        try:
            vids = self.store.list_competitor_videos(channel_id)
            ch = self.store.get_channel(channel_id) or {}
            # own-history for scoring feedback (real views from snapshots)
            own_rows = []
            try:
                own_rows = research_engine.analyze_performance(
                    self.store.list_videos(limit=200), self.store.list_snapshots())["videos"]
            except Exception as e:
                logger.warning("analyze_performance failed: %s", e)
                own_rows = []
            # Evidence-ranked seeds: competitor BREAKOUTS (views/day vs their
            # channel median) outrank raw phrase frequency.
            _vel = research_engine.competitor_velocity(vids) if vids else {"breakouts": []}
            _breakout_titles = [b.get("title", "") for b in (_vel.get("breakouts") or [])]
            phrases = research_engine.topic_phrases(vids, top_n=6)
            _phrase_words = lambda ph: set(ph.lower().split())
            # Niche-relevance gate: a discovered channel in another language/
            # genre must not poison seeds ("movie kannada" for a sci-fi channel)
            _niche_words = research_engine._content_words(ch.get("niche", ""))
            def _relevant(text):
                return len(_phrase_words(text) & _niche_words) >= 1
            phrases = [p for p in phrases if _relevant(p["phrase"])]
            phrases.sort(key=lambda p: -max([b.get("multiple", 0) for b in (_vel.get("breakouts") or [])
                                             if _phrase_words(p["phrase"]) & research_engine._content_words(b.get("title", ""))] or [0]))
            seeds = [f"The mystery of {p['phrase']}" for p in phrases[:3]]
            _bo_relevant = [t for t in _breakout_titles if len(_phrase_words(t) & _niche_words) >= 2]
            if _bo_relevant and research_engine.is_fiction_text(ch.get("niche", "")):
                _bo_seed = f"The mystery of {_bo_relevant[0]}" if len(_bo_relevant[0]) < 90 else None
                if _bo_seed and _bo_seed not in seeds:
                    seeds.insert(0, _bo_seed)
            if not seeds:
                seeds = [f"How {c['term']} works explained for beginners"
                         for c in research_engine.topic_clusters(vids, top_n=3)]
            existing_topics = {i.get("topic", "") for i in self.store.list_ideas(channel_id)}
            existing_topics |= {(v.get("topic") or "") for v in self.store.list_videos(limit=200)}
            scored: list[tuple] = []  # (topic, report) for NEW topics below the 55 bar
            for topic in seeds:
                if topic in existing_topics:
                    continue  # already queued/produced — never duplicate
                rep = research_engine.deep_research_report(topic, ch.get("niche", ""), "rss-import", vids, own_rows, 10.0, profile=self._channel_profile(channel_id))
                self.store.add_research_report(channel_id, topic, "rss-import", rep)
                if rep["score"] >= 55:
                    self.store.add_idea(channel_id, topic, rep["score"], rep)
                    created += 1
                else:
                    scored.append((topic, rep))
            fallback = None
            if created == 0:
                # GUARANTEED ATTEMPT: a cycle must never silently produce
                # nothing. Fall back to the best below-bar candidate (or a
                # niche-derived topic when there is no competitor data at
                # all) — clearly labelled, scored honestly.
                if scored:
                    topic, rep = max(scored, key=lambda t: t[1].get("score") or 0)
                else:
                    # Brief-driven story (creative-director mode) when the
                    # channel niche is a full creative brief; else niche-native.
                    _story = self._brief_story(channel_id, ch.get("niche", ""), existing_topics, len(existing_topics)) \
                        or research_engine.niche_story_topic(
                            ch.get("niche", ""), existing_topics, attempt=len(existing_topics))
                    topic = _story["title"]
                    if topic in existing_topics:
                        topic = topic + " — a new angle"
                    rep = research_engine.deep_research_report(topic, ch.get("niche", ""), "rss-import", vids, own_rows, 10.0, profile=self._channel_profile(channel_id))
                    rep = {**rep, "premise": _story.get("premise", ""), "fiction": _story.get("fiction", False),
                           "story_type": _story.get("story_type"), "planet": _story.get("planet")}
                    self.store.add_research_report(channel_id, topic, "rss-import", rep)
                rep = {**rep, "fallback": True,
                       "note": "Below the 55 quality bar (or no competitor data) — queued anyway so the cycle always attempts a video. Score kept honest in the report."}
                self.store.add_idea(channel_id, topic, rep.get("score", 0), rep)
                created += 1
                fallback = topic
                self.store.log_event("research_fallback",
                                     f"Research fallback idea queued (best available, score {rep.get('score')}): {topic}",
                                     channel_id=channel_id, actor="autopilot")
            _polls = [r for r in results if isinstance(r, dict) and "ok" in r]
            return {"cycle": "research", "competitors": len(results),
                    "ok": sum(1 for r in results if r.get("ok")), "ideas_created": created,
                    "poll_failed": bool(_polls) and all(not r.get("ok") for r in _polls),
                    "fallback_idea": fallback, "results": results}
        except Exception as e:
            logger.exception("research cycle crashed")
            self.store.log_event("research_error", f"Research cycle error: {e}", channel_id=channel_id, actor="autopilot")
            return {"cycle": "research", "competitors": len(results),
                    "ok": sum(1 for r in results if r.get("ok")), "ideas_created": created, "error": str(e), "results": results}

    def snapshot_cycle(self, channel_id: str) -> dict:
        """Create due checkpoints (24h/7d/14d/30d) per published video.
        With YouTube connected these carry REAL stats (Data API); otherwise
        they are honestly labelled local placeholders."""
        now = time.time()
        created = 0
        # Immediate checkpoints first (0h/1h/6h): the auto-study dashboard must
        # show views/CTR within the hour of publishing, not a day later.
        checkpoints = [("0h", 0), ("1h", 1), ("6h", 6), ("24h", 24), ("7d", 7 * 24), ("14d", 14 * 24), ("30d", 30 * 24)]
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
                    # CTR/retention per video (what packaging actually learns from)
                    from .publishing import AnalyticsBlocked
                    _analytics_blocked = False
                    for _ext, _vid in ext_ids.items():
                        try:
                            _an = _yt.fetch_own_video_analytics(_ext)
                            if _an:
                                api_stats[_vid] = {**(api_stats.get(_vid) or {}), **_an}
                                for _snap in self.store.list_snapshots(_vid):
                                    # Only backfill mature checkpoints: stamping a
                                    # 30-day cumulative metric into 0h/1h would corrupt them.
                                    # (CTR no longer exists in the Analytics API —
                                    # AVD is the backfill trigger now.)
                                    if _snap.get("checkpoint") in ("24h", "7d", "14d", "30d") \
                                            and (_snap.get("metrics") or {}).get("avg_view_duration_sec") is None \
                                            and _an.get("avg_view_duration_sec") is not None:
                                        self.store.update_snapshot_metrics(_vid, _snap["checkpoint"], _an)
                        except AnalyticsBlocked as _ab:
                            _analytics_blocked = True
                            _today = time.strftime("%Y-%m-%d")
                            if self.store.get_setting("YT_ANALYTICS_ERROR_DATE", "") != _today:
                                self.store.set_setting("YT_ANALYTICS_ERROR", str(_ab)[:300])
                                self.store.set_setting("YT_ANALYTICS_ERROR_DATE", _today)
                                self.store.log_event("analytics_blocked", f"YouTube Analytics unavailable: {_ab}",
                                                     channel_id=channel_id, actor="autopilot")
                        except Exception:
                            pass
                    if not _analytics_blocked:
                        self.store.set_setting("YT_ANALYTICS_ERROR", "")
                    try:
                        _ts = _yt.fetch_traffic_sources()
                        if _ts:
                            self.store.set_feature(f"TRAFFIC_SOURCES:{channel_id}", research_engine.json.dumps(_ts))
                    except Exception:
                        pass
        except Exception as e:
            logger.warning("YouTube stats fetch failed (local placeholders will be used): %s", e)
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
        # Auto-experiments: turn measured mistakes into tracked variants.
        try:
            _an = research_engine.analyze_performance(self.store.list_videos(limit=200), self.store.list_snapshots())
            _rows = [r for r in _an["videos"] if r.get("latest_views") is not None]
            _ctrs = sorted(r["latest_ctr_percent"] for r in _rows if r.get("latest_ctr_percent") is not None)
            _med_ctr = _ctrs[len(_ctrs) // 2] if _ctrs else None
            _dur_map = {v["id"]: (v.get("duration_sec") or 0) for v in self.store.list_videos(limit=200)}
            _meta_map = {v["id"]: (v.get("metadata") or {}) for v in self.store.list_videos(limit=200)}
            _open = {(e.get("video_id"), e.get("changed_variable")) for e in self.store.list_experiments(channel_id) if not e.get("decision")}
            for r in _rows:
                _vid = r["video_id"]
                if _med_ctr and r.get("latest_ctr_percent") is not None and r["latest_ctr_percent"] < 0.6 * _med_ctr \
                        and (_vid, "thumbnail_variant") not in _open:
                    _cur = int((_meta_map.get(_vid) or {}).get("thumbnail_variant") or 0)
                    self.store.add_experiment(
                        channel_id,
                        f"CTR {r['latest_ctr_percent']}% vs median {_med_ctr}% — packaging is the constraint",
                        "thumbnail_variant", "Next video CTR >= channel median",
                        video_id=_vid, variant=f"thumbnail_variant:{(_cur + 1) % 3}")
                    _open.add((_vid, "thumbnail_variant"))
                _d = _dur_map.get(_vid, 0) or 0
                _ret = (100 * r["latest_avg_view_duration_sec"] / _d) if (_d and r.get("latest_avg_view_duration_sec")) else None
                if _ret is not None and _ret < 35 and (_vid, "hook_frontload") not in _open:
                    self.store.add_experiment(
                        channel_id,
                        f"Retention {_ret}% — viewers drop early; hook may be too slow",
                        "hook_frontload", "Next video retention >= 35%",
                        video_id=_vid, variant="hook_frontload:1")
                    _open.add((_vid, "hook_frontload"))
            # Decisions: open experiments whose video reached the 7d checkpoint
            _by_id = {r["video_id"]: r for r in _rows}
            for e in self.store.list_experiments(channel_id):
                if e.get("decision") or not e.get("video_id"):
                    continue
                _snaps = [s for s in self.store.list_snapshots(e["video_id"]) if s.get("checkpoint") == "7d"]
                if not _snaps:
                    continue
                _r = _by_id.get(e["video_id"])
                _obs = f"CTR {_r.get('latest_ctr_percent') if _r else '?'}% at 7d"
                _dec = "win — apply to future videos" if (_r and _med_ctr and (r.get("latest_ctr_percent") or 0) >= _med_ctr) else "lose — rotate another variant"
                try:
                    self.store.update_experiment(e["id"], observed=_obs, decision=_dec)
                except Exception:
                    pass
        except Exception as e:
            logger.warning("auto-experiment wiring failed: %s", e)
        # Distill learned ChannelProfile for future scoring decisions
        try:
            _prof = research_engine.compute_channel_profile(
                self.store.list_videos(limit=200), self.store.list_snapshots())
            if _prof.get("videos_analyzed"):
                self.store.set_feature(f"CHANNEL_PROFILE:{channel_id}", research_engine.json.dumps(_prof))
        except Exception as e:
            logger.warning("channel profile computation failed: %s", e)
        return {"cycle": "snapshots", "created": created}

    def production_cycle(self, channel_id: str, pipeline_run) -> dict:
        """Pick the best queued idea, produce it, then publish/export per toggles.
        GUARANTEED ATTEMPT: if nothing scores >=55, the best available idea is
        still attempted (labelled fallback) — a cycle never silently no-ops."""
        _ch0 = self.store.get_channel(channel_id) or {}
        _brand0 = _ch0.get("brand_json") if isinstance(_ch0.get("brand_json"), dict) else {}
        _target_min = float(_brand0.get("autopilot_target_minutes") or 10.0)
        _len_bucket = None
        try:
            _prof0 = self._channel_profile(channel_id)
            if (_prof0.get("videos_analyzed") or 0) >= 5 and _prof0.get("best_runtime_bucket_min"):
                _len_bucket = _prof0["best_runtime_bucket_min"]
                _mult = {"short<5m": 0.8, "mid5-10m": 1.0, "long>10m": 1.3}.get(_len_bucket, 1.0)
                _target_min = max(10.0, min(18.0, _target_min * _mult))
        except Exception:
            _len_bucket = None
        _beat_words = int(_brand0.get("autopilot_beat_words") or 34)
        ideas = [i for i in self.store.list_ideas(channel_id) if i.get("status") == "queued"]
        ideas.sort(key=lambda i: -(i.get("score") or 0))
        from .publishing import publish_video
        _fallback = False
        if pipeline_run is None:
            return {"cycle": "production", "skipped": "no pipeline runner"}
        if not ideas:
            # Last-resort topic so the cycle always tries: best competitor
            # phrase if we have any research data, else the channel niche.
            try:
                _vids = self.store.list_competitor_videos(channel_id)
                _phr = research_engine.topic_phrases(_vids, top_n=1)
            except Exception as e:
                logger.warning("fallback topic lookup failed: %s", e)
                _phr = []
            if _phr:
                _topic = f"The mystery of {_phr[0]['phrase']}"
                _premise = ""
            else:
                _story = self._brief_story(channel_id, _ch0.get("niche", ""),
                                           {i.get("topic", "") for i in self.store.list_ideas(channel_id)},
                                           len(ideas)) or research_engine.niche_story_topic(
                    _ch0.get("niche", ""),
                    {i.get("topic", "") for i in self.store.list_ideas(channel_id)},
                    attempt=len(ideas))
                _topic = _story["title"]
                _premise = _story.get("premise", "")
            idea = {"id": None, "topic": _topic, "score": 0,
                    "report": {"fallback": True, "premise": _premise}}
            self.store.add_idea(channel_id, _topic, 0, {"fallback": True, "premise": _premise,
                                                        "note": "last-resort topic: queue was empty"})
            _fallback = True
            ideas = [idea]
            # re-fetch to get the persisted id
            _persisted = [i for i in self.store.list_ideas(channel_id)
                          if i.get("topic") == _topic and i.get("status") == "queued"]
            if _persisted:
                ideas = [_persisted[0]]
        for idea in ideas:
            if (idea.get("score") or 0) < 55:
                _fallback = True  # best available below the bar — attempt anyway
            _ch = self.store.get_channel(channel_id) or {}
            job = self.store.create_job(channel_id, "produce_video", {
                "topic": idea["topic"], "niche": _ch.get("niche") or "", "target_minutes": _target_min,
                "beat_words": _beat_words,
                # fallback attempts bypass ONLY the weak-idea/niche gates
                # (guaranteed attempt); every other honesty gate still applies.
                "force": False, "force_gates": bool(_fallback), "fallback_attempt": bool(_fallback),
                "learning_length_bucket": _len_bucket,
                "autopilot": True, "deep_score": idea.get("score"),
                "research_context": idea.get("report") or {}},
                idempotency_key=f"autopilot-{idea['id']}")
            self.store.update_idea_status(idea["id"], "producing")
            try:
                result = pipeline_run(job["id"])
            except InterruptedError:
                # User cancelled: idea goes back to queued for a FUTURE cycle,
                # but this cycle's slot is stamped (cancel means stop today).
                self.store.update_idea_status(idea["id"], "queued")
                return {"cycle": "production", "idea_id": idea["id"], "job_id": job["id"],
                        "result_status": "cancelled", "fallback": _fallback}
            except Exception as e:
                # retry next cycle; idea returns to queued instead of stranding.
                # (last_run_at is only stamped on recorded attempts now, and the
                # outcome below explains the failure — no silent interval skip.)
                logger.exception("production pipeline crashed for idea %s", idea.get("id"))
                self.store.update_idea_status(idea["id"], "queued")
                return {"cycle": "production", "idea_id": idea["id"], "job_id": job["id"],
                        "result_status": "error", "fallback": _fallback, "error": str(e)[:300]}
            _rs = result.get("status") or ""
            if _rs == "done":
                self.store.update_idea_status(idea["id"], "produced")
            elif _rs.startswith("paused") or _rs in ("cancelled", "error"):  # transient or user-cancelled: requeue idea
                self.store.update_idea_status(idea["id"], "queued")  # transient: retry next cycle
            else:
                self.store.update_idea_status(idea["id"], "failed")
            pub = None
            if result.get("status") == "done" and result.get("video_id"):
                v = self.store.get_video(result["video_id"])
                if v:
                    try:
                        pub = publish_video(self.store, v)
                    except Exception as e:
                        logger.exception("publish failed after render")
                        pub = {"status": "publish_error", "error": str(e)[:300]}
            return {"cycle": "production", "idea_id": idea["id"], "job_id": job["id"],
                    "result_status": result.get("status"), "fallback": _fallback, "publish": pub}
        return {"cycle": "production", "skipped": "no queued idea (unexpected — fallback should have queued one)"}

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
        _all_scheds = self.store.list_schedules(channel_id)
        _has_cycle = any(x["kind"] == "cycle" and x.get("enabled") for x in _all_scheds)
        for s in _all_scheds:
            cfg = s.get("config") or {}
            nxt = next_run_at(cfg, s.get("last_run_at"), now) if s.get("enabled") else None
            if s["kind"] in ("production", "cycle") and nxt and not (_has_cycle and s["kind"] != "cycle"):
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
            _dur = {v["id"]: (v.get("duration_sec") or 0) for v in self.store.list_videos(limit=200)}
            _perf = []
            _ctrs = sorted(r["latest_ctr_percent"] for r in with_views if r.get("latest_ctr_percent") is not None)
            _med_ctr = _ctrs[len(_ctrs) // 2] if _ctrs else None
            _vals = sorted(r["latest_views"] for r in with_views)
            _med_views = _vals[len(_vals) // 2] if _vals else None
            _mistakes, _working = [], []
            for r in with_views:
                _d = _dur.get(r["video_id"], 0) or 0
                _ret = round(100 * r["latest_avg_view_duration_sec"] / _d, 1) if (_d and r.get("latest_avg_view_duration_sec")) else None
                _perf.append({"title": r["title"], "views": r["latest_views"],
                              "ctr_percent": r.get("latest_ctr_percent"),
                              "avg_view_duration_sec": r.get("latest_avg_view_duration_sec"),
                              "retention_pct": _ret, "duration_sec": _d or None})
                if r.get("latest_ctr_percent") is not None and _med_ctr and r["latest_ctr_percent"] < 0.6 * _med_ctr:
                    _mistakes.append(f"“{r['title']}” — CTR {r['latest_ctr_percent']}% vs channel median {_med_ctr}%. Fix: new thumbnail + title test (packaging, not the story).")
                elif r.get("latest_ctr_percent") is not None and r["latest_ctr_percent"] < 2.0:
                    _mistakes.append(f"“{r['title']}” — CTR {r['latest_ctr_percent']}% is low in absolute terms. Fix: sharper curiosity title + punchier thumbnail text.")
                if _ret is not None and _ret < 35:
                    _mistakes.append(f"“{r['title']}” — viewers hold only {_ret}% ({round(r['latest_avg_view_duration_sec'])}s avg). Fix: stronger cold-open hook, mystery stated in first 30s.")
                if _med_views and r["latest_views"] < 0.5 * _med_views:
                    _mistakes.append(f"“{r['title']}” — views lag the channel median. Fix: study the topic/title of your top videos before repeating this angle.")
                _eng = (100.0 * r["latest_likes"] / r["latest_views"]) if (r.get("latest_likes") is not None and r.get("latest_views")) else None
                if _eng is not None and _eng < 0.5:
                    _mistakes.append(f"“{r['title']}” — engagement near zero ({r['latest_likes']} likes / {r['latest_views']} views). Fix: raise emotional stakes in the script — curiosity alone does not earn likes when the payoff feels flat.")
                if _ret is not None and _ret >= 50:
                    _working.append(f"“{r['title']}” — {_ret}% retention holds viewers. Keep this structure/hook style.")
                if r.get("latest_ctr_percent") is not None and _med_ctr and r["latest_ctr_percent"] >= 1.3 * _med_ctr:
                    _working.append(f"“{r['title']}” — CTR {r['latest_ctr_percent']}% beats median {_med_ctr}%. This packaging works — reuse its pattern.")
            _comp_ctx = {}
            try:
                _vel = research_engine.competitor_velocity(self.store.list_competitor_videos(channel_id))
                _meds = [v for v in (_vel.get("channel_median_vpd") or {}).values() if v]
                if _meds:
                    _comp_ctx = {"competitor_median_views_per_day": round(sorted(_meds)[len(_meds) // 2], 1),
                                 "competitors_tracked": len(_meds)}
            except Exception:
                _comp_ctx = {}
            learning = {
                "best_video": (max(with_views, key=lambda v: v["latest_views"]) if with_views else None),
                "weakest_video": (min(with_views, key=lambda v: v["latest_views"]) if with_views else None),
                "insights": analysis["insights"][:3],
                "videos_tracked": len(analysis["videos"]),
                "performance": _perf,
                "mistakes": _mistakes[:6],
                "working": _working[:4],
                "median_ctr_percent": _med_ctr,
                "competitor_context": _comp_ctx,
                "traffic_sources": {},
            }
            try:
                _ts_raw = self.store.feature(f"TRAFFIC_SOURCES:{channel_id}", "")
                if _ts_raw:
                    learning["traffic_sources"] = research_engine.json.loads(_ts_raw)
            except Exception:
                pass
        except Exception as e:
            logger.warning("learning analysis failed: %s", e)
        exps = self.store.list_experiments(channel_id)
        _global_on = self.store.feature("AUTOPILOT_ENABLED", "0") == "1"
        _cycle_on = any(s["kind"] == "cycle" and s.get("enabled") for s in schedules)
        return {"enabled": _global_on and _cycle_on,
                "global_enabled": _global_on, "cycle_enabled": _cycle_on,
                "scheduler": dict(SCHEDULER_STATE),
                "schedules": schedules,
                "next_production_at": next_prod,
                "queue": {"ideas_queued": len(ideas),
                          "best_idea": ({"topic": best["topic"], "score": best.get("score")} if best else None)},
                "learning": learning,
                "analytics_error": self.store.get_setting("YT_ANALYTICS_ERROR", "") or None,
                "experiments_decided": sum(1 for e in exps if e.get("decision"))}

    def tick(self, pipeline_run=None, force: bool = False) -> dict:
        """Run due cycles — or, with force=True (the 'Do it now' button),
        EVERY enabled cycle regardless of schedule, in research→production→review
        order so freshly researched ideas can be produced immediately.
        Lock-guarded: a second concurrent tick returns {busy} instead of
        double-running productions."""
        if not self._tick_lock.acquire(blocking=False):
            SCHEDULER_STATE["note"] = "busy: a cycle is already running"
            return {"busy": True, "note": "cycles already running — watch the cards update"}
        SCHEDULER_STATE["last_tick_at"] = round(time.time(), 1)
        SCHEDULER_STATE["ticks"] += 1
        try:
            return self._tick_locked(pipeline_run, force)
        finally:
            self._tick_lock.release()

    def _outbox_state(self, video_id: str) -> dict:
        try:
            return research_engine.json.loads(self.store.feature(f"PUBLISH_OUTBOX:{video_id}", "") or "{}")
        except Exception:
            return {}

    def _retry_pending_publishes(self, limit: int = 3) -> int:
        """Publish outbox: videos that rendered + passed QC but whose upload
        was quota-blocked or errored get retried every tick (quota permitting)
        instead of being forgotten. QC-blocked videos are NOT retried."""
        retried = 0
        try:
            from .publishing import publish_video
            _attempts = 0
            for v in self.store.list_videos(limit=200):
                if retried >= limit:
                    break
                if v.get("status") != "rendered_qc_pass":
                    continue
                meta = v.get("metadata") or {}
                if not meta.get("publish_ready"):
                    continue
                recs = self.store.list_publish_records(v["id"])
                if any(r["status"] in ("uploaded", "simulated") for r in recs):
                    continue
                if any(r["status"] == "blocked_qc" for r in recs):
                    continue  # QC gate: never auto-retry
                _st = self._outbox_state(v["id"])
                if _st.get("next_retry_at") and time.time() < float(_st["next_retry_at"]):
                    continue  # backing off
                if int(_st.get("attempts", 0)) >= 5:
                    continue  # dead-lettered (logged once below via attempts marker)
                _attempts += 1
                try:
                    res = publish_video(self.store, v)
                except Exception as e:
                    res = {"status": "publish_error", "error": str(e)[:200]}
                    logger.warning("publish outbox retry failed for %s: %s", v["id"][:8], e)
                _status = res.get("status")
                if _status in ("uploaded", "simulated"):
                    retried += 1
                    self.store.set_feature(f"PUBLISH_OUTBOX:{v['id']}", "{}")
                    self.store.log_event("publish_retried",
                                         f"Outbox publish succeeded: {v.get('title') or v.get('topic')} ({_status})",
                                         channel_id=v.get("channel_id"), video_id=v["id"], actor="autopilot")
                else:
                    _n = int(_st.get("attempts", 0)) + 1
                    _backoff = min(900 * (2 ** (_n - 1)), 7200)
                    self.store.set_feature(f"PUBLISH_OUTBOX:{v['id']}", research_engine.json.dumps(
                        {"attempts": _n, "next_retry_at": round(time.time() + _backoff, 1), "last_status": _status}))
                    if _n >= 5:
                        self.store.log_event("publish_dead_letter",
                                             f"Publish gave up after 5 attempts ({_status}): {v.get('title') or v.get('topic')} — manual Publish in Library still works",
                                             channel_id=v.get("channel_id"), video_id=v["id"], actor="autopilot")
                        try:
                            from .notify import notify as _nt
                            _nt("YoVideo Maker — publish failed", f"{v.get('title') or v.get('topic')}: {_status} after 5 attempts")
                        except Exception:
                            pass
        except Exception as e:
            logger.warning("publish outbox sweep failed: %s", e)
        return retried

    def _tick_locked(self, pipeline_run=None, force: bool = False) -> dict:
        out = {}
        if self.store.feature("AUTOPILOT_ENABLED", "0") != "1" and not force:
            SCHEDULER_STATE["note"] = "autopilot OFF (master switch) — schedules will not fire"
            return {"autopilot": "disabled"}
        SCHEDULER_STATE["note"] = ""
        if self.store.feature("AUTOPILOT_ENABLED", "0") != "1" and force:
            # explicit user command overrides the enabled flag for this run only
            out["_note"] = "autopilot is OFF — running once because you pressed Do all steps now"
        self._retry_pending_publishes()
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
                # Claim AFTER a recorded attempt (previously claimed BEFORE
                # work: a crash still advanced the clock a full interval and
                # the failure vanished). On exception last_run_at stays put,
                # so the next tick retries instead of waiting days.
                _transient = False
                try:
                    result = self.run_one(sched, ch["id"], pipeline_run)
                    out[f"{kind}:{ch['id']}"] = result
                    outcome = self._friendly_outcome(kind, result)
                    # Stamp ONLY on a recorded non-transient attempt. Paused /
                    # error results keep the slot unconsumed and back off 15m.
                    _rs = (result.get("production") or {}).get("result_status") or result.get("result_status")
                    _has_err = bool(result.get("error")) or bool((result.get("production") or {}).get("error")) \
                        or bool((result.get("research") or {}).get("error")) \
                        or bool((result.get("snapshots") or {}).get("error")) \
                        or bool((result.get("research") or {}).get("poll_failed"))
                    if _rs == "cancelled":
                        _transient = False  # user said stop: slot consumed, no 15-min resurrect
                        self.store.touch_schedule(sched["id"])
                    elif _has_err or (isinstance(_rs, str) and (_rs.startswith("paused") or _rs == "error")):
                        _transient = True
                    else:
                        self.store.touch_schedule(sched["id"])
                except Exception as e:
                    logger.exception("cycle %s crashed", kind)
                    SCHEDULER_STATE["last_error"] = f"{kind}: {e}"[:200]
                    out[f"{kind}:{ch['id']}"] = {"error": str(e)}
                    outcome = f"error: {e}"[:300]
                    _transient = True
                # persist outcome for the UI (last outcome per schedule)
                try:
                    cfg2 = {**cfg, "_last_outcome": outcome, "_last_at": round(now, 1)}
                    if _transient:
                        _rc = int(cfg.get("_retry_count", 0)) + 1
                        cfg2["_retry_count"] = _rc
                        if _rc >= 5:
                            # dead-letter: stamp the slot, stop retrying, tell the user
                            try:
                                self.store.touch_schedule(sched["id"])
                            except Exception:
                                pass
                            cfg2.pop("_retry_at", None)
                            try:
                                self.store.log_event("cycle_dead_letter",
                                                     f"{kind} cycle gave up after {_rc} transient failures: {outcome}",
                                                     channel_id=ch["id"], actor="autopilot")
                                from .notify import notify as _nt2
                                _nt2("YoVideo Maker — cycle failed", f"{kind}: {outcome}"[:120])
                            except Exception:
                                pass
                        else:
                            cfg2["_retry_at"] = round(now + min(900 * (2 ** (_rc - 1)), 7200), 1)
                    else:
                        cfg2.pop("_retry_at", None)
                        cfg2.pop("_retry_count", None)
                    self.store.upsert_schedule(ch["id"], kind, cfg2, enabled=bool(sched.get("enabled")))
                except Exception:
                    logger.exception("failed to persist cycle outcome for %s", kind)
                try:
                    self.store.log_event(f"cycle_{kind}", f"{kind}: {outcome}",
                                          channel_id=ch["id"], actor="autopilot" if not force else "user")
                except Exception:
                    logger.exception("failed to log cycle event for %s", kind)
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
            if r.get("error"):
                parts.append(f"research error: {str(r['error'])[:80]}")
            elif r.get("ideas_created") is not None:
                _fb = f" (fallback: {r['fallback_idea']})" if r.get("fallback_idea") else ""
                parts.append(f"studied {r.get('competitors', 0)} competitor(s), {r.get('ideas_created', 0)} new idea(s){_fb}")
            if p.get("error"):
                parts.append(f"production error: {str(p['error'])[:80]}")
            elif p.get("skipped"):
                parts.append(f"no video made ({p['skipped']})")
            elif p.get("result_status") == "done":
                _pub = (p.get("publish") or {}).get("status", "")
                _fb = " [fallback topic]" if p.get("fallback") else ""
                parts.append(f"video made ✓{_fb}" + (f", publish: {_pub}" if _pub else ""))
            elif p.get("result_status"):
                _pub = (p.get("publish") or {}).get("status", "")
                parts.append(f"production ended: {p['result_status']}" + (f", publish: {_pub}" if _pub else ""))
            if s.get("error"):
                parts.append(f"review error: {str(s['error'])[:80]}")
            elif s.get("created") is not None:
                parts.append(f"reviewed results ({s.get('created', 0)} checkpoints)")
            return "; ".join(parts)[:300] or str(result)[:200]
        if kind == "research":
            if result.get("error"):
                return f"research error: {str(result['error'])[:150]}"
            return (f"studied {result.get('competitors', 0)} competitor(s), "
                    f"created {result.get('ideas_created', 0)} new idea(s)"
                    + (f" (fallback queued)" if result.get("fallback_idea") else ""))
        if kind == "production":
            if result.get("error"):
                return f"production error: {str(result['error'])[:150]}"
            if result.get("skipped"):
                return f"nothing to make yet — {result['skipped']}"
            pub = (result.get("publish") or {}).get("status", "")
            _fb = " [fallback topic]" if result.get("fallback") else ""
            return f"video made (job {result.get('job_id','')[:6]}){_fb}, publish: {pub or '—'}" \
                if result.get("result_status") == "done" else \
                f"production ended: {result.get('result_status')}, publish: {pub or '—'}"
        if kind == "snapshots":
            if result.get("error"):
                return f"review error: {str(result['error'])[:150]}"
            return f"reviewed results, {result.get('created', 0)} new checkpoint(s)"
        return str(result)[:200]


def start_background(store, pipeline_run, interval_sec: float = 60.0) -> threading.Thread:
    ap = Autopilot(store)
    def loop():
        while True:
            try:
                ap.tick(pipeline_run)
            except Exception as e:
                SCHEDULER_STATE["last_error"] = str(e)[:200]
                logger.exception("scheduler tick crashed (will retry next minute)")
            time.sleep(interval_sec)
    SCHEDULER_STATE["thread_alive"] = True
    t = threading.Thread(target=loop, daemon=True, name="autopilot-scheduler")
    t.start()
    return t
