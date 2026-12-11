"""CLI: hardware, models, produce, serve."""
from __future__ import annotations

import argparse
import json

from .hardware import probe
from .registry import list_models


def main(argv=None):
    p = argparse.ArgumentParser(prog="studio", description="YoVideo Maker — autonomous AI YouTube studio")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("hardware", help="probe this Mac and show the capability tier")
    sub.add_parser("models", help="list the model registry")
    bench = sub.add_parser("benchmark", help="measure installed models on this Mac (isolated subprocesses)")
    bench.add_argument("--kind", choices=["llm", "image", "tts", "whisper"], default=None)
    sub.add_parser("tiers", help="show the hardware tier matrix + this Mac's plan")
    sub.add_parser("tiers-json", help="machine-readable tier plan (used by install.sh)")
    dl = sub.add_parser("download-model", help="download + benchmark one model (resumable)")
    dl.add_argument("model_id")

    prod = sub.add_parser("produce", help="produce a video end-to-end (local providers)")
    prod.add_argument("--topic", required=True)
    prod.add_argument("--niche", default="general knowledge")
    prod.add_argument("--minutes", type=float, default=1.0)
    prod.add_argument("--force", action="store_true", help="produce even if idea score is weak")

    serve = sub.add_parser("serve", help="run the local web app (127.0.0.1:8765)")
    serve.add_argument("--port", type=int, default=8765)

    args = p.parse_args(argv)

    if args.cmd == "hardware" or args.cmd is None:
        print(json.dumps(probe().to_dict(), indent=2))
        return
    if args.cmd == "models":
        for m in list_models():
            print(f"{m['kind']:6} {m['id']:28} {m['provider']:12} RAM {m['ram_gb']}GB  {m['license']}")
        return
    if args.cmd == "benchmark":
        from .benchmark import main as bench_main
        bench_main([args.kind] if args.kind else [])
        return
    if args.cmd == "tiers-json":
        from .hardware import probe as _probe
        from .tiers import tier_for_ram, tier_plan, TIERS as _TIERS
        ram = _probe().total_ram_gb
        print(json.dumps({"ram_gb": ram, "detected_tier": tier_for_ram(ram),
                          "plans": [tier_plan(t) for t in _TIERS]}))
        return
    if args.cmd == "tiers":
        from .hardware import probe as _probe
        from .tiers import tier_for_ram, tier_plan, TIERS
        ram = _probe().total_ram_gb
        print(f"this Mac: {ram} GB -> tier '{tier_for_ram(ram)}'")
        for t in TIERS:
            p = tier_plan(t)
            print(f"{p['label']}: {p['total_gb']} GB models — " + ", ".join(m["id"] for m in p["models"]))
        return
    if args.cmd == "download-model":
        from .db import Store as _Store
        from .downloads import start_downloads, get_job
        import time as _time
        store = _Store()
        jobs = start_downloads([args.model_id], store)
        if not jobs:
            print(f"unknown model id: {args.model_id} (see: studio tiers)")
            return
        jid = jobs[0]["id"]
        print(f"downloading {args.model_id} (job {jid})…")
        while True:
            j = get_job(jid, store)
            print(f"  {j['status']} {j['downloaded_gb']}/{j['size_gb']} GB", flush=True)
            if j["status"] in ("done", "failed", "cancelled"):
                print("result:", j)
                break
            _time.sleep(15)
        return
    if args.cmd == "produce":
        from .db import Store
        from .pipeline import ProductionPipeline
        store = Store()
        ch = store.ensure_default_channel()
        job = store.create_job(ch["id"], "produce_video",
                               {"topic": args.topic, "niche": args.niche,
                                "target_minutes": args.minutes, "force": args.force})
        print(f"job {job['id']} queued…")
        result = ProductionPipeline(store, store.data_dir).run(job["id"])
        print(json.dumps(result, indent=2)[:4000])
        return
    if args.cmd == "serve":
        import uvicorn
        from .server import app, LOG_CONFIG
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_config=LOG_CONFIG)
        return


if __name__ == "__main__":
    main()
