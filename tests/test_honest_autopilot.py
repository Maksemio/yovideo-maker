"""Ready-to-use guarantees (the 'schedule set but nothing happened' fixes):
- ONE master switch: AUTOPILOT_ENABLED <-> cycle schedule always agree
- claim-after-attempt: crashed cycles retry next tick, failures are recorded
- guaranteed attempt: research/production never silently no-op
- autopilot honesty gate: no silent template/procedural/mock degradation
- schedule edits reset the run clock so the new time applies immediately
"""
import time

from studio.autopilot import Autopilot, SCHEDULER_STATE
from studio.db import Store


def _wipe_app_store():
    from studio.server import store as app_store
    app_store.conn.execute("PRAGMA foreign_keys=OFF")
    for tbl in ("schedules", "jobs", "videos", "assets", "publish_records",
                "performance_snapshots", "ideas", "channels"):
        app_store.conn.execute(f"DELETE FROM {tbl}")
    app_store.conn.commit()
    app_store.conn.execute("PRAGMA foreign_keys=ON")
    return app_store


def test_master_switch_syncs_cycle_schedule_both_ways():
    from fastapi.testclient import TestClient
    from studio.server import app
    app_store = _wipe_app_store()
    ch = app_store.create_channel("Sync Chan", niche="dark sci-fi mystery")
    app_store.upsert_schedule(ch["id"], "cycle", {"interval_days": 2, "hour": 18}, enabled=False)
    app_store.set_feature("AUTOPILOT_ENABLED", "0")
    client = TestClient(app)
    # master ON -> cycle ON
    r = client.post("/api/features", json={"key": "AUTOPILOT_ENABLED", "value": "1"})
    assert r.status_code == 200, r.text
    cyc = [s for s in app_store.list_schedules(ch["id"]) if s["kind"] == "cycle"][0]
    assert cyc["enabled"] is True
    # master OFF -> cycle OFF
    client.post("/api/features", json={"key": "AUTOPILOT_ENABLED", "value": "0"})
    cyc = [s for s in app_store.list_schedules(ch["id"]) if s["kind"] == "cycle"][0]
    assert cyc["enabled"] is False
    # cycle card ON -> master ON
    r = client.post("/api/schedules", json={"channel_id": ch["id"], "kind": "cycle",
                                            "config": {"interval_days": 2, "hour": 18}, "enabled": True})
    assert r.status_code == 200, r.text
    assert app_store.feature("AUTOPILOT_ENABLED", "0") == "1"
    # emergency stop -> both OFF
    client.post("/api/autopilot/emergency-stop")
    assert app_store.feature("AUTOPILOT_ENABLED", "0") == "0"
    cyc = [s for s in app_store.list_schedules(ch["id"]) if s["kind"] == "cycle"][0]
    assert cyc["enabled"] is False


def test_schedule_edit_resets_last_run():
    from fastapi.testclient import TestClient
    from studio.server import app
    app_store = _wipe_app_store()
    ch = app_store.create_channel("Reset Chan", niche="dark sci-fi mystery")
    row = app_store.upsert_schedule(ch["id"], "cycle", {"interval_days": 2, "hour": 18, "minute": 0}, enabled=True)
    app_store.touch_schedule(row["id"])
    assert app_store.get_schedule(row["id"])["last_run_at"] is not None
    client = TestClient(app)
    r = client.post("/api/schedules", json={"channel_id": ch["id"], "kind": "cycle",
                                            "config": {"interval_days": 1, "hour": 9, "minute": 30}, "enabled": True})
    assert r.status_code == 200, r.text
    assert app_store.get_schedule(row["id"])["last_run_at"] is None  # new time applies now


def test_crashed_cycle_does_not_advance_clock_and_records_error(tmp_path, monkeypatch):
    store = Store(tmp_path)
    ch = store.create_channel("Crash Chan", niche="dark sci-fi mystery stories")
    store.set_feature("AUTOPILOT_ENABLED", "1")
    sched = store.upsert_schedule(ch["id"], "cycle", {"interval_days": 1, "hour": 0, "minute": 0}, enabled=True)

    def boom_run_one(self, sched_, channel_id, pipeline_run=None):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(Autopilot, "run_one", boom_run_one)
    out = Autopilot(store).tick(lambda jid: None)
    assert f"cycle:{ch['id']}" in out
    after = store.get_schedule(sched["id"])
    assert after["last_run_at"] is None, "tick-level crash must retry next tick, not wait a full interval"
    assert "error" in (after["config"].get("_last_outcome") or "").lower()
    assert "kaboom" in (after["config"].get("_last_outcome") or "")
    assert SCHEDULER_STATE["ticks"] >= 1 and SCHEDULER_STATE["last_tick_at"] > 0


