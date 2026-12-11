import base64
import io
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

from fastapi.testclient import TestClient

from studio import render as rm
from studio.providers import KokoroTTSProvider, stable_seed
from studio.server import app
from studio.tiers import tier_for_ram

client = TestClient(app)


def test_gib_tier_classification():
    # a real 16GB Mac reports 16 GiB = 17179869184 bytes -> 16.0 GiB -> entry
    gib16 = round(17179869184 / 2**30, 1)
    assert gib16 == 16.0 and tier_for_ram(gib16) == "entry"
    assert tier_for_ram(round(25769803776 / 2**30, 1)) == "balanced"   # 24 GiB
    assert tier_for_ram(round(34359738368 / 2**30, 1)) == "professional"  # 32 GiB
    assert tier_for_ram(48) == "studio"


def test_voices_catalog_endpoint():
    r = client.get("/api/voices").json()
    assert len(r["kokoro"]) >= 20
    british = [v for v in r["kokoro"] if v["language"] == "British"]
    assert british and all(v["id"].startswith("kokoro:b") for v in british)
    assert any(v["provider"] == "say" for v in r["macos"])


def test_kokoro_lang_code_from_voice():
    assert KokoroTTSProvider(voice="bf_emma").lang_code == "b"
    assert KokoroTTSProvider(voice="af_heart").lang_code == "a"
    assert KokoroTTSProvider(voice="jf_nezumi").lang_code == "j"


def test_stable_seed_deterministic():
    assert stable_seed("a dark corridor") == stable_seed("a dark corridor")
    assert stable_seed("a dark corridor") != stable_seed("a bright corridor")


def test_karaoke_chunks_smaller_and_complete():
    scene = {"subtitle": " ".join(["word"] * 40), "duration": 12.0}
    normal = rm.caption_chunks(scene)
    karaoke = rm.caption_chunks(scene, max_chars=20, max_dur=1.4)
    assert len(karaoke) > len(normal)
    assert len(" ".join(c["text"] for c in karaoke).split()) == 40


def test_music_moods_expanded():
    assert set(rm.MUSIC_MOODS) == {"calm", "upbeat", "cinematic", "corporate", "lofi", "dark", "inspirational"}
    for mood, cfg in rm._MUSIC_MOODS.items():
        assert len(cfg["progressions"]) >= 1


def test_estimate_endpoint_ranges():
    r = client.post("/api/estimate", json={"target_minutes": 5, "resolution": "1920x1080"}).json()
    lo, hi = r["total_sec_range"]
    assert 0 < lo <= r["total_sec_p50"] <= hi
    assert r["beats"] >= r["scenes"] >= 4
    assert "images" in r["stages_sec"]


def test_music_upload_and_listing(tmp_path):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 8000)
    r = client.post("/api/music/upload", json={
        "name": "test-track.wav",
        "data_b64": base64.b64encode(buf.getvalue()).decode(),
        "license_note": "unit test tone"})
    assert r.status_code == 200
    listing = client.get("/api/music").json()
    assert any(t["name"] == "test-track.wav" and t.get("license_note") == "unit test tone" for t in listing["tracks"])
    assert all("path" not in t for t in listing["tracks"])  # no server path leak
    from studio.server import store as _store
    (_store.data_dir / "music" / "test-track.wav").unlink(missing_ok=True)
    (_store.data_dir / "music" / "test-track.wav.license.json").unlink(missing_ok=True)


def test_produce_gate_blocks_until_models_ready(monkeypatch):
    import studio.downloads as dl
    monkeypatch.setattr(dl, "is_model_downloaded", lambda mid, store=None: False)
    monkeypatch.delenv("STUDIO_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("STUDIO_IMAGE_PROVIDER", raising=False)
    monkeypatch.setenv("STUDIO_LLM_PROVIDER", "auto")
    monkeypatch.setenv("STUDIO_IMAGE_PROVIDER", "auto")
    r = client.post("/api/produce", json={"topic": "How gravity works explained for beginners",
                                          "niche": "science explained", "target_minutes": 1})
    assert r.status_code == 409
    assert "still installing" in r.json()["detail"]


def test_wizard_has_no_model_step():
    app_tsx = (ROOT / "apps/web/src/App.tsx").read_text()
    assert "const steps = ['Channel', 'Design', 'Brand & voice', 'Autonomy']" in app_tsx
    assert "Which Mac do you have?" not in app_tsx
    assert "DesignPicker" in app_tsx  # interactive design choice inside wizard


def test_wizard_complete_ensures_channel():
    from studio.server import store as _s
    _s.conn.execute("PRAGMA foreign_keys=OFF")
    for tbl in ("jobs", "videos", "assets", "publish_records", "performance_snapshots", "ideas", "channels"):
        _s.conn.execute(f"DELETE FROM {tbl}")
    _s.conn.commit()
    _s.conn.execute("PRAGMA foreign_keys=ON")
    assert client.get("/api/channels").json() == []
    r = client.post("/api/wizard/complete")
    assert r.status_code == 200
    chans = client.get("/api/channels").json()
    assert len(chans) == 1  # skipping wizard can never leave Settings dead-ended
