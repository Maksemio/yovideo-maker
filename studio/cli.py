"""CLI: hardware, models, produce, serve."""
from __future__ import annotations

import argparse
import json

from .hardware import probe
from .registry import list_models


def main(argv=None):
    p = argparse.ArgumentParser(prog="studio", description="Autonomous YouTube Studio")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("hardware", help="probe this Mac and show the capability tier")
    sub.add_parser("models", help="list the model registry")
    bench = sub.add_parser("benchmark", help="measure installed models on this Mac (isolated subprocesses)")
    bench.add_argument("--kind", choices=["llm", "image", "tts", "whisper"], default=None)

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
        from .server import app
        uvicorn.run(app, host="127.0.0.1", port=args.port)
        return


if __name__ == "__main__":
    main()
