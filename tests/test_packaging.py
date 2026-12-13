"""Packaging-chain guarantees (the acceptance criteria from the channel side):
story-shaped topics from the niche, a real video title, hook+chapters
description with NO provider leakage, clean tags, fiction-first category,
and script titles parsed from LLM output."""
import re

from studio.autopilot import Autopilot
from studio.db import Store
from studio.pipeline import build_description, build_tags, clean_display_title
from studio.providers import TemplateLLM, parse_script_json
from studio.publishing import youtube_category_id
from studio.research_engine import niche_story_topic

SCIFI_NICHE = ("Cinematic Science Fiction Mystery Stories. Original fictional "
               "science-fiction stories featuring mysterious space transmissions, "
               "alien civilizations, first contact, abandoned spacecraft, "
               "unexplored planets, artificial intelligence, psychological "
               "mysteries and cosmic horror.")


def test_story_topic_is_story_shaped_not_meta():
    t = niche_story_topic(SCIFI_NICHE, [], attempt=0)
    assert t["fiction"] is True
    assert not t["title"].lower().startswith("deep dive")
    assert len(t["title"]) <= 60
    assert t["premise"], "story topic needs a premise for the writer"
    # contains niche motif vocabulary (signal/spacecraft/planet/contact...)
    assert any(w in t["title"].lower() for w in
               ("signal", "station", "ship", "spacecraft", "contact", "planet",
                "transmission", "static", "europa", "void", "message", "colony", "arrival"))


def test_story_topic_varies_and_dedupes():
    seen = []
    titles = []
    for a in range(5):
        t = niche_story_topic(SCIFI_NICHE, seen, attempt=a)
        titles.append(t["title"])
        seen.append(t["title"])
    assert len(set(x.lower() for x in titles)) == 5, titles


def test_nonfiction_niche_gets_clean_deep_dive():
    t = niche_story_topic("Personal finance tips for beginners")
    assert t["fiction"] is False
    assert t["title"] == "Deep dive: Personal finance tips for beginners"


def test_research_fallback_queues_story_title():
    import tempfile
    from pathlib import Path
    store = Store(Path(tempfile.mkdtemp()))
    ch = store.create_channel("Orbit Chan", niche=SCIFI_NICHE)
    out = Autopilot(store).research_cycle(ch["id"])
    assert out["ideas_created"] >= 1
    topic = out["fallback_idea"]
    assert topic and not topic.lower().startswith("deep dive"), topic


def test_script_title_parsed_from_llm_json():
    out = parse_script_json(
        '{"title": "The Whispering Signal from Europa", "scenes": '
        '[{"narration": "a"}, {"narration": "b"}]}', "topic x", "niche", "prov")
    assert out["title"] == "The Whispering Signal from Europa"
    out2 = parse_script_json('{"scenes": [{"narration": "a"}, {"narration": "b"}]}',
                             "fallback topic", "niche", "prov")
    assert out2["title"] == "fallback topic"
    assert TemplateLLM().write_script("My Topic", "niche", 0.2)["title"] == "My Topic"


def test_clean_display_title_strips_meta():
    assert clean_display_title("Deep dive: Cinematic Science Fiction Mystery Stories", "x") == \
        "Cinematic Science Fiction Mystery Stories"
    assert clean_display_title("", "The Whispering Signal") == "The Whispering Signal"
    assert len(clean_display_title("word " * 40, "x")) <= 100


def test_tags_are_genre_clean_and_capped():
    tags = build_tags("The Whispering Signal from Europa",
                      "The Whispering Signal from Europa", SCIFI_NICHE)
    assert "dive:" not in tags and "deep" not in [t.lower() for t in tags]
    assert any("science fiction" in t.lower() for t in tags)
    assert any("cosmic horror" in t.lower() for t in tags)
    assert len(tags) <= 15
    assert sum(len(t) + 1 for t in tags) <= 480


def test_description_hook_chapters_no_leakage():
    d = build_description(
        display_title="The Whispering Signal from Europa", niche=SCIFI_NICHE,
        chapters=[{"start_sec": 0, "title": "Signal from the Void"},
                  {"start_sec": 75, "title": "First Contact"},
                  {"start_sec": 754, "title": "The Truth"}],
        first_narration="A faint pulse cuts through deep space. It is not a star. It is waiting.",
        fiction=True)
    assert d.startswith("A faint pulse cuts through deep space.")
    assert "0:00 Signal from the Void" in d
    assert "1:15 First Contact" in d
    assert "12:34 The Truth" in d
    assert re.search(r"^\d+:\d\d ", d, flags=re.M)
    assert "Produced locally" not in d and "flux" not in d.lower() and "kokoro" not in d.lower()
    assert "0s Signal" not in d  # the old unparseable chapter format
    assert len(d) <= 4900


def test_youtube_category_fiction_before_science():
    # a sci-fi STORY must be Entertainment (24), not Science & Tech (28)
    assert youtube_category_id("The Whispering Signal from Europa science fiction mystery story") == "24"
    assert youtube_category_id("How quantum physics explains space tech") == "28"
    assert youtube_category_id("Learn guitar chords tutorial") == "27"
    assert youtube_category_id("anything", meta_category="10") == "10"
    assert youtube_category_id("") == "24"


def test_parse_script_json_repairs_unescaped_quotes():
    broken = ('{"title": "The Whispering Signal", "scenes": ['
              '{"index": 0, "section": "Hook", "narration": "She whispered "signal detected" into the quiet.", "visual_brief": "a ship bridge at night", "motion": "static"},'
              '{"index": 1, "section": "Arrival", "narration": "The planet turned below them, silent and blue.", "visual_brief": "planet from orbit", "motion": "static"}'
              '], "claims": []}')
    out = parse_script_json(broken, "topic", "niche", "prov")
    assert out["title"] == "The Whispering Signal"
    assert len(out["scenes"]) == 2
    assert 'signal detected' in out["scenes"][0]["narration"]


def test_description_has_no_system_voice():
    for fiction in (True, False):
        d = build_description(display_title="The Whispering Signal", niche=SCIFI_NICHE,
                              chapters=[{"start_sec": 0, "title": "Hook"}],
                              first_narration="A faint pulse cuts through the static. It is not noise.",
                              fiction=fiction)
        assert "YoVideo" not in d and "produced" not in d.lower() and "Made with" not in d


def test_image_prompts_forbid_text():
    """Regression: the old 'no text, no letters...' negation list PRIMED glyphs
    at guidance 1.0. Prompts must contain ZERO text-trigger words and end
    with the positive clean-edges clause."""
    from studio.providers import enhance_image_prompts, TemplateLLM
    out = enhance_image_prompts(["a spaceship on a planet"], "painterly graphic novel style", TemplateLLM())
    p = out[0].lower()
    for trigger in ("no text", "no letters", "no signs", "no writing", "watermark", "graphic novel", "comic illustration"):
        assert trigger not in p, (trigger, p)
    assert p.rstrip(", ").endswith("clean empty edges")


def test_light_bed_deterministic_and_seed_varied():
    from studio.render import generate_light_bed
    from pathlib import Path
    import tempfile
    d = Path(tempfile.mkdtemp())
    a = generate_light_bed(6, d / "a.wav", seed_text="v1|t")
    b = generate_light_bed(6, d / "b.wav", seed_text="v2|t")
    c = generate_light_bed(6, d / "c.wav", seed_text="v1|t")
    assert a.read_bytes() != b.read_bytes()
    assert a.read_bytes() == c.read_bytes()
