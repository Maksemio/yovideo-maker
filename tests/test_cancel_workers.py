"""Instant-cancel workers, text-free briefs, immediate snapshots, intelligence."""
import threading
import time

from studio import providers as prov
from studio.autopilot import Autopilot
from studio.db import Store
from studio.providers import sanitize_brief


def test_worker_kill_is_instant(monkeypatch):
    monkeypatch.setenv("STUDIO_WORKERS", "1")
    prov._WORKERS.clear()
    w = prov._get_worker("llm")
    assert w.request("ping", {}) == "pong"
    outcome = {}

    def _sleep():
        try:
            w.request("sleep", {"seconds": 60})
            outcome["r"] = "completed"
        except Exception as e:
            outcome["r"] = f"{type(e).__name__}: {e}"

    t0 = time.time()
    th = threading.Thread(target=_sleep, daemon=True)
    th.start()
    time.sleep(1.0)
    prov.kill_all_workers()
    th.join(timeout=10)
    elapsed = time.time() - t0
    assert not th.is_alive(), "cancelled request must return promptly"
    assert elapsed < 10, elapsed
    assert "terminated" in outcome.get("r", "") or "closed" in outcome.get("r", "")
    # worker respawns cleanly after a kill
    assert prov._get_worker("llm").request("ping", {}) == "pong"
    prov.kill_all_workers()
    prov._WORKERS.clear()


def test_brief_sanitizer_strips_text_surfaces():
    out = sanitize_brief("a screen showing radar data beside a sign with the station name, holding a newspaper")
    low = out.lower()
    assert "screen showing" not in low
    assert "sign" not in low.split("abstract")[0] or "blank unmarked" in low
    assert "glowing abstract light patterns" in low


def test_immediate_snapshot_created_and_intelligence_fields(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("Study Chan", niche="science fiction mystery stories")
    store.set_feature("AUTOPILOT_ENABLED", "1")
    now = time.time()
    # three published videos with known metrics (one weak packaging, one strong)
    specs = [("Alpha Signal", 10000, 5.0, 400), ("Beta Signal", 9000, 5.5, 420), ("Gamma Weak", 800, 0.8, 60)]
    for i, (title, views, ctr, avd) in enumerate(specs):
        vid = store.create_video(ch["id"], f"job{i}", title)
        store.update_video(vid, title=title, status="uploaded", duration_sec=600, published_at=now - 25 * 3600,
                           metadata={"publish_ready": True})
        store.add_snapshot(vid, "24h", {"views": views, "ctr_percent": ctr, "avg_view_duration_sec": avd},
                           source="youtube-analytics-api")
        store.add_publish_record(vid, "youtube", "uploaded", f"ext{i}", "", "public", {})
    st = Autopilot(store).status(ch["id"])
    perf = st["learning"]["performance"]
    assert len(perf) == 3
    gamma = [p for p in perf if "Gamma" in p["title"]][0]
    assert gamma["retention_pct"] == 10.0  # 60s of 600s
    mistakes = " ".join(st["learning"]["mistakes"])
    assert "Gamma Weak" in mistakes and "CTR" in mistakes
    working = " ".join(st["learning"]["working"])
    assert "Alpha" in working or "Beta" in working
    # immediate 0h checkpoint: a just-published video gets one on next cycle
    vid2 = store.create_video(ch["id"], "jobx", "Fresh Upload")
    store.update_video(vid2, title="Fresh Upload", status="uploaded", duration_sec=600, published_at=now - 300,
                       metadata={"publish_ready": True})
    store.add_publish_record(vid2, "youtube", "uploaded", "extfresh", "", "public", {})
    out = Autopilot(store).snapshot_cycle(ch["id"])
    cps = {(s["video_id"], s["checkpoint"]) for s in store.list_snapshots()}
    assert (vid2, "0h") in cps, cps
    assert out["created"] >= 1
