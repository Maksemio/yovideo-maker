"""Resumable model download manager (F2 + hardening).

Persisted to download_jobs in SQLite (survives restarts), resumable via
huggingface_hub cache, benchmark-result checked (a failed bench = failed
job, never silent "done"), cooperative cancel.
"""
from __future__ import annotations

import os
import threading
import time
import uuid

from .tiers import MODELS_BY_ID

_jobs: dict[str, dict] = {}
_cancelled: set[str] = set()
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


def _upd(store, job_id: str, **kw):
    with _lock:
        if job_id in _jobs:
            _jobs[job_id].update(kw)
    if store is not None:
        try:
            cur = _jobs.get(job_id, {})
            store.upsert_download_job(
                job_id, cur.get("model_id", ""), kw.get("status", cur.get("status", "queued")),
                kw.get("downloaded_gb", cur.get("downloaded_gb", 0.0)),
                cur.get("size_gb", 0.0), kw.get("error"))
        except Exception:
            pass


def is_model_downloaded(model_id: str, store=None) -> bool:
    """Present if benchmarked OK on this machine or ≥80% of expected size is in
    the HF cache (download finished, benchmark may be pending)."""
    if store is not None:
        try:
            b = store.latest_benchmarks().get(model_id)
            if b and b.get("ok"):
                return True
        except Exception:
            pass
    spec = MODELS_BY_ID.get(model_id)
    if not spec:
        return False
    return _cache_dir_size(spec["hf_repo"]) >= spec["size_gb"] * 0.8


def missing_tier_models(store, tier: str) -> list[str]:
    from .tiers import tier_plan
    return [m["id"] for m in tier_plan(tier)["models"] if not is_model_downloaded(m["id"], store)]


def _run(job_id: str, model_id: str, store) -> None:
    spec = MODELS_BY_ID[model_id]
    repo = spec["hf_repo"]
    _upd(store, job_id, status="downloading", started_at=time.time())
    try:
        from huggingface_hub import snapshot_download
        os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "1")
        snapshot_download(repo_id=repo)
        if job_id in _cancelled:
            _upd(store, job_id, status="cancelled", finished_at=time.time())
            return
        # RAM budget: never benchmark (loads a second heavy model) while a
        # production job is running — defer until the machine is idle.
        _waited = 0
        while store is not None and _waited < 3600:
            try:
                if not any(j.get("state") == "running" for j in store.list_jobs(limit=50)):
                    break
            except Exception:
                break
            time.sleep(20)
            _waited += 20
        if job_id in _cancelled:
            _upd(store, job_id, status="cancelled", finished_at=time.time())
            return
        _upd(store, job_id, status="benchmarking", downloaded_gb=round(_cache_dir_size(repo), 2))
        import subprocess, sys
        env = dict(os.environ)
        if spec["kind"] == "image":
            env["STUDIO_IMAGE_MODEL"] = repo
        elif spec["kind"] == "llm":
            env["STUDIO_LLM_MODEL_ID"] = repo
        subprocess.run([sys.executable, "-m", "studio.benchmark", spec["benchmark_kind"]],
                       capture_output=True, text=True, timeout=7200, env=env)
        if job_id in _cancelled:
            _upd(store, job_id, status="cancelled", finished_at=time.time())
            return
        # CHECK the benchmark actually passed (old code ignored the result)
        ok = False
        if store is not None:
            b = store.latest_benchmarks()
            ok = any(v.get("ok") for v in b.values() if v.get("model_id") == model_id)
        if not ok:
            _upd(store, job_id, status="failed", finished_at=time.time(),
                 error="downloaded but benchmark did not pass on this Mac (see Models & Hardware)")
            return
        _upd(store, job_id, status="done", finished_at=time.time())
    except Exception as e:
        _upd(store, job_id, status="failed", error=f"{type(e).__name__}: {e}", finished_at=time.time())


