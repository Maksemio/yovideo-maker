"""Intelligence flywheel + packaging/quality guarantees:
discovery (fake provider), competitor metrics merge, analyze ordering,
channel profile learning, chapter sanitation, title scoring, canonical
style text, locked seeds, tier-aware LLM choice, quota governor."""
import tempfile
from pathlib import Path

from studio import providers as prov
from studio.autopilot import Autopilot
from studio.db import Store
from studio.pipeline import sanitize_chapters, score_title_candidate
from studio.providers import canonical_style_text, scene_seed
from studio.publishing import YouTubeProvider
from studio.render import key_words
from studio.research_engine import (analyze_performance, compute_channel_profile,
                                    deep_research_report, discover_competitors)


def _store(tmp=None):
    return Store(Path(tempfile.mkdtemp()) if tmp is None else tmp)


def test_analyze_latest_is_newest_regardless_of_order():
    snaps = [
        {"video_id": "v1", "checkpoint": "30d", "metrics": {"views": 9999}, "created_at": 300},
        {"video_id": "v1", "checkpoint": "24h", "metrics": {"views": 10}, "created_at": 100},
        {"video_id": "v1", "checkpoint": "7d", "metrics": {"views": 500}, "created_at": 200},
    ]
    out = analyze_performance([{"id": "v1", "title": "T", "status": "published"}], snaps)
    assert out["videos"][0]["latest_views"] == 9999


def test_channel_profile_learns_strong_words():
    videos, snaps = [], []
    for i in range(4):
        videos.append({"id": f"top{i}", "title": f"The Whispering Signal part {i}", "status": "published", "duration_sec": 600})
        snaps.append({"video_id": f"top{i}", "metrics": {"views": 10000 - i * 100, "avg_view_duration_sec": 400}, "created_at": 100 + i})
    for i in range(4):
        videos.append({"id": f"bot{i}", "title": f"Quiet Cooking Morning {i}", "status": "published", "duration_sec": 300})
        snaps.append({"video_id": f"bot{i}", "metrics": {"views": 50, "avg_view_duration_sec": 60}, "created_at": 100 + i})
    prof = compute_channel_profile(videos, snaps)
    assert "whispering" in prof["strong_words"] or "signal" in prof["strong_words"]
    assert prof["videos_analyzed"] == 8


def test_profile_bonus_changes_score():
    prof = {"strong_words": ["signal", "whispering"], "weak_words": ["cooking"]}
    a = deep_research_report("The Whispering Signal", "science fiction mystery stories", "rss-import", [], [], 10.0, profile=prof)
    b = deep_research_report("The Whispering Signal", "science fiction mystery stories", "rss-import", [], [], 10.0)
    assert a["score"] > b["score"]
    assert a["evidence"]["profile_adjustment"] > 0


class FakeYT:
    def __init__(self, store):
        self.store = store

    def connected(self):
        return True

    def own_channel_id(self):
        return "UCown000000000000000001"

    def search_channels(self, query, max_results=10):
        return [{"channel_id": "UCrivalAAAAAAAAAAAAAAAA", "title": "Signal Frontiers"},
                {"channel_id": "UCown000000000000000001", "title": "Mine"}]

    def channel_stats(self, ids):
        return {i: {"title": "Signal Frontiers", "subscribers": 500000, "view_count": 50000000,
                    "video_count": 300, "uploads_playlist": "UUrival"} for i in ids}


def test_discovery_adds_competitors_and_skips_own():
    st = _store()
    ch = st.create_channel("Mine", niche="science fiction mystery stories")
    added = discover_competitors(st, ch["id"], "science fiction mystery stories", yt=FakeYT(st))
    assert len(added) == 1
    assert "UCrival" in added[0]["channel_url"]
    assert added[0]["source"] == "discovery"
    # second run: no duplicates
    again = discover_competitors(st, ch["id"], "science fiction mystery stories", yt=FakeYT(st))
    assert again == []


def test_discovery_quota_guard():
    st = _store()
    ch = st.create_channel("Mine", niche="science fiction mystery stories")
    st.set_setting("YT_QUOTA_DATE", __import__("datetime").date.today().isoformat())
    st.set_setting("YT_QUOTA_UNITS", "9900")
    assert discover_competitors(st, ch["id"], "science fiction mystery stories", yt=FakeYT(st)) is None  # None = quota-skipped (no stamp)


