import hashlib
from pathlib import Path

from studio import render as rm
from studio.db import Store
from studio.fonts import caption_font
from studio.publishing import publish_video
import studio.publishing as pub


def test_brand_json_normalized(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A", niche="science")
    store.update_channel(ch["id"], brand_json={"voice": "kokoro:af_heart", "output_resolution": "1920x1080"})
    got = store.get_channel(ch["id"])
    assert isinstance(got["brand_json"], dict)
    assert got["brand_json"]["output_resolution"] == "1920x1080"
    assert got["brand_json"]["voice"] == "kokoro:af_heart"


def test_idempotent_job_creation(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("A")
    j1 = store.create_job(ch["id"], "produce_video", {"topic": "x"}, idempotency_key="auto-1")
    j2 = store.create_job(ch["id"], "produce_video", {"topic": "x"}, idempotency_key="auto-1")
    assert j1["id"] == j2["id"]  # no poison-pill IntegrityError


def test_publish_dedup(tmp_path, monkeypatch):
    monkeypatch.setattr(pub, "keychain_get", lambda account: None)
    store = Store(tmp_path)
    ch = store.create_channel("A")
    vid = store.create_video(ch["id"], "j", "topic")
    store.update_video(vid, title="T", quality_score=100,
                       metadata={"publish_ready": True, "qc": {"verdict": "pass"}, "factcheck": {"flags": []}})
    r1 = publish_video(store, store.get_video(vid))
    r2 = publish_video(store, store.get_video(vid))
    assert r1["status"] == "simulated"
    assert r2["status"] == "already_published"


def test_caption_font_is_real_bold():
    f = caption_font(36)
    name = " ".join(f.getname())
    assert "Inter" in name or "Bold" in name or "Arial" in name


def test_caption_png_pixel_wrap_fits(tmp_path):
    out = tmp_path / "cap.png"
    long_text = " ".join(["extraordinarily"] * 2 + ["longwordindeed"] * 6 + ["end."] * 3)
    rm.caption_png(long_text, out, 1280, 720, {"preset": "classic"})
    from PIL import Image
    im = Image.open(out)
    assert im.size == (1280, 720)
    # some opaque pixels exist (text actually rendered, not 10px fallback)
    alpha = im.getchannel("A")
    assert alpha.getextrema()[1] > 0


def test_music_variety_and_determinism(tmp_path):
    def bed(seed, mood):
        p = tmp_path / f"m_{seed}_{mood}.wav"
        rm.generate_music_bed(4.0, p, seed, mood)
        return hashlib.sha256(p.read_bytes()).hexdigest()
    a = bed("topic-a", "calm")
    b = bed("topic-b", "calm")
    c = bed("topic-a", "upbeat")
    a2 = bed("topic-a", "calm")
    assert len({a, b, c}) == 3
    assert a == a2


def test_segment_key_changes_with_image(tmp_path):
    from PIL import Image
    p1 = tmp_path / "a.png"; p2 = tmp_path / "b.png"
    Image.new("RGB", (64, 36), (255, 0, 0)).save(p1)
    Image.new("RGB", (64, 36), (0, 0, 255)).save(p2)
    sc1 = {"image": str(p1), "motion": "slow_zoom_in", "duration": 5.0, "subtitle": "hello world"}
    sc2 = {"image": str(p2), "motion": "slow_zoom_in", "duration": 5.0, "subtitle": "hello world"}
    k1 = rm._segment_key(0, sc1, rm.caption_chunks(sc1), None, "burned")
    k2 = rm._segment_key(0, sc2, rm.caption_chunks(sc2), None, "burned")
    assert k1 != k2


def test_activity_and_download_jobs(tmp_path):
    store = Store(tmp_path)
    store.log_event("test", "hello", actor="user")
    assert store.list_events()[0]["message"] == "hello"
    store.upsert_download_job("dl1", "kokoro-82m", "done", 0.4, 0.4)
    rows = store.list_download_jobs_db()
    assert rows[0]["model_id"] == "kokoro-82m" and rows[0]["status"] == "done"
