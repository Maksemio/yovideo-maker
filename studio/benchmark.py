"""On-device benchmark spike (Stage 1). Each model is measured in its own
subprocess so numbers aren't polluted by other frameworks holding memory.

  studio benchmark            # all four, isolated
  python -m studio.benchmark llm|image|tts|whisper

Results land in the model_benchmarks table + data/benchmarks/latest.json and
drive provider auto-selection (providers._bench_ok). Nothing is "selected"
based on another machine's marketing numbers.
"""
from __future__ import annotations

import json
import resource
import subprocess
import sys
import time
from pathlib import Path


def _rss_gb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9, 2)


def bench_llm() -> dict:
    import os
    from .hardware import probe as _probe_tier_ram
    from .providers import MLXLLMProvider
    _ram = _probe_tier_ram().total_ram_gb
    _default = ("mlx-community/Qwen3-30B-A3B-4bit" if _ram >= 40
                else "mlx-community/gemma-4-12B-it-4bit")
    repo = os.environ.get("STUDIO_LLM_MODEL_ID", _default)
    p = MLXLLMProvider(model_id=repo)
    t0 = time.time()
    p._load()  # warm load (excluded from generation timing below)
    load_sec = round(time.time() - t0, 1)
    t0 = time.time()
    text = p.generate_text("Write two sentences explaining gravity to a 12-year-old.", max_tokens=128)
    gen_sec = round(time.time() - t0, 1)
    words = len(text.split())
    clean = text.replace("<think>", "").split("</think>")[-1].strip()
    from .tiers import MODELS_BY_ID as _MBI
    _mid = next((k for k, v in _MBI.items() if v.get("hf_repo") == repo),
                "mlx-qwen3-4b-4bit" if "4B" in repo else "mlx-qwen3-8b-4bit")
    return {"model_id": _mid, "kind": "llm", "ok": bool(text.strip()),
            "metrics": {"load_sec_cache_warm": load_sec, "gen128_sec": gen_sec,
                        "words_out": words, "word": clean[:200], "rss_gb": _rss_gb()}}


def bench_image() -> dict:
    import os
    from .providers import DiffusersImageProvider
    if not os.environ.get("STUDIO_IMAGE_MODEL"):
        # tier-aware default: professional (32GB) and studio (48GB+) benchmark FLUX,
        # entry/balanced benchmark Dreamlike — never surprise-download 16GB on small Macs
        from .hardware import probe as _pr
        _ram = _pr().total_ram_gb
        os.environ["STUDIO_IMAGE_MODEL"] = ("black-forest-labs/FLUX.2-klein-4B" if _ram > 28
                                            else "dreamlike-art/dreamlike-photoreal-2.0")
    out = Path("data/benchmarks/image_smoke.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    p = DiffusersImageProvider()
    t0 = time.time()
    p.generate("A cinematic illustration of an apple falling from a tree toward Earth, "
               "warm palette, no text", out)
    dt = time.time() - t0
    peak = None
    try:
        import torch
        if torch.backends.mps.is_available():
            peak = round(torch.mps.current_allocated_memory() / 1e9, 2)
    except Exception:
        pass
    return {"model_id": "dreamlike-photoreal-2.0" if "dreamlike" in p.model_id.lower() else "flux.2-klein-4b",
            "kind": "image", "ok": out.exists(),
            "metrics": {"sec_per_image_1024x576": round(dt, 1), "mps_allocated_gb": peak,
                        "rss_gb": _rss_gb(), "sample": str(out)}}


def bench_tts() -> dict:
    from .providers import KokoroTTSProvider
    out = Path("data/benchmarks/kokoro_smoke.wav")
    out.parent.mkdir(parents=True, exist_ok=True)
    p = KokoroTTSProvider()
    text = "Gravity is the force that pulls objects toward one another."
    t0 = time.time()
    res = p.synthesize(text, out)
    dt = time.time() - t0
    audio_sec = res.get("duration_sec") or 0
    return {"model_id": "kokoro-82m", "kind": "tts", "ok": out.exists() and audio_sec > 0,
            "metrics": {"sec": round(dt, 1), "audio_sec": audio_sec,
                        "speed_x": round(audio_sec / max(dt, 0.01), 2),
                        "rss_gb": _rss_gb(), "sample": str(out)}}


def bench_whisper_real() -> dict:
    from .pipeline import _word_overlap
    from .providers import MLXWhisperSTT, MacSayTTSProvider
    wav = Path("data/benchmarks/whisper_probe.wav")
    wav.parent.mkdir(parents=True, exist_ok=True)
    text = "Gravity pulls objects toward one another."
    MacSayTTSProvider().synthesize(text, wav)
    stt = MLXWhisperSTT()
    t0 = time.time()
    heard = stt.transcribe(wav)
    dt = time.time() - t0
    return {"model_id": "mlx-whisper", "kind": "stt", "ok": bool(heard.strip()),
            "metrics": {"sec": round(dt, 1), "overlap": _word_overlap(text, heard),
                        "heard": heard[:200], "rss_gb": _rss_gb()}}


KINDS = {"llm": bench_llm, "image": bench_image, "tts": bench_tts, "whisper": bench_whisper_real}


def _one(kind: str) -> dict:
    try:
        return KINDS[kind]()
    except Exception as e:
        model_ids = {"llm": "mlx-qwen3-8b-4bit", "image": "flux.2-klein-4b",
                     "tts": "kokoro-82m", "whisper": "mlx-whisper"}
        return {"model_id": model_ids[kind], "kind": kind, "ok": False,
                "metrics": {}, "error": f"{type(e).__name__}: {e}"[:500]}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if argv and argv[0] in KINDS:
        result = _one(argv[0])
        try:
            from .db import Store
            Store().record_benchmark(result["model_id"], result["kind"], result["ok"],
                                     result.get("metrics", {}), result.get("error"))
        except Exception:
            pass
        print(json.dumps(result))
        return
    # run all, isolated
    from .db import Store
    store = Store()
    results = []
    for kind in KINDS:
        print(f"benchmarking {kind} (isolated subprocess)…", flush=True)
        r = subprocess.run([sys.executable, "-m", "studio.benchmark", kind],
                           capture_output=True, text=True, timeout=3600)
        line = [l for l in r.stdout.splitlines() if l.startswith("{")]
        result = json.loads(line[-1]) if line else {
            "model_id": kind, "kind": kind, "ok": False, "metrics": {},
            "error": (r.stderr or r.stdout)[-500:]}
        store.record_benchmark(result["model_id"], result["kind"], result["ok"],
                               result.get("metrics", {}), result.get("error"))
        results.append(result)
        print(" ", result["model_id"], "OK" if result["ok"] else "FAIL", result.get("metrics") or result.get("error"))
    out = store.data_dir / "benchmarks" / "latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"results": results,
                               "selected": {"llm": "mlx-qwen3-8b-4bit" if any(r["model_id"] == "mlx-qwen3-8b-4bit" and r["ok"] for r in results) else "template/openrouter",
                                            "image": "flux.2-klein-4b" if any(r["model_id"] == "flux.2-klein-4b" and r["ok"] for r in results) else "procedural-pillow",
                                            "tts": "kokoro-82m" if any(r["model_id"] == "kokoro-82m" and r["ok"] for r in results) else "macos-say",
                                            "stt": "mlx-whisper" if any(r["model_id"] == "mlx-whisper" and r["ok"] for r in results) else "script-aligned"}}, indent=2))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
