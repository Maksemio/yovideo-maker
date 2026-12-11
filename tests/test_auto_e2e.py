"""Full-auto chain test: idea → production → publish (simulator) → snapshot
review → analytics insight. Uses a fake pipeline_run (no rendering) so the
autopilot wiring itself is what's verified."""
import time

from studio.autopilot import Autopilot
from studio.db import Store
from studio.research_engine import analyze_performance


def test_autopilot_full_cycle(tmp_path, monkeypatch):
    store = Store(tmp_path)
    ch = store.create_channel("Dark Signal", niche="Psychological mystery & dark sci-fi stories")
    store.set_feature("AUTO_UPLOAD", "1")
    store.set_feature("VISIBILITY", "private")
    idea_id = store.add_idea(ch["id"], "The whispering signal: a dark sci-fi mystery", 82, {})

    def fake_pipeline_run(job_id):
        job = store.get_job(job_id)
        vid = store.create_video(ch["id"], job_id, job["payload"]["topic"])
        store.update_video(vid, title=job["payload"]["topic"] + ": What Most People Get Wrong",
                           status="rendered_qc_pass", quality_score=100, duration_sec=240,
                           metadata={"publish_ready": True, "qc": {"verdict": "pass"},
                                     "factcheck": {"flags": []}, "providers": {"tts": "kokoro-82m"}})
        store.update_job(job_id, state="done")
        return {"status": "done", "video_id": vid}

    ap = Autopilot(store)
    out = ap.production_cycle(ch["id"], fake_pipeline_run)
    assert out["result_status"] == "done", out
    vid = out["publish"]["record_id"]  # publish record created by autopilot publish step
    recs = store.list_publish_records()
    assert recs and recs[0]["status"] == "simulated"  # no YouTube connected in test env
    video_id = recs[0]["video_id"]
    # idea consumed exactly once; second cycle must not double-publish
    out2 = ap.production_cycle(ch["id"], fake_pipeline_run)
    assert out2.get("skipped") or out2.get("idea_id") != idea_id
    assert len([r for r in store.list_publish_records(video_id) if r["status"] == "simulated"]) == 1

    # review after: backdate publish 25h -> snapshot cycle creates 24h checkpoint
    store.update_video(video_id, published_at=time.time() - 25 * 3600)
    snap = ap.snapshot_cycle(ch["id"])
    assert snap["created"] >= 1
    snaps = store.list_snapshots(video_id)
    assert any(s["checkpoint"] == "24h" for s in snaps)

    # analytics sees the video (study loop closes into insights surface)
    analysis = analyze_performance(store.list_videos(), store.list_snapshots())
    assert any(v["video_id"] == video_id for v in analysis["videos"])


def test_wizard_complete_creates_default_schedules(tmp_path, monkeypatch):
    from studio.server import store as app_store
    app_store.conn.execute("PRAGMA foreign_keys=OFF")
    for tbl in ("schedules", "jobs", "videos", "assets", "publish_records", "performance_snapshots", "ideas", "channels"):
        app_store.conn.execute(f"DELETE FROM {tbl}")
    app_store.conn.commit()
    app_store.conn.execute("PRAGMA foreign_keys=ON")
    from fastapi.testclient import TestClient
    from studio.server import app
    c = TestClient(app)
    r = c.post("/api/wizard/complete")
    assert r.status_code == 200
    kinds = {s["kind"] for s in c.get("/api/schedules").json()}
    assert {"research", "production", "snapshots"} <= kinds


def test_oauth_callback_route_exists():
    from fastapi.testclient import TestClient
    from studio.server import app
    c = TestClient(app)
    r = c.get("/oauth/callback")
    assert r.status_code == 200
    assert "Missing code" in r.text  # route exists (no 404); code exchange needs real Google flow


def test_weekly_schedule_due_logic():
    import datetime as dt
    from studio.autopilot import schedule_due, next_run_at
    # Wednesday 2026-12-16 12:00 local
    now = dt.datetime(2026, 12, 16, 12, 0).timestamp()
    cfg = {"mode": "weekly", "weekday": 0, "hour": 9}
    mon = dt.datetime(2026, 12, 14, 9, 0).timestamp()
    assert schedule_due(cfg, None, now) is True
    assert schedule_due(cfg, mon + 3600, now) is False      # already ran this Monday
    assert schedule_due(cfg, dt.datetime(2026, 12, 13, 10, 0).timestamp(), now) is True  # before Monday 09:00
    nxt = next_run_at(cfg, mon + 3600, now)
    assert abs(nxt - dt.datetime(2026, 12, 21, 9, 0).timestamp()) < 2


def test_run_now_and_status_endpoints():
    from fastapi.testclient import TestClient
    from studio.server import app, store
    c = TestClient(app)
    ch = store.ensure_default_channel()
    s = store.upsert_schedule(ch["id"], "research", {"interval_hours": 24}, enabled=True)
    r = c.post(f"/api/schedules/{s['id']}/run-now")
    assert r.status_code == 200 and r.json()["kind"] == "research"
    st = c.get(f"/api/autopilot/status?channel_id={ch['id']}").json()
    assert "schedules" in st and "queue" in st and "learning" in st
    assert any(x["kind"] == "research" and x.get("next_run_at") for x in st["schedules"])


