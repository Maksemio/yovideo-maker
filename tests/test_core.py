import pytest

from studio.hardware import classify_tier
from studio.providers import (OpenRouterProvider, PaidModelBlocked, TemplateLLM,
                              assert_free, is_free)
from studio.research import score_idea, rank_ideas
from studio.db import Store


def test_tiers():
    assert classify_tier(8)[0] == "entry"
    assert classify_tier(16)[0] == "entry"
    assert classify_tier(24)[0] == "balanced"
    assert classify_tier(32)[0] == "professional"
    assert classify_tier(48)[0] == "studio"
    assert classify_tier(8)[1] < classify_tier(48)[1]


def test_is_free_requires_proven_zero():
    assert is_free({"prompt": "0", "completion": "0"}) is True
    assert is_free({"prompt": "0.0000001", "completion": "0"}) is False
    assert is_free(None) is False
    assert is_free({}) is False


def test_strict_free_blocks_paid_and_unknown():
    with pytest.raises(PaidModelBlocked):
        assert_free("some/model", {"prompt": "1", "completion": "1"}, strict=True)
    with pytest.raises(PaidModelBlocked):
        assert_free("some/model", None, strict=True)
    assert_free("some/model", {"prompt": "0", "completion": "0"}, strict=True)  # no raise
    # non-strict mode permits (explicit user choice, never silent)
    assert_free("some/model", {"prompt": "1", "completion": "1"}, strict=False)


def test_openrouter_complete_refuses_paid_before_network():
    p = OpenRouterProvider(api_key="test-key", strict_free=True)
    with pytest.raises(PaidModelBlocked):
        p.complete("paid/model", [{"role": "user", "content": "hi"}],
                   pricing={"prompt": "0.001", "completion": "0.001"})


def test_template_script_structure():
    s = TemplateLLM().write_script("Why the Moon has phases", "science explained", 1.0)
    assert len(s["scenes"]) >= 3
    assert all(sc["narration"].strip() for sc in s["scenes"])
    # template must not fabricate statistics
    assert not any(ch.isdigit() for sc in s["scenes"] for ch in sc["narration"])


def test_idea_scoring_explainable():
    r = score_idea("How vaccines work: a beginners guide to the science", "science explained", 10)
    assert r["score"] >= 55 and r["verdict"] == "proceed"
    assert "channel_relevance" in r["breakdown"]
    ranked = rank_ideas(["top 10 reaction tier list", "How gravity works explained for beginners"],
                        "science explained")
    assert ranked[0]["score"] > ranked[-1]["score"]


def test_job_recovery_and_checkpoint(tmp_path):
    store = Store(tmp_path)
    ch = store.create_channel("Test", niche="science")
    job = store.create_job(ch["id"], "produce_video", {"topic": "x"})
    store.update_job(job["id"], state="running", checkpoint={"script": {"scenes": []}})
    assert len(store.recover_interrupted()) == 1
    j = store.get_job(job["id"])
    assert j["state"] == "queued"
    assert j["checkpoint"]["script"] == {"scenes": []}  # work preserved


def test_channel_isolation(tmp_path):
    store = Store(tmp_path)
    a = store.create_channel("A", niche="science")
    b = store.create_channel("B", niche="cooking")
    va = store.create_video(a["id"], "job-a", "topic a")
    assert store.get_channel(a["id"])["niche"] == "science"
    assert store.get_video(va)["channel_id"] == a["id"]
    assert store.get_video(va)["channel_id"] != b["id"]
