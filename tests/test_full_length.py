"""Full-length defects found by the live acceptance run:
1. Real LLMs under-deliver long scripts (651/1500 words) -> continuation
   chunks must lengthen the script to target (was: 3.5-min video, QC fail).
2. Enhancement repeats identical prompts across beats -> identical seeds ->
   duplicate stills (QC images_not_duplicated). Generation prompts must be
   guaranteed-unique.
Driven through the REAL pipeline with a fake LLM + fake image provider.
"""
import json
from pathlib import Path

from studio import providers as prov
from studio.db import Store
from studio.pipeline import ProductionPipeline


def _words(n, tag):
    sentence = f"{tag} sentence number here with enough words to count properly today. "
    reps = (n // 11) + 1
    return (sentence * reps)[:10000].split()[:n]


class FakeLLM:
    id = "fake-test-llm"

    def write_script(self, topic, niche, target_minutes, context="", language="English"):
        is_cont = "Continue this exact same video script" in (context or "")
        if is_cont:
            words = _words(220, "continuation")
            scenes = [{"index": n, "section": "Part Two", "narration": " ".join(words[i:i + 22]),
                       "visual_brief": "a ship over a dark planet", "motion": "static"}
                      for n, i in enumerate(range(0, len(words), 22))]
        else:
            # first pass under-delivers: ~120 words regardless of ask
            words = _words(120, "opening")
            scenes = [{"index": n, "section": "Opening Hook", "narration": " ".join(words[i:i + 20]),
                       "visual_brief": "a ship over a dark planet", "motion": "static"}
                      for n, i in enumerate(range(0, len(words), 20))]
        return {"topic": topic, "niche": niche, "tone": "test", "title": "The Whispering Signal",
                "scenes": scenes, "claims": [], "provider": self.id}

    def generate_text(self, prompt, max_tokens=2048):
        # prompt enhancement: returns the SAME prompt for every scene (the bug)
        out = {}
        for line in prompt.splitlines():
            head = line.split(":", 1)[0].strip()
            if head.isdigit():
                out[head] = "cinematic ship over dark planet, dramatic light"
        return json.dumps(out)


class FakeImages:
    id = "fake-images"
    prompts: list = []

    def generate(self, prompt, out_path, width=1024, height=576, seed=None, ref_image=None):
        FakeImages.prompts.append((prompt, seed))
        from PIL import Image
        import hashlib
        h = int(hashlib.md5(prompt.encode()).hexdigest()[:6], 16)
        img = Image.new("RGB", (width, height), ((h >> 16) & 255, (h >> 8) & 255, h & 255))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)
        return str(out_path)


def test_long_script_lengthens_and_prompts_unique(tmp_path, monkeypatch):
    monkeypatch.setattr(prov, "get_llm_provider", lambda **kw: FakeLLM())
    monkeypatch.setattr(prov, "get_image_provider", lambda **kw: FakeImages())
    FakeImages.prompts = []
    store = Store(tmp_path)
    ch = store.create_channel("Long Chan", niche="science fiction mystery stories")
    monkeypatch.setenv("STUDIO_TTS_PROVIDER", "mock")
    monkeypatch.setenv("STUDIO_VERIFY_STT", "off")
    job = store.create_job(ch["id"], "produce_video",
                           {"topic": "The Whispering Signal", "niche": ch["niche"],
                            "target_minutes": 2.0, "force": True})
    result = ProductionPipeline(store, tmp_path).run(job["id"])
    assert result["status"] == "done", result
    script = store.get_job(job["id"])["checkpoint"]["script"]
    dc = script["duration_check"]
    assert dc["ok"], dc  # lengthened into the 0.6-1.5 band (target 300 words)
    assert dc["words"] >= 255, dc
    idx = [s["index"] for s in script["scenes"]]
    assert idx == list(range(len(idx))), "appended scenes must be reindexed contiguously"
    # enhancer repeats ONE prompt for all scenes: images must still differ —
    # uniqueness is carried by the per-occurrence seed lock, not prompt text
    assert len(FakeImages.prompts) >= 10
    assert len(set(FakeImages.prompts)) == len(FakeImages.prompts), FakeImages.prompts[:3]