def test_quota_ok_reserves_upload():
    st = _store()
    st.set_setting("YT_QUOTA_DATE", __import__("datetime").date.today().isoformat())
    st.set_setting("YT_QUOTA_UNITS", "9000")
    assert YouTubeProvider.quota_ok(st, 400) is True
    assert YouTubeProvider.quota_ok(st, 1650) is False


def test_chapter_sanitation():
    chs = [{"title": "Hook", "start_sec": 0}, {"title": "Hook", "start_sec": 20},
           {"title": "The Door That Wasn't There", "start_sec": 100},
           {"title": "The Door That Wasn't There", "start_sec": 200},
           {"title": "x" * 90, "start_sec": 300}]
    out = sanitize_chapters(chs)
    titles = [c["title"] for c in out]
    assert titles[0] == "Hook"
    assert all(len(t) <= 52 for t in titles)
    assert len([t for t in titles if "Door" in t]) == 2  # second renamed with (2)
    assert out[0]["start_sec"] == 0.0


def test_title_scoring_prefers_curiosity():
    assert score_title_candidate("The Whispering Signal from Europa") > \
        score_title_candidate("The Other Side from a Dead Zone of Space — Full dark sci-fi Story")


def test_thumbnail_punch_words():
    assert key_words("The Whispering Signal from Europa", max_words=3) == "WHISPERING SIGNAL EUROPA"
    assert "10" in key_words("10 Years the Signal Vanished", max_words=3)


def test_canonical_style_drops_exclusions():
    out = canonical_style_text("Cinematic painterly graphic novel. Never use anime, cartoons, 3D renders. Dark, mysterious mood.")
    assert "anime" not in out and "cartoons" not in out
    assert "painterly" in out and "Dark" in out


def test_scene_seed_locking():
    a = scene_seed("vid1", 3, "Mara")
    b = scene_seed("vid1", 3, "Mara")
    c = scene_seed("vid1", 3, "Jonas")
    assert a == b and a != c
    assert scene_seed("vid1", 3, "Mara", variation=1) != a


def test_tier_llm_choice_respects_ram(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_LLM_PROVIDER", raising=False)
    st = _store(tmp_path)
    for mid in ("mlx-qwen3-30b-a3b-4bit", "mlx-gemma-4-12b-4bit", "mlx-qwen3-14b-4bit", "mlx-qwen3-8b-4bit", "mlx-qwen3-4b-4bit"):
        st.record_benchmark(mid, "llm", True, {"words_out": 10})
    old = dict(prov._RAM_CACHE)
    try:
        # Universal default: Gemma-4-12B on 16/24/32GB; Qwen3-30B only on Studio (48GB+)
        prov._RAM_CACHE["gb"] = 24.0
        p = prov.get_llm_provider(store=st)
        assert p.model_id == "mlx-community/gemma-4-12B-it-4bit", p.model_id
        prov._LLM_SINGLETONS.clear()
        prov._RAM_CACHE["gb"] = 32.0
        p2 = prov.get_llm_provider(store=st)
        assert p2.model_id == "mlx-community/gemma-4-12B-it-4bit", p2.model_id
        prov._LLM_SINGLETONS.clear()
        prov._RAM_CACHE["gb"] = 64.0
        p3 = prov.get_llm_provider(store=st)
        assert p3.model_id == "mlx-community/Qwen3-30B-A3B-4bit", p3.model_id
    finally:
        prov._RAM_CACHE.clear(); prov._RAM_CACHE.update(old)
        prov._LLM_SINGLETONS.clear()


def test_brief_story_rotation_and_dedupe():
    from studio.research_engine import brief_story_topic, is_brief_channel, STORY_TYPES
    brief = "CINEMATIC ASTRONAUT AND MYSTERIOUS ALIEN PLANET STORIES " * 20
    assert is_brief_channel(brief)
    used, titles = [], []
    for a in range(8):
        t = brief_story_topic(brief, titles, used, attempt=a)
        assert t["story_type"] in {x["key"] for x in STORY_TYPES}
        assert t["title"] not in titles
        assert t["planet"] and t["premise"]
        titles.append(t["title"])
        used.append(t["story_type"])
    # rotation: first 8 picks cover all 8 types exactly once (least-used first)
    assert len(set(used)) == 8, used


def test_script_prompt_has_retention_rules():
    from studio.providers import script_prompt
    p = script_prompt("The Whispering Signal", "science fiction mystery stories", 5)
    assert "RETENTION" in p and "no greetings" in p.lower()
    assert "visual_brief must never mention" in p
