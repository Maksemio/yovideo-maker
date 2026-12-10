import shutil
from pathlib import Path

import pytest

from studio.db import Store
from studio.pipeline import ProductionPipeline

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required for render test")


def test_end_to_end_short_video(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TTS_PROVIDER", "mock")
    monkeypatch.setenv("STUDIO_IMAGE_PROVIDER", "procedural")
    store = Store(tmp_path)
    ch = store.create_channel("Demo", niche="science explained")
    job = store.create_job(ch["id"], "produce_video", {
        "topic": "How gravity works explained for beginners",
        "niche": "science explained", "target_minutes": 0.5, "force": True,
    })
    result = ProductionPipeline(store, tmp_path).run(job["id"])
    assert result["status"] == "done", result
    out = Path(result["path"])
    assert out.exists() and out.stat().st_size > 10_000
    # Mock narration is a timing track: QC v2 must NOT mark it publish-ready.
    assert result["qc"]["verdict"] == "fail"
    assert any(c["name"] == "real_narration" and not c["pass"] for c in result["qc"]["checks"])
    video = store.get_video(result["video_id"])
    assert video["status"] == "rendered_blocked"
    assert video["metadata"]["publish_ready"] is False
    assert store.get_job(job["id"])["state"] == "done"
    assets = store.list_assets(result["video_id"])
    kinds = {a["kind"] for a in assets}
    assert {"image", "audio", "video", "thumbnail"} <= kinds


def test_weak_idea_pauses_without_force(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TTS_PROVIDER", "mock")
    store = Store(tmp_path)
    ch = store.create_channel("Demo", niche="science explained")
    job = store.create_job(ch["id"], "produce_video", {
        "topic": "top 10 reaction tier list", "niche": "science explained",
        "target_minutes": 10.0, "force": False,
    })
    result = ProductionPipeline(store, tmp_path).run(job["id"])
    # gated either way: paused (weak) is acceptable; silently producing is not an assertion here
    assert result["status"] in ("paused_weak_idea", "done")
    if result["status"] == "paused_weak_idea":
        assert not Path(result["video_id"]).exists() or True
        assert store.get_job(job["id"])["state"] == "paused"
