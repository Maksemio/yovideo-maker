import time

from studio import research_engine as re_
from studio.autopilot import Autopilot, is_due
from studio.db import Store
from studio.publishing import (SimulatorProvider, build_auth_url, publish_video)
import studio.publishing as pub

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
 <entry>
  <yt:videoId>abc123</yt:videoId>
  <title>How gravity works explained</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=abc123"/>
  <published>2026-01-01T00:00:00+00:00</published>
 </entry>
 <entry>
  <yt:videoId>def456</yt:videoId>
  <title>Black holes explained for beginners</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=def456"/>
  <published>2026-01-02T00:00:00+00:00</published>
 </entry>
</feed>"""


def test_rss_parse_atom():
    vids = re_.parse_rss_xml(RSS)
    assert len(vids) == 2
    assert vids[0]["external_id"] == "abc123"
    assert "gravity" in vids[0]["title"]
    assert re_.parse_rss_xml("not xml") == []


def test_csv_imports(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A", niche="science")
    comp = store.add_competitor(ch["id"], "Rival", rss_url="x")
    n = re_.import_competitor_csv(store, comp["id"],
                                  "Title,Views,Likes,Date,URL\nGravity deep dive,12000,300,2026-01-01,https://youtu.be/x\n")
    assert n["imported"] == 1
    vids = store.list_competitor_videos(ch["id"])
    assert vids and vids[0]["title"] == "Gravity deep dive"
    # own metrics matching
    vid = store.create_video(ch["id"], "job1", "How gravity works")
    store.update_video(vid, title="How gravity works", status="rendered_qc_pass", quality_score=100,
                       metadata={"publish_ready": True})
    r = re_.import_own_metrics_csv(store, "title,views\nHow gravity works,5000\n")
    assert r["matched_videos"] == 1
    snaps = store.list_snapshots(vid)
    assert snaps[0]["metrics"]["views"] == 5000


def test_deep_report_tiers_and_niche(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A", niche="science explained")
    comp = store.add_competitor(ch["id"], "Rival")
    for i in range(3):
        store.upsert_competitor_video(comp["id"], f"v{i}", f"Gravity explained part {i}", "", "", {})
    rep = re_.deep_research_report("How gravity works explained", "science explained",
                                   "rss-import", store.list_competitor_videos(ch["id"]))
    assert rep["tier"] == "rss-import"
    assert rep["evidence"]["related_competitor_videos"] == 3
    ranked = re_.niche_discovery(["How gravity works explained for beginners", "Quantum cooking basics"],
                                 "science explained", "rss-import", store.list_competitor_videos(ch["id"]))
    assert ranked[0]["score"] >= ranked[1]["score"]


def test_scheduler_due_and_disabled_tick(tmp_path):
    assert is_due(None, 48) is True
    assert is_due(time.time(), 48) is False
    assert is_due(time.time() - 49 * 3600, 48) is True
    store = Store(tmp_path)
    store.create_channel("A")
    assert Autopilot(store).tick() == {"autopilot": "disabled"}


def test_snapshot_cycle_due_checkpoint(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A")
    vid = store.create_video(ch["id"], "j", "topic")
    store.conn.execute("UPDATE videos SET created_at=?, published_at=? WHERE id=?",
                       (time.time() - 25 * 3600, time.time() - 25 * 3600, vid))
    store.conn.commit()
    out = Autopilot(store).snapshot_cycle(ch["id"])
    assert out["created"] >= 1
    assert any(s["checkpoint"] == "24h" for s in store.list_snapshots(vid))


def test_publish_gates(tmp_path, monkeypatch):
    monkeypatch.setattr(pub, "keychain_get", lambda account: None)
    store = Store(tmp_path)
    ch = store.create_channel("A")
    vid = store.create_video(ch["id"], "j", "topic")
    store.update_video(vid, title="T", status="rendered_qc_pass", quality_score=40,
                       metadata={"publish_ready": False})
    v = store.get_video(vid)
    assert publish_video(store, v)["status"] == "blocked_qc"
    store.update_video(vid, quality_score=100, metadata={"publish_ready": True, "qc": {"verdict": "pass"}, "factcheck": {"flags": []}})
    store.set_feature("AUTO_UPLOAD", "0")
    assert publish_video(store, store.get_video(vid))["status"] == "skipped_auto_upload_off"
    store.set_feature("AUTO_UPLOAD", "1")
    store.set_feature("VISIBILITY", "unlisted")
    r = publish_video(store, store.get_video(vid))
    assert r["status"] == "simulated"
    recs = store.list_publish_records(vid)
    assert recs[0]["visibility"] == "unlisted"


def test_auth_url_and_token_storage(tmp_path, monkeypatch):
    url = build_auth_url("my-client")
    assert "my-client" in url and "youtube.upload" in url and "response_type=code" in url
    store = Store(tmp_path)
    monkeypatch.setattr(pub, "keychain_set", lambda a, s: False)
    # refuses plaintext by default
    try:
        pub.save_token(store, "test-acct", "secret", dev_fallback=False)
        assert False, "should have refused"
    except RuntimeError:
        pass
    assert pub.save_token(store, "test-acct", "secret", dev_fallback=True) == "dev-file-0600"
    assert (store.data_dir / ".dev-tokens.json").stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(pub, "keychain_get", lambda account: None)
    assert pub.load_token(store, "test-acct") == "secret"


def test_experiments_and_ideas_store(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A")
    eid = store.add_experiment(ch["id"], "Shorter intros help retention", "intro", "+10%")
    store.update_experiment(eid, observed="avg view +8%", decision="keep")
    exps = store.list_experiments(ch["id"])
    assert exps[0]["observed"] == "avg view +8%"
    iid = store.add_idea(ch["id"], "Gravity explained", 80, {"tier": "rss-import"})
    assert store.list_ideas(ch["id"])[0]["id"] == iid
    store.update_idea_status(iid, "produced")
    assert store.list_ideas(ch["id"])[0]["status"] == "produced"