def test_tick_force_runs_nondue_cycles(tmp_path):
    import time as _t
    store = Store(tmp_path)
    ch = store.create_channel("A")
    store.set_feature("AUTOPILOT_ENABLED", "1")
    s = store.upsert_schedule(ch["id"], "research", {"interval_hours": 24}, enabled=True)
    store.touch_schedule(s["id"])  # just ran -> not due for 24h
    ap = Autopilot(store)
    out = ap.tick(force=False)
    assert not any(k.startswith("research") for k in out), out  # due-only: skipped
    out2 = ap.tick(force=True)
    assert any(k.startswith("research") for k in out2), out2    # forced: runs now
    scheds = {x["kind"]: x for x in store.list_schedules(ch["id"])}
    assert "studied" in scheds["research"]["config"].get("_last_outcome", "")


def test_cycle_schedule_due_and_delete():
    import datetime as dt
    from studio.autopilot import schedule_due, next_run_at
    from fastapi.testclient import TestClient
    from studio.server import app, store
    cfg = {"interval_days": 2, "hour": 18}
    now = dt.datetime(2026, 12, 16, 12, 0).timestamp()   # Wed noon
    assert schedule_due(cfg, None, now) is False           # first run today 18:00
    assert schedule_due(cfg, dt.datetime(2026, 12, 14, 18, 5).timestamp(), now) is False  # next Dec 16 18:00
    assert schedule_due(cfg, dt.datetime(2026, 12, 14, 18, 5).timestamp(),
                        dt.datetime(2026, 12, 16, 18, 30).timestamp()) is True
    nxt = next_run_at(cfg, dt.datetime(2026, 12, 14, 18, 5).timestamp(), now)
    assert abs(nxt - dt.datetime(2026, 12, 16, 18, 0).timestamp()) < 2
    # delete endpoint
    c = TestClient(app)
    ch = store.ensure_default_channel()
    s = store.upsert_schedule(ch["id"], "cycle", {"interval_days": 2, "hour": 18}, enabled=False)
    r = c.delete(f"/api/schedules/{s['id']}")
    assert r.status_code == 200
    assert store.get_schedule(s["id"]) is None


def test_weekdays_schedule_due_and_next():
    import datetime as dt
    from studio.autopilot import schedule_due, next_run_at
    cfg = {"mode": "weekdays", "weekdays": [0, 2, 4], "hour": 18, "minute": 30}  # Mon/Wed/Fri 18:30
    wed_noon = dt.datetime(2026, 12, 16, 12, 0).timestamp()   # Wednesday
    wed_late = dt.datetime(2026, 12, 16, 19, 0).timestamp()
    mon_ran = dt.datetime(2026, 12, 14, 18, 35).timestamp()
    assert schedule_due(cfg, None, wed_noon) is False        # today's slot not yet
    assert schedule_due(cfg, None, wed_late) is True         # today's slot passed
    assert schedule_due(cfg, mon_ran, wed_late) is True      # Wed slot since Mon run
    assert schedule_due(cfg, wed_late, dt.datetime(2026, 12, 17, 12, 0).timestamp()) is False  # Thu: not selected
    nxt = next_run_at(cfg, mon_ran, wed_noon)
    assert abs(nxt - dt.datetime(2026, 12, 16, 18, 30).timestamp()) < 2
    nxt2 = next_run_at(cfg, wed_late, wed_late)
    assert abs(nxt2 - dt.datetime(2026, 12, 18, 18, 30).timestamp()) < 2  # Friday


def test_autopilot_status_stale_channel_id():
    """Regression (user terminal log): stale localStorage channel id after a
    data wipe must not 500 — falls back to the default channel."""
    from fastapi.testclient import TestClient
    from studio.server import app
    c = TestClient(app)
    r = c.get("/api/autopilot/status?channel_id=does-not-exist-123")
    assert r.status_code == 200
    assert "schedules" in r.json()


def test_topic_phrases_and_content_saturation():
    from studio.research_engine import topic_phrases, deep_research_report, _content_words
    vids = [
        {"title": "The whispering signal from Europa explained", "url": "u1", "published_at": ""},
        {"title": "Whispering signal mystery solved?", "url": "u2", "published_at": ""},
        {"title": "Deep space signal documentary", "url": "u3", "published_at": ""},
    ]
    phrases = [p["phrase"] for p in topic_phrases(vids)]
    assert any("whispering signal" in p for p in phrases)
    # generic words alone must not count as related/saturation
    assert _content_words("How gravity works explained for beginners") == {"gravity"}
    rep = deep_research_report("How gravity works explained for beginners", "science explained",
                               "rss-import", vids, [], 2.0)
    assert rep["evidence"]["related_competitor_videos"] == 0


def test_production_payload_carries_research_context(tmp_path):
    """Autopilot must forward niche + full research report into the job payload
    (previously only topic+score survived; the writer saw none of the evidence)."""
    store = Store(tmp_path)
    ch = store.create_channel("Dark Signal", niche="Psychological mystery & dark sci-fi stories")
    rep = {"evidence": {"topic_phrases": [{"phrase": "whispering signal"}]},
           "original_angle_hint": "angle-x"}
    store.add_idea(ch["id"], "The whispering signal mystery", 80, rep)
    seen = {}
    def fake_run(job_id):
        job = store.get_job(job_id)
        seen.update(job["payload"])
        vid = store.create_video(ch["id"], job_id, job["payload"]["topic"])
        store.update_video(vid, title="t", status="rendered_qc_pass", quality_score=100,
                           metadata={"publish_ready": True, "qc": {"verdict": "pass"}, "factcheck": {"flags": []}})
        return {"status": "done", "video_id": vid}
    out = Autopilot(store).production_cycle(ch["id"], fake_run)
    assert out["result_status"] == "done"
    assert seen["niche"] == "Psychological mystery & dark sci-fi stories"
    assert seen["research_context"]["original_angle_hint"] == "angle-x"
