"""Killable generation workers: python -m studio.workers llm|image

Heavy generation (LLM text, FLUX images, ESRGAN upscale) runs in these
subprocesses so cancellation can TERMINATE the actual GPU work in <5s
(in-process calls can't be interrupted — that was the 61s cancel lag).
Protocol: one JSON object per line on stdin → one JSON response per line
on stdout. All artifacts are written to files; only metadata crosses pipe.

  request:  {"id": 1, "method": "write_script", "params": {...}}
  response: {"id": 1, "ok": true, "result": {...}} | {"id": 1, "ok": false, "error": "..."}
"""
from __future__ import annotations

import json
import sys
import traceback

_PROTO = sys.stdout  # protocol channel; all library prints go to stderr


def _emit(obj) -> None:
    _PROTO.write(json.dumps(obj) + "\n")
    _PROTO.flush()


def _make_llm(params: dict):
    kind = params.get("provider_kind", "mlx")
    model_id = params.get("model_id")
    if kind == "template":
        from .providers import TemplateLLM
        return TemplateLLM()
    if kind == "openrouter":
        from .providers import OpenRouterProvider
        return OpenRouterProvider(api_key=params.get("api_key") or None,
                                  strict_free=bool(params.get("strict_free", True)), store=None)
    from .providers import MLXLLMProvider
    return MLXLLMProvider(model_id=model_id)


def _llm_loop():
    prov = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        try:
            if prov is None or params.get("_respawn"):
                prov = _make_llm(params)
            if method == "write_script":
                result = prov.write_script(params.get("topic", ""), params.get("niche", ""),
                                           float(params.get("target_minutes", 1.0)),
                                           context=params.get("context", ""),
                                           language=params.get("language", "English"))
            elif method == "generate_text":
                result = prov.generate_text(params.get("prompt", ""), max_tokens=int(params.get("max_tokens", 2048)))
            elif method == "transcribe_full":
                from .providers import MLXWhisperSTT as _W
                from pathlib import Path as _P
                result = _W().transcribe_full(_P(params["audio_path"]), **(params.get("kwargs") or {}))
            elif method == "sleep":
                import time as _t
                _t.sleep(float(params.get("seconds", 30)))
                result = "slept"
            elif method == "ping":
                result = "pong"
            else:
                raise ValueError(f"unknown method {method}")
            _emit({"id": rid, "ok": True, "result": result})
        except Exception as e:
            _emit({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})
        pass  # _emit flushes


def _image_loop():
    from .providers import DiffusersImageProvider, RealESRGANUpscaler, LanczosUpscaler
    from pathlib import Path
    prov = None
    prov_model = None
    up = RealESRGANUpscaler()
    lanczos = LanczosUpscaler()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        try:
            if method == "generate":
                _want = params.get("model_id")
                if prov is None or (_want and _want != prov_model):
                    prov = DiffusersImageProvider(_want)
                    prov_model = _want
                ref = params.get("ref_image")
                out = prov.generate(params.get("prompt", ""), Path(params["out_path"]),
                                    width=int(params.get("width", 1024)), height=int(params.get("height", 576)),
                                    seed=params.get("seed"),
                                    ref_image=Path(ref) if ref else None)
                result = str(out)
            elif method == "upscale":
                _p = up.upscale(Path(params["in_path"]), int(params["target_w"]),
                                int(params["target_h"]), Path(params["out_path"]))
                result = {"path": str(_p), "upscaler": getattr(up, "last_upscaler", up.id)}
            elif method == "upscale_lanczos":
                result = str(lanczos.upscale(Path(params["in_path"]), int(params["target_w"]),
                                             int(params["target_h"]), Path(params["out_path"])))
            elif method == "sleep":
                import time as _t
                _t.sleep(float(params.get("seconds", 30)))
                result = "slept"
            elif method == "ping":
                result = "pong"
            else:
                raise ValueError(f"unknown method {method}")
            _emit({"id": rid, "ok": True, "result": result})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            _emit({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})
        pass  # _emit flushes


def _upscale_loop():
    """Separate process: ESRGAN activations never compete with the resident
    FLUX pipeline (16GB) in the image worker."""
    from .providers import RealESRGANUpscaler, LanczosUpscaler
    from pathlib import Path
    up = RealESRGANUpscaler()
    lanczos = LanczosUpscaler()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        try:
            if method == "upscale":
                _p = up.upscale(Path(params["in_path"]), int(params["target_w"]),
                                int(params["target_h"]), Path(params["out_path"]))
                result = {"path": str(_p), "upscaler": getattr(up, "last_upscaler", up.id)}
            elif method == "upscale_lanczos":
                _p = lanczos.upscale(Path(params["in_path"]), int(params["target_w"]),
                                     int(params["target_h"]), Path(params["out_path"]))
                result = {"path": str(_p), "upscaler": lanczos.id}
            elif method == "ping":
                result = "pong"
            else:
                raise ValueError(f"unknown method {method}")
            _emit({"id": rid, "ok": True, "result": result})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            _emit({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})
        pass  # _emit flushes


def _tts_loop():
    from .providers import KokoroTTSProvider
    from pathlib import Path
    cache: dict = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        try:
            if method == "synthesize":
                key = (params.get("voice"), params.get("speed"), params.get("lang_code"))
                prov = cache.get(key)
                if prov is None:
                    prov = KokoroTTSProvider(voice=params.get("voice") or "af_heart",
                                             lang_code=params.get("lang_code"),
                                             speed=float(params.get("speed") or 1.0))
                    cache[key] = prov
                result = prov.synthesize(params.get("text", ""), Path(params["out_path"]))
            elif method == "ping":
                result = "pong"
            else:
                raise ValueError(f"unknown method {method}")
            _emit({"id": rid, "ok": True, "result": result})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            _emit({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})


def main():
    import os as _os
    _os.environ["STUDIO_WORKERS"] = "0"  # workers never spawn sub-workers
    sys.stdout = sys.stderr  # library prints (tqdm, tiles) must not corrupt protocol
    kind = sys.argv[1] if len(sys.argv) > 1 else "llm"
    if kind == "image":
        _image_loop()
    elif kind == "upscale":
        _upscale_loop()
    elif kind == "tts":
        _tts_loop()
    else:
        _llm_loop()


if __name__ == "__main__":
    main()
