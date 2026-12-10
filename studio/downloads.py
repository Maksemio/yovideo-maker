"""Resumable model download manager (F2).

Downloads run in background threads via huggingface_hub.snapshot_download
(resumes partial files on retry). Progress = bytes on disk in the HF cache
snapshot dir / expected size. On completion the model is smoke-benchmarked
(isolated subprocess, studio.benchmark) and recorded — auto-selection then
picks it up with no code changes. Nothing downloads without an explicit
confirm from the wizard/installer.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from pathlib import Path

from .tiers import MODELS_BY_ID

_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _cache_dir_size(repo: str) -> float:
    from huggingface_hub import scan_cache_dir
    try:
        for repo_info in scan_cache_dir().repos:
            if repo_info.repo_id == repo:
                return repo_info.size_on_disk / 1e9
    except Exception:
        pass
    return 0.0


def _run(job_id: str, model_id: str, store) -> None:
    spec = MODELS_BY_ID[model_id]
    repo = spec["hf_repo"]
    def upd(**kw):
        with _lock:
            _jobs[job_id].update(kw)
    upd(status="downloading", started_at=time.time())
    try:
        from huggingface_hub import snapshot_download
        os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "1")
        snapshot_download(repo_id=repo)
        upd(status="benchmarking", downloaded_gb=round(_cache_dir_size(repo), 2))
        # smoke-benchmark in an isolated subprocess (records to DB itself)
        import subprocess, sys
        env = dict(os.environ)
        if spec["kind"] == "image":
            env["STUDIO_IMAGE_MODEL"] = repo
        elif spec["kind"] == "llm":
            env["STUDIO_LLM_MODEL_ID"] = repo
        subprocess.run([sys.executable, "-m", "studio.benchmark", spec["benchmark_kind"]],
                       capture_output=True, text=True, timeout=7200, env=env)
        upd(status="done", finished_at=time.time())
    except Exception as e:
        upd(status="failed", error=f"{type(e).__name__}: {e}", finished_at=time.time())


def start_downloads(model_ids: list[str], store) -> list[dict]:
    out = []
    for mid in model_ids:
        if mid not in MODELS_BY_ID:
            continue
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "model_id": mid, "repo": MODELS_BY_ID[mid]["hf_repo"],
               "size_gb": MODELS_BY_ID[mid]["size_gb"], "status": "queued", "downloaded_gb": 0.0}
        with _lock:
            _jobs[jid] = job
        threading.Thread(target=_run, args=(jid, mid, store), daemon=True).start()
        out.append(job)
    return out


def list_jobs() -> list[dict]:
    with _lock:
        jobs = [dict(j) for j in _jobs.values()]
    for j in jobs:
        if j["status"] == "downloading":
            j["downloaded_gb"] = round(_cache_dir_size(j["repo"]), 2)
    return jobs


def get_job(job_id: str) -> dict | None:
    with _lock:
        j = _jobs.get(job_id)
        return dict(j) if j else None