def test_production_crash_is_recorded_attempt_with_error_outcome(tmp_path):
    """A pipeline crash inside production must be VISIBLE (outcome + failed
    job + idea requeued) — previously it vanished into a claimed schedule."""
    store = Store(tmp_path)
    ch = store.create_channel("Crash2 Chan", niche="dark sci-fi mystery stories")
    store.set_feature("AUTOPILOT_ENABLED", "1")
    sched = store.upsert_schedule(ch["id"], "cycle", {"interval_days": 1, "hour": 0, "minute": 0}, enabled=True)

    def boom(job_id):
        raise RuntimeError("render exploded")

    out = Autopilot(store).tick(boom)
    result = out[f"cycle:{ch['id']}"]
    assert result["production"]["result_status"] == "error", result
    after = store.get_schedule(sched["id"])
    assert "production error" in (after["config"].get("_last_outcome") or "")
    jobs = [j for j in store.list_jobs() if j.get("channel_id") == ch["id"]]
    assert jobs and jobs[0]["payload"].get("autopilot") is True  # failed job is on record


def test_transient_pause_does_not_consume_slot(tmp_path):
    """New stamp semantics: paused/error attempts must NOT stamp last_run_at
    (that silently ate a whole day). They set _retry_at backoff instead;
    a completed attempt stamps normally."""
    store = Store(tmp_path)
    ch = store.create_channel("Ok Chan", niche="dark sci-fi mystery stories")
    store.set_feature("AUTOPILOT_ENABLED", "1")
    sched = store.upsert_schedule(ch["id"], "cycle", {"interval_days": 1, "hour": 0, "minute": 0}, enabled=True)

    def fake_paused(job_id):
        return {"status": "paused_models", "video_id": None}

    Autopilot(store).tick(fake_paused)
    after = store.get_schedule(sched["id"])
    assert after["last_run_at"] is None, "paused attempt must not consume the day's slot"
    assert after["config"].get("_retry_at"), "transient failure must schedule a retry backoff"

    def fake_done(job_id):
        job = store.get_job(job_id)
        vid = store.create_video(ch["id"], job_id, job["payload"]["topic"])
        store.update_video(vid, status="rendered_qc_pass", quality_score=100,
                           metadata={"publish_ready": True, "qc": {"verdict": "pass"}})
        store.update_job(job_id, state="done")
        return {"status": "done", "video_id": vid}

    # clear backoff so the slot is due again immediately
    cfg = {k: v for k, v in after["config"].items() if k != "_retry_at"}
    store.upsert_schedule(ch["id"], "cycle", cfg, enabled=True)
    Autopilot(store).tick(fake_done)
    assert store.get_schedule(sched["id"])["last_run_at"] is not None


def test_research_guaranteed_fallback_without_competitors(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("Lonely Chan", niche="psychological mystery and dark sci-fi stories")
    out = Autopilot(store).research_cycle(ch["id"])
    assert out["ideas_created"] >= 1, out
    assert out.get("fallback_idea"), out
    queued = [i for i in store.list_ideas(ch["id"]) if i["status"] == "queued"]
    assert queued and queued[0]["topic"] == out["fallback_idea"]


def test_production_attempts_best_below_bar_idea_with_force_gates(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("Weak Chan", niche="dark sci-fi mystery stories")
    store.add_idea(ch["id"], "A modest whispering signal tale", 30, {})
    seen = {}

    def fake(job_id):
        seen.update(store.get_job(job_id)["payload"])
        return {"status": "paused_models", "video_id": None}

    out = Autopilot(store).production_cycle(ch["id"], fake)
    assert out["result_status"] == "paused_models", out
    assert out["fallback"] is True
    assert seen.get("force_gates") is True and seen.get("force") is False


def test_production_empty_queue_queues_fallback_topic(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("Empty Chan", niche="cosmic horror mystery stories")
    seen = {}

    def fake(job_id):
        job = store.get_job(job_id)
        seen.update(job["payload"])
        vid = store.create_video(ch["id"], job_id, job["payload"]["topic"])
        store.update_video(vid, status="rendered_qc_pass", quality_score=90,
                           metadata={"publish_ready": True, "qc": {"verdict": "pass"}})
        store.update_job(job_id, state="done")
        return {"status": "done", "video_id": vid}

    out = Autopilot(store).production_cycle(ch["id"], fake)
    assert out["result_status"] == "done", out
    assert seen.get("topic"), "a fallback topic must be attempted"


def test_pipeline_autopilot_pauses_when_models_not_ready(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_LLM_PROVIDER", "auto")
    monkeypatch.setenv("STUDIO_IMAGE_PROVIDER", "auto")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    from studio.pipeline import ProductionPipeline, autopilot_models_ready
    store = Store(tmp_path)
    ok, _why = autopilot_models_ready(store)
    assert ok is False  # hermetic tmp store: nothing benchmarked here
    ch = store.create_channel("Gate Chan", niche="dark sci-fi mystery")
    job = store.create_job(ch["id"], "produce_video",
                           {"topic": "The whispering signal", "niche": ch["niche"],
                            "target_minutes": 1.0, "autopilot": True, "force": False})
    result = ProductionPipeline(store, tmp_path).run(job["id"])
    assert result["status"] == "paused_models", result
    assert store.get_job(job["id"])["state"] == "paused"
    assert "no real image model ready" in (store.get_job(job["id"])["error"] or "").lower() or \
        "no real llm ready" in (store.get_job(job["id"])["error"] or "").lower()