def start_downloads(model_ids: list[str], store) -> list[dict]:
    """Sequential downloads (one at a time): predictable bandwidth/RAM on
    small Macs; each is benchmarked before the next starts."""
    out = []
    valid = [m for m in model_ids if m in MODELS_BY_ID]
    jobs_created = []
    for mid in valid:
        with _lock:
            active = any(j["model_id"] == mid and j["status"] in ("queued", "downloading", "benchmarking")
                         for j in _jobs.values())
        if active:
            continue
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "model_id": mid, "repo": MODELS_BY_ID[mid]["hf_repo"],
               "size_gb": MODELS_BY_ID[mid]["size_gb"], "status": "queued", "downloaded_gb": 0.0}
        with _lock:
            _jobs[jid] = job
        if store is not None:
            try:
                store.upsert_download_job(jid, mid, "queued", 0.0, job["size_gb"])
            except Exception:
                pass
        jobs_created.append((jid, mid))
        out.append(job)
    if jobs_created:
        def _seq():
            for jid, mid in jobs_created:
                if jid in _cancelled:
                    _upd(store, jid, status="cancelled")
                    continue
                _run(jid, mid, store)
        threading.Thread(target=_seq, daemon=True).start()
    return out


def list_jobs(store=None) -> list[dict]:
    with _lock:
        jobs = [dict(j) for j in _jobs.values()]
    for j in jobs:
        if j["status"] == "downloading":
            # Cap at expected size: FLUX cache holds a duplicate single-file
            # copy (23.7 GB raw) vs 16 GB pipeline expectation.
            j["downloaded_gb"] = round(min(j.get("size_gb") or 0, _cache_dir_size(j["repo"])) if j.get("size_gb") else _cache_dir_size(j["repo"]), 2)
        elif j.get("size_gb") and (j.get("downloaded_gb") or 0) > j["size_gb"]:
            j["downloaded_gb"] = j["size_gb"]  # historical rows recorded raw cache size
    if store is not None:
        try:
            db_jobs = store.list_download_jobs_db(limit=50)
            db_ids = {j["id"] for j in db_jobs}
            jobs = jobs + [j for j in db_jobs if j["id"] not in db_ids or j["id"] not in {x["id"] for x in jobs}]
            # DB rows are authoritative after restart; in-memory wins while active
            by_id = {j["id"]: j for j in jobs}
            for j in db_jobs:
                if j["id"] not in by_id:
                    by_id[j["id"]] = j
            jobs = list(by_id.values())
        except Exception:
            pass
    # Final cap for ALL rows (DB-merged historical rows recorded raw cache size,
    # e.g. FLUX 23.7 GB on disk vs 16.0 GB expected pipeline size).
    for j in jobs:
        if j.get("size_gb") and (j.get("downloaded_gb") or 0) > j["size_gb"]:
            j["downloaded_gb"] = j["size_gb"]
    return jobs


def get_job(job_id: str, store=None) -> dict | None:
    with _lock:
        j = _jobs.get(job_id)
        if j:
            j = dict(j)
            if j["status"] == "downloading":
                raw = _cache_dir_size(j["repo"])
                j["downloaded_gb"] = round(min(j.get("size_gb") or 0, raw) if j.get("size_gb") else raw, 2)
            return j
    if store is not None:
        try:
            for row in store.list_download_jobs_db(limit=200):
                if row["id"] == job_id:
                    return row
        except Exception:
            pass
    return None


def cancel_job(job_id: str, store=None) -> bool:
    _cancelled.add(job_id)
    with _lock:
        if job_id in _jobs:
            _jobs[job_id]["status"] = "cancelled"
    if store is not None:
        try:
            cur = get_job(job_id, store) or {}
            store.upsert_download_job(job_id, cur.get("model_id", ""), "cancelled",
                                      cur.get("downloaded_gb", 0.0), cur.get("size_gb", 0.0), "cancelled by user")
        except Exception:
            pass
    return True
