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
