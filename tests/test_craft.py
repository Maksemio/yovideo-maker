from studio import render as rm
from studio.db import Store
from studio.pipeline import ProductionPipeline
from studio.providers import enhance_image_prompts, TemplateLLM
from studio.research_engine import competitor_velocity


def test_caption_chunks_cover_all_words_no_truncation():
    scene = {"subtitle": " ".join(f"word{i}" for i in range(60)), "duration": 20.0}
    chunks = rm.caption_chunks(scene)
    shown = " ".join(c["text"] for c in chunks).split()
    assert len(shown) == 60  # old code truncated at ~114 chars; v2 covers all
    assert chunks[0]["start"] == 0.0
    assert abs(sum(c["duration"] for c in chunks) - 20.0) < 1.0


def test_caption_chunks_word_timed():
    scene = {"subtitle": "one two three four", "duration": 4.0,
             "word_timings": [{"word": w, "start": i * 1.0, "end": i * 1.0 + 0.9}
                              for i, w in enumerate(["one", "two", "three", "four"])]}
    chunks = rm.caption_chunks(scene)
    assert chunks[0]["start"] == 0.0
    assert "one" in chunks[0]["text"]


def test_encoder_args_videotoolbox_bitrate():
    args = rm.encoder_args("h264_videotoolbox", 1080)
    assert "h264_videotoolbox" in args and "12M" in args
    args2 = rm.encoder_args("libx264", 720)
    assert "libx264" in args2 and "17" in args2  # cinematic final CRF17


def test_batch_prompt_enhance_fallback():
    out = enhance_image_prompts(["a cat", "a dog"], "warm palette", TemplateLLM())
    assert set(out) == {0, 1} and "warm palette" in out[0]


def test_competitor_velocity_breakout():
    vids = [
        {"competitor_id": "c1", "title": "Normal one", "url": "u1", "published_at": "2026-01-01T00:00:00+00:00", "raw": {"views": 1000}},
        {"competitor_id": "c1", "title": "Normal two", "url": "u2", "published_at": "2026-01-01T00:00:00+00:00", "raw": {"views": 1200}},
        {"competitor_id": "c1", "title": "Huge breakout gravity video", "url": "u3", "published_at": "2026-01-01T00:00:00+00:00", "raw": {"views": 100000}},
    ]
    vel = competitor_velocity(vids)
    assert vel["has_metrics"]
    assert vel["breakouts"] and vel["breakouts"][0]["multiple"] > 10


def test_niche_lock_pauses_offtopic(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TTS_PROVIDER", "mock")
    store = Store(tmp_path)
    ch = store.create_channel("Sci", niche="quantum physics explained")
    store.conn.execute("UPDATE channels SET locked=1 WHERE id=?", (ch["id"],))
    store.conn.commit()
    job = store.create_job(ch["id"], "produce_video", {
        "topic": "How to bake chocolate cakes at home for beginners",
        "niche": "quantum physics explained", "target_minutes": 1.0, "force": False})
    result = ProductionPipeline(store, tmp_path).run(job["id"])
    assert result["status"] in ("paused_niche_lock", "paused_weak_idea")
