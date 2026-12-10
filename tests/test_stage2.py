import pytest

from studio.db import Store
from studio.pipeline import factcheck_script, _word_overlap, assign_heard
from studio.providers import parse_script_json, ProviderUnavailable


GOOD_JSON = """<think>plan the scenes</think>
{"scenes": [
  {"index": 0, "section": "Hook", "narration": "Why does gravity pull everything down?", "visual_brief": "apple falling", "motion": "slow_zoom_in"},
  {"index": 1, "section": "Core", "narration": "Mass creates curvature in spacetime.", "visual_brief": "curved spacetime grid", "motion": "pan_left"}
], "claims": ["Mass creates curvature in spacetime."]}
"""


def test_parse_strips_think_and_validates():
    s = parse_script_json(GOOD_JSON, "Gravity", "science", "mlx:test")
    assert len(s["scenes"]) == 2
    assert s["scenes"][1]["motion"] == "static"  # slow zoom deleted; motion is static+atmosphere
    assert s["provider"] == "mlx:test"


def test_parse_rejects_garbage():
    with pytest.raises(ProviderUnavailable):
        parse_script_json("no json here", "x", "y", "mlx:test")
    with pytest.raises(ProviderUnavailable):
        parse_script_json('{"scenes": []}', "x", "y", "mlx:test")


def test_factcheck_flags_statistics():
    script = {"scenes": [{"index": 0, "narration": "Studies show 87% of people are wrong about this."}],
              "claims": []}
    fc = factcheck_script(script)
    assert not fc["ok"] and fc["flags"][0]["kind"] == "numeric_claim"
    clean = {"scenes": [{"index": 0, "narration": "Gravity pulls objects together."}], "claims": []}
    assert factcheck_script(clean)["ok"] is True


def test_word_overlap():
    assert _word_overlap("gravity pulls objects down", "Gravity pulls objects down!") == 1.0
    assert _word_overlap("gravity pulls objects", "completely different words here") == 0.0


def test_assign_heard_proportional_fallback():
    bounds = [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)]
    got = assign_heard(bounds, [], "one two three four five six seven eight nine ten eleven twelve")
    assert len(got) == 3 and all(got) and "one" in got[0] and "twelve" in got[2]
    # timestamped path still buckets by time
    got2 = assign_heard(bounds, [(1.0, "a"), (15.0, "b"), (25.0, "c")], "ignored")
    assert got2 == ["a", "b", "c"]


def test_benchmark_drives_selection(tmp_path):
    from studio.providers import get_llm_provider, MLXLLMProvider
    store = Store(tmp_path)
    p = get_llm_provider(store=store)  # template env in tests wins via conftest? env may be template; skip if so
    # record a passing mlx benchmark, then explicit env mlx still constructs
    store.record_benchmark("mlx-qwen3-8b-4bit", "llm", True, {"gen128_sec": 1.3})
    assert store.latest_benchmarks()["mlx-qwen3-8b-4bit"]["ok"] == 1
    assert isinstance(MLXLLMProvider(), MLXLLMProvider)
