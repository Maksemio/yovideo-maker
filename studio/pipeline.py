"""Production orchestrator: research → script → storyboard → images → TTS →
subtitles → render → QC → thumbnail/metadata. Durable: every stage writes a
checkpoint into the job row, so a crash/sleep resumes instead of restarting.
Deterministic workflow conducting provider tools — never a free-running agent.
"""
from __future__ import annotations

import json
import logging
import os as _os
import shutil
import subprocess
from pathlib import Path

from . import providers as prov
from .research import score_idea
from . import render as render_mod

logger = logging.getLogger("yovideo.pipeline")


def autopilot_models_ready(store) -> tuple[bool, str]:
    """Autopilot honesty gate: never silently degrade to template script /
    procedural art / mock voice. Ready = a real LLM (downloaded MLX or an
    OpenRouter key) AND a benchmarked real image model. Env-forced builtin
    providers (tests) pass through."""
    if _os.environ.get("STUDIO_LLM_PROVIDER") == "template" and \
            _os.environ.get("STUDIO_IMAGE_PROVIDER") == "procedural":
        return True, ""
    try:
        from .downloads import is_model_downloaded
        _llm_ok = any(is_model_downloaded(m, store)
                      for m in ("mlx-qwen3-8b-4bit", "mlx-qwen3-4b-4bit")) or \
            bool(_os.environ.get("OPENROUTER_API_KEY"))
    except Exception as e:
        logger.warning("llm readiness check failed: %s", e)
        _llm_ok = False
    _img_ok = prov._bench_ok(store, "flux.2-klein-4b") or prov._bench_ok(store, "dreamlike-photoreal-2.0")
    if not _llm_ok:
        return False, "no real LLM ready (MLX model not downloaded/benchmarked and no OpenRouter key)"
    if not _img_ok:
        return False, "no real image model ready (FLUX/Dreamlike not downloaded+benchmarked on this Mac)"
    return True, ""

_TAG_STOP = {"the", "and", "from", "with", "into", "that", "this", "what", "when", "your", "you", "are", "was", "were", "has", "have", "its", "it", "a", "an", "of"}


def _fmt_ts(sec: float) -> str:
    """YouTube chapter timestamp: m:ss (a bare '90s' does NOT parse as a chapter)."""
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def clean_display_title(raw: str, fallback_topic: str) -> str:
    """The title viewers see. Strips meta prefixes; never an explainer shell."""
    t = " ".join(str(raw or "").split()).strip().strip("“”\"\'")
    for pre in ("Deep dive:", "Deep Dive:", "Understanding ", "Video: "):
        if t.lower().startswith(pre.lower()):
            t = t[len(pre):].strip()
            break
    if not t or len(t) < 4:
        t = " ".join(str(fallback_topic or "Untitled").split()).strip()
        if t.lower().startswith("deep dive:"):
            t = t.split(":", 1)[1].strip() or t
    if len(t) > 100:
        t = t[:97].rsplit(" ", 1)[0].strip()
    return t.rstrip(" .") or "Untitled"


def sanitize_chapters(chapters: list) -> list:
    """Professional chapter list: deduped single-line titles (<=48 chars),
    merged when <40s apart, capped at 14 — YouTube renders these verbatim,
    so LLM section spam ('The X That Wasn't There' x8) must not ship."""
    out: list = []
    seen: dict = {}
    for c in chapters or []:
        t = " ".join(str(c.get("title", "")).split()).strip()[:48] or "Chapter"
        start = float(c.get("start_sec", 0) or 0)
        if out and start - float(out[-1]["start_sec"]) < 40:
            continue  # too close to previous chapter — merge
        n = seen.get(t.lower(), 0)
        seen[t.lower()] = n + 1
        if n:
            t = f"{t} ({n + 1})"
        out.append({"title": t, "start_sec": round(start, 1)})
    if len(out) > 14:
        keep = out[:2] + out[2:-1:2][:10] + out[-2:]
        out = sorted(keep, key=lambda c: c["start_sec"])
    if out:
        out[0]["start_sec"] = 0.0
    return out


_TITLE_CURIO = ("secret", "hidden", "never", "impossible", "last", "discovered", "truth",
                "vanished", "missing", "forbidden", "unknown", "silent", "whisper")


def score_title_candidate(t: str, profile: dict | None = None, patterns: dict | None = None) -> float:
    """Packaging score: curiosity + specificity - verbosity, adjusted by the
    learned ChannelProfile (words that historically win CTR on THIS channel)
    and competitor title patterns. Deterministic."""
    tl = (t or "").lower()
    score = 0.0
    score += 3.0 * sum(1 for w in _TITLE_CURIO if w in tl)
    _has_digit = any(ch.isdigit() for ch in tl)
    _has_q = "?" in (t or "")
    score += 2.0 if _has_digit else 0.0
    score += 1.5 if _has_q else 0.0
    score += 1.0 if 25 <= len(t or "") <= 60 else 0.0
    if len(t or "") > 70:
        score -= 2.0
    if len(t or "") > 90:
        score -= 3.0
    if profile:
        _words_t = set(tl.replace("'", " ").replace(":", " ").split())
        _strong = {str(w).lower() for w in (profile.get("strong_words") or []) + (profile.get("strong_ctr_words") or [])}
        _weak = {str(w).lower() for w in (profile.get("weak_words") or []) + (profile.get("weak_ctr_words") or [])}
        score += 2.0 * len(_words_t & _strong)
        score -= 1.5 * len(_words_t & _weak)
    if patterns:
        _bo = patterns.get("breakouts") or {}
        if _bo.get("digit_share", 0) > 0.3 and _has_digit:
            score += 1.5
        if _bo.get("question_share", 0) > 0.3 and _has_q:
            score += 1.5
        if _bo.get("curiosity_share", 0) > 0.4:
            score += 1.0 * sum(1 for w in _TITLE_CURIO if w in tl)
    return score


def build_tags(display_title: str, topic: str, niche: str) -> list[str]:
    """Real YouTube tags: the title phrase + genre tags from the niche +
    cleaned title/topic words. Capped to YouTube limits (~500 chars total)."""
    tl = (niche or "").lower()
    genre_rules = [
        (("science fiction", "sci-fi"), ["science fiction story", "sci-fi story", "space mystery"]),
        (("cosmic horror",), ["cosmic horror"]),
        (("psychological",), ["psychological mystery"]),
        (("horror",), ["horror story"]),
        (("mystery",), ["mystery story"]),
        (("fiction", "stories", "story"), ["original story"]),
        (("comic", "graphic novel"), ["graphic novel", "dark comic"]),
        (("space", "planet", "alien"), ["deep space"]),
    ]
    tags: list[str] = []
    def _add(t):
        t = " ".join(str(t).split()).strip(" ,")
        if t and len(t) <= 60 and t.lower() not in {x.lower() for x in tags}:
            tags.append(t)
    _add(display_title)
    for keys, gs in genre_rules:
        if any(k in tl for k in keys):
            for g in gs:
                _add(g)
    for w in f"{display_title} {topic}".lower().replace(":", " ").replace("?", "").split():
        w = w.strip(",.!\"'")
        if len(w) > 2 and w not in _TAG_STOP:
            _add(w)
    out, total = [], 0
    for t in tags:
        if len(out) >= 15 or total + len(t) + 1 > 480:
            break
        out.append(t); total += len(t) + 1
    return out


def build_description(*, display_title: str, niche: str, chapters: list, first_narration: str, fiction: bool) -> str:
    """Channel-ready description: hook first, real m:ss chapters, no provider
    leakage. Under YouTube's 5,000-char limit."""
    lines: list[str] = []
    if fiction:
        hook = " ".join(str(first_narration or "").split())
        if hook:
            # first two sentences as the hook
            parts = hook.replace("?", "?|").replace("!", "!|").replace(".", ".|").split("|")
            hook = "".join(parts[:2]).strip()[:300]
        genre_bits = [g for g, keys in (("science-fiction", ("science fiction", "sci-fi")),
                                        ("mystery", ("mystery",)), ("cosmic horror", ("horror",)),
                                        ("psychological", ("psychological",))) if any(k in (niche or "").lower() for k in keys)]
        genre = " ".join(genre_bits) if genre_bits else "original"
        lines.append(hook or f"{display_title} — an {genre} story.")
        lines.append("")
        lines.append(f"An original {genre} story.")
    else:
        lines.append(f"{display_title} — a clear, structured breakdown.")
    if chapters:
        lines.append("")
        lines.append("Chapters:")
        for c in chapters:
            lines.append(f"{_fmt_ts(c.get('start_sec', 0))} {c.get('title', '')}")
    tags = build_tags(display_title, display_title, niche)
    hashtags = " ".join("#" + t.replace(" ", "") for t in tags
                         if len(t.replace(" ", "")) <= 25 and t.replace(" ", "").isalnum())[:120]
    lines.append("")
    if fiction:
        lines.append("Subscribe for more stories like this.")
    if hashtags:
        lines.append(hashtags)
    desc = "\n".join(lines)
    return desc[:4900]


# ---------------------------------------------------------------- QC ------
def probe_video(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    info = {"exists": path.exists(), "size_bytes": path.stat().st_size if path.exists() else 0}
    if ffprobe and path.exists():
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries",
             "stream=codec_type,width,height,avg_frame_rate:format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60)
        try:
            data = json.loads(r.stdout or "{}")
            info["duration_sec"] = float(data.get("format", {}).get("duration", 0) or 0)
            streams = data.get("streams", [])
            info["has_audio"] = any(s.get("codec_type") == "audio" for s in streams)
            v = next((s for s in streams if s.get("codec_type") == "video"), {})
            info["width"], info["height"] = v.get("width"), v.get("height")
        except Exception:
            pass
    return info


def _ffmpeg_filter_stats(path: Path) -> dict:
    """One decode pass collecting blackdetect + volumedetect + loudness stats.
    Returns measured values; missing ffmpeg -> empty (checks degrade to probe-only)."""
    ffmpeg = shutil.which("ffmpeg")
    out = {}
    if not ffmpeg or not path.exists():
        return out
    try:
        r = subprocess.run(
            [ffmpeg, "-v", "info", "-i", str(path),
             "-vf", "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=3", "-af",
             "volumedetect,loudnorm=print_format=json", "-f", "null", "-"],
            capture_output=True, text=True, timeout=1200)
        err = r.stderr or ""
        # black intervals
        import re as _re
        blacks = _re.findall(r"black_start:([\d.]+).*?black_end:([\d.]+).*?black_duration:([\d.]+)", err, _re.S)
        out["black_total_sec"] = round(sum(float(d) for _, _, d in blacks), 2)
        m = _re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", err)
        out["max_volume_db"] = m.group(1) if m else None
        m2 = _re.search(r'"input_i"\s*:\s*"(-?[\d.]+)"', err)
        out["loudness_i"] = float(m2.group(1)) if m2 else None
        _frz = _re.findall(r"freeze_duration:\s*([\d.]+)", err)
        out["freeze_max_sec"] = max((float(x) for x in _frz), default=0.0)
        out["decode_ok"] = r.returncode == 0
    except Exception as e:
        out["error"] = str(e)
    return out


def _avg_hash(image_path: Path) -> str | None:
    try:
        from PIL import Image
        with Image.open(image_path) as im:
            small = im.convert("L").resize((8, 8))
            px = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
            avg = sum(px) / len(px)
            return "".join("1" if p > avg else "0" for p in px)
    except Exception:
        return None


def qc_video(path: Path, expected_scenes: int, scenes: list[dict] | None = None,
             images: list[str] | None = None, tts_used: str = "", target_width: int = 1280,
             target_minutes: float | None = None) -> dict:
    """QC v2 — gating checks. A silent, black, caption-truncated, or
    loudness-wrong video FAILS (previously 5 shallow checks passed all)."""
    checks = []
    info = probe_video(path)
    dur = info.get("duration_sec") or 0
    stats = _ffmpeg_filter_stats(path) if info["exists"] else {}
    checks.append({"name": "file_exists", "pass": info["exists"] and info["size_bytes"] > 10_000,
                   "detail": f"{info['size_bytes']} bytes"})
    checks.append({"name": "decode_ok", "pass": bool(stats.get("decode_ok", info["exists"])),
                   "detail": str(stats.get("decode_ok"))})
    checks.append({"name": "has_audio", "pass": bool(info.get("has_audio")), "detail": str(info.get("has_audio"))})
    checks.append({"name": "duration_positive", "pass": dur > 0, "detail": f"{dur}s"})
    if target_minutes:
        exp = target_minutes * 60
        # Upper guard is min(1.25x target, 870s): the 15:00 unverified-YouTube
        # limit is a hard ceiling regardless of nominal target.
        checks.append({"name": "duration_vs_target", "pass": exp * 0.9 <= dur <= min(exp * 1.25, 870),
                       "detail": f"actual {round(dur)}s vs target ~{round(exp)}s"})
    # A/V sync truth: probe duration must match the sum of scene (narration)
    # durations — catches xfade-fallback drift and trim errors.
    if scenes:
        _sum_dur = sum(float(sc.get("duration") or 0) for sc in scenes)
        checks.append({"name": "duration_sync", "pass": abs(dur - _sum_dur) <= 2.0,
                       "detail": f"probe {round(dur,1)}s vs narration sum {round(_sum_dur,1)}s"})
        _frz = stats.get("freeze_max_sec") or 0.0
        checks.append({"name": "not_frozen", "pass": _frz < 4.0,
                       "detail": f"longest freeze {_frz}s"})
    checks.append({"name": "resolution_ok", "pass": (info.get("width") or 0) >= int(target_width * 0.9),
                   "detail": f"{info.get('width')}x{info.get('height')} (target {target_width}w)"})
    checks.append({"name": "scenes_present", "pass": expected_scenes > 0, "detail": f"{expected_scenes} scenes"})
    # not mostly black
    black = stats.get("black_total_sec")
    checks.append({"name": "not_mostly_black",
                   "pass": black is not None and dur > 0 and black / dur < 0.3,
                   "detail": f"black {black}s / {round(dur,1)}s"})
    # not silent (digital silence / mock-silent)
    mv = stats.get("max_volume_db")
    silent = mv in ("-inf", None) and stats.get("decode_ok")
    checks.append({"name": "audio_not_silent", "pass": not silent and mv != "-inf",
                   "detail": f"max_volume {mv} dB"})
    # loudness near -14 LUFS (lenient window; loudnorm usually lands ±1)
    li = stats.get("loudness_i")
    checks.append({"name": "loudness_ok", "pass": li is not None and (-17 <= li <= -11),
                   "detail": f"integrated {li} LUFS (target -14)"})
    # captions cover every narration word (no truncation bug)
    if scenes:
        missing = 0
        for sc in scenes:
            chunks = render_mod.caption_chunks(sc)
            shown = " ".join(c["text"] for c in chunks).split()
            need = sc.get("subtitle", "").split()
            if len(shown) < len(need):
                missing += len(need) - len(shown)
        checks.append({"name": "captions_complete", "pass": missing == 0,
                       "detail": f"missing words: {missing}"})
    # duplicate images (average-hash collisions)
    if images:
        hashes = [h for h in (_avg_hash(Path(p)) for p in images) if h]
        dupes = len(hashes) - len(set(hashes))
        checks.append({"name": "images_not_duplicated", "pass": dupes <= max(1, int(len(hashes) * 0.05)),
                       "detail": f"{dupes} duplicate stills"})
    # mock narration never publishable
    checks.append({"name": "real_narration", "pass": "mock" not in (tts_used or "").lower(),
                   "detail": tts_used or "unknown"})
    passed = sum(1 for c in checks if c["pass"])
    return {"checks": checks, "passed": passed, "total": len(checks),
            "score": round(100 * passed / len(checks), 1),
            "verdict": "pass" if passed == len(checks) else "fail",
            "probe": info, "stats": stats}


# ------------------------------------------------------- fact-check -------
import re

_NUMERIC_CLAIM = re.compile(r"\d+(?:\.\d+)?\s*(%|percent|million|billion|trillion|years? old|x\b)", re.I)
_ABSOLUTE = re.compile(r"\b(always|never|everyone|nobody|all experts|proven fact)\b", re.I)


def factcheck_script(script: dict, fictional: bool = False) -> dict:
    """Flag sentences carrying statistics/absolutes. Template scripts contain
    none by construction; LLM scripts get flagged for a repair pass, and any
    remainder is surfaced in metadata/QC (never silently shipped clean).
    Fiction (mystery/sci-fi stories) uses absolutes as narrative style —
    only numeric claims are flagged there."""
    flags = []
    declared = {c.strip().lower() for c in script.get("claims", [])}
    for sc in script.get("scenes", []):
        text = sc.get("narration", "")
        for m in _NUMERIC_CLAIM.finditer(text):
            if text.strip().lower() not in declared:
                flags.append({"scene": sc.get("index"), "kind": "numeric_claim",
                              "text": text[:160], "match": m.group(0)})
                break
        if not fictional and _ABSOLUTE.search(text):
            flags.append({"scene": sc.get("index"), "kind": "absolute_claim", "text": text[:160]})
    return {"flags": flags, "declared_claims": script.get("claims", []),
            "ok": len(flags) == 0, "fictional": fictional}


def _word_overlap(a: str, b: str) -> float:
    wa = {w.strip(",.!?;:\"'").lower() for w in a.split() if w.strip()}
    wb = {w.strip(",.!?;:\"'").lower() for w in b.split() if w.strip()}
    if not wa:
        return 1.0
    return round(len(wa & wb) / len(wa), 3)


def assign_heard(bounds: list[tuple[float, float]], heard_words: list, full_text: str) -> list[str]:
    """Assign heard words to scenes. With real word timestamps, bucket by time;
    without them (mlx-whisper default), split the transcript proportionally to
    scene durations — far better than dumping everything into scene 0."""
    if heard_words:
        out = []
        for s0, s1 in bounds:
            out.append(" ".join(w for st, w in heard_words if s0 - 0.5 <= st < s1))
        if any(out):
            return out
    words = full_text.split()
    if not words or not bounds:
        return [""] * len(bounds)
    total = sum(s1 - s0 for s0, s1 in bounds) or 1.0
    out, idx = [], 0
    for si, (s0, s1) in enumerate(bounds):
        if si == len(bounds) - 1:
            out.append(" ".join(words[idx:]))
        else:
            take = round(len(words) * (s1 - s0) / total)
            out.append(" ".join(words[idx:idx + take]))
            idx += take
    return out


def split_beats(scenes: list[dict], beat_words: int = 34) -> list[dict]:
    """Split long narration scenes into visual beats (shared by pipeline and
    the script-edit endpoint so edited videos get the same panel rhythm)."""
    out = []
    for sc in scenes:
        words = (sc.get("narration") or "").split()
        if len(words) <= beat_words * 1.4:
            out.append({**sc, "image_prompt": sc.get("visual_brief") or sc.get("image_prompt") or "",
                        "transition": "crossfade", "beat": 0})
            continue
        sentences, cur = [], []
        for w in words:
            cur.append(w)
            if w.rstrip('"').endswith((".", "!", "?")) and len(cur) >= beat_words // 2:
                sentences.append(" ".join(cur)); cur = []
        if cur:
            sentences.append(" ".join(cur))
        chunks, buf = [], []
        for s in sentences:
            if len(" ".join(buf).split()) + len(s.split()) > beat_words and buf:
                chunks.append(" ".join(buf)); buf = [s]
            else:
                buf.append(s)
        if buf:
            chunks.append(" ".join(buf))
        if len(chunks) < 2:  # punctuation-free long scene: hard-split by words
            chunks = [" ".join(words[i:i + beat_words]) for i in range(0, len(words), beat_words)]
        for bi, chunk in enumerate(chunks):
            variant = "wide view, subject upper two-thirds" if bi == 0 else ("closer view of the same scene" if bi == 1 else "different viewpoint on the same scene")
            out.append({**sc, "narration": chunk,
                        "image_prompt": f"{sc.get('visual_brief') or sc.get('image_prompt') or ''}, {variant}",
                        "transition": "panel_cut", "beat": bi})
    for i, sc in enumerate(out):
        sc["index"] = i
    return out


# ------------------------------------------------------------- pipeline ---
STAGES = ["research", "script", "factcheck", "storyboard", "images", "tts", "stt_verify", "render", "qc", "thumbnail"]


_PRODUCTION_LOCK = __import__("threading").Lock()


class ProductionPipeline:
    def __init__(self, store, data_dir: Path):
        self.store = store
        self.data_dir = Path(data_dir)

    _STAGE_DEADLINES = {"script": 1500, "images": 14400, "tts": 2400, "stt_verify": 2400,
                       "render": 5400, "qc": 2400, "storyboard": 600, "research": 1200, "thumbnail": 1200}

    def _ckpt(self, job: dict, **kw):
        import time as _t
        cp = dict(job.get("checkpoint") or {})
        # cancellation: emergency stop / cancel endpoint sets state=cancelled in DB
        try:
            cur = self.store.get_job(job["id"])
            if cur and cur.get("state") == "cancelled":
                raise InterruptedError("cancelled by user")
        except InterruptedError:
            raise
        except Exception:
            pass
        new_stage = kw.get("stage")
        # Watchdog: a stage exceeding its deadline is wedged — kill workers
        # (frees GPU/RAM) and fail loudly instead of hanging the scheduler.
        _cur_stage = new_stage or cp.get("stage")
        _started = float(cp.get("stage_started_at") or 0)
        _limit = self._STAGE_DEADLINES.get(str(_cur_stage or ""), 0)
        if _limit and _started and new_stage == cp.get("stage"):
            import time as _tw
            if _tw.time() - _started > _limit:
                try:
                    prov.kill_all_workers()
                except Exception:
                    pass
                raise RuntimeError(f"watchdog: stage {_cur_stage} exceeded {_limit}s — workers terminated")
        if new_stage and new_stage != cp.get("stage"):
            now = _t.time()
            hist = list(cp.get("stage_history") or [])
            prev = cp.get("stage")
            if prev and cp.get("stage_started_at"):
                durs = dict(cp.get("stage_durations") or {})
                durs[prev] = round(now - float(cp["stage_started_at"]), 1)
                cp["stage_durations"] = durs
            hist.append({"stage": new_stage, "at": round(now, 1)})
            cp["stage_history"] = hist
            cp["stage_started_at"] = round(now, 1)
        cp.update(kw)
        self.store.update_job(job["id"], checkpoint=cp, state=kw.get("state", "running"))
        return cp

    def run(self, job_id: str) -> dict:
        # ONE production at a time per process (RAM budget + no duplicate
        # renders): dispatch threads and the scheduler tick serialize here.
        with _PRODUCTION_LOCK:
            return self._run_locked(job_id)

    def _run_locked(self, job_id: str) -> dict:
        import time as _time
        _t_start = _time.time()
        stage_timings: dict[str, float] = {}
        degraded: list[str] = []  # honesty ledger: every silent-fallback downgrade, surfaced on the video
        job = self.store.get_job(job_id)
        if not job:
            raise ValueError(f"job {job_id} not found")
        self.store.update_job(job_id, attempts=(job.get("attempts") or 0) + 1)
        job = self.store.get_job(job_id)
        payload = job["payload"]
        channel = self.store.get_channel(job["channel_id"]) or {}
        niche = payload.get("niche") or channel.get("niche") or "general knowledge"
        topic = payload["topic"]
        target_minutes = float(payload.get("target_minutes", 1.0))
        # output resolution: payload > channel brand > 720p default
        _brand = channel.get("brand_json") if isinstance(channel.get("brand_json"), dict) else {}
        _res = str(payload.get("resolution") or (_brand or {}).get("output_resolution") or "2560x1440")
        try:
            target_w, target_h = (int(x) for x in _res.lower().split("x"))
        except Exception:
            target_w, target_h = 1280, 720
        cp = dict(job.get("checkpoint") or {})

        video_id = cp.get("video_id")
        if not video_id:
            video_id = self.store.create_video(job["channel_id"], job_id, topic)
            cp = self._ckpt(job, video_id=video_id)
            job = self.store.get_job(job_id)
        vdir = self.data_dir / "videos" / video_id
        vdir.mkdir(parents=True, exist_ok=True)
        # attempt-aware timing: resumed stages must not absorb downtime/sleep
        try:
            cp = dict(cp)
            cp["stage_started_at"] = round(_time.time(), 1)
            cp["attempt_started_at"] = round(_time.time(), 1)
            self.store.update_job(job_id, checkpoint=cp)
            job = self.store.get_job(job_id)
            cp = dict(job.get("checkpoint") or {})
        except Exception:
            pass

        try:
            # 0 autopilot honesty gate: models ready, or pause LOUDLY (the
            # manual endpoint 409s the same way; autopilot previously bypassed
            # it and silently degraded to template/procedural/mock).
            if payload.get("autopilot") and not payload.get("force"):
                _ready, _why = autopilot_models_ready(self.store)
                if not _ready:
                    self.store.update_job(job_id, state="paused",
                                          error=f"Autopilot paused: {_why}. Finish model installs (Dashboard), then it retries next cycle.")
                    self.store.update_video(video_id, status="paused_models", metadata={"error": _why})
                    self.store.log_event("production_paused_models", f"Video paused — models not ready: {_why}",
                                         channel_id=job["channel_id"], video_id=video_id, job_id=job_id, actor="autopilot")
                    return {"status": "paused_models", "video_id": video_id}
            # Stage-exclusive RAM budget: only the LLM lives during script work
            try:
                prov.free_heavy_models(except_kind="llm")
            except Exception:
                logger.warning("pre-script model unload failed", exc_info=True)
            # 1 research / idea gate ------------------------------------
            if "idea" not in cp:
                cp = self._ckpt(job, stage="research")  # label BEFORE scoring work
                job = self.store.get_job(job_id)
                idea = score_idea(topic, niche, target_minutes)
                cp = self._ckpt(job, idea=idea)
                job = self.store.get_job(job_id)
                _deep = payload.get("deep_score")
                if idea["score"] < 55 and not (_deep and _deep >= 55) and not payload.get("force") and not payload.get("force_gates"):
                    self.store.update_job(job_id, state="paused",
                                          error=f"Weak idea (score {idea['score']}). "
                                                "Resubmit with force=true or a sharper angle.")
                    self.store.update_video(video_id, status="paused_weak_idea", metadata={"idea": idea})
                    return {"status": "paused_weak_idea", "video_id": video_id, "idea": idea}
                # niche lock (enforced in code, not just UI text): a locked channel
                # rejects off-niche topics regardless of phrasing tricks.
                _locked = bool(channel.get("locked"))
                _relevance = (idea.get("breakdown") or {}).get("channel_relevance", 0)
                if _locked and _relevance < 18 and not payload.get("force") and not payload.get("force_gates"):
                    self.store.update_job(job_id, state="paused",
                                          error=f"Niche lock: relevance {_relevance} < 18 for locked channel.")
                    self.store.update_video(video_id, status="paused_niche_lock", metadata={"idea": idea})
                    return {"status": "paused_niche_lock", "video_id": video_id, "idea": idea}
                stage_timings["research"] = round(_time.time() - _t_start, 1)

            # 2 script ---------------------------------------------------
            if "script" not in cp:
                cp = self._ckpt(job, stage="script")  # label BEFORE the long LLM call
                job = self.store.get_job(job_id)
                llm = prov.get_llm_provider(strict_free=self.store.strict_free_mode, store=self.store)
                # Research context + language reach the writer (previously the
                # whole evidence report was computed then discarded).
                _rc = payload.get("research_context") or {}
                _ctx_parts = []
                if isinstance(_rc, dict) and _rc:
                    _ev = _rc.get("evidence") or {}
                    _phr = [p.get("phrase") for p in (_ev.get("topic_phrases") or []) if p.get("phrase")]
                    if _phr:
                        _ctx_parts.append(f"Competitors in this niche keep returning to: {', '.join(_phr[:4])}.")
                    _br = [b for b in (_ev.get("breakouts") or []) if b.get("title")]
                    if _br:
                        _ctx_parts.append("Breakout competitor videos: " + "; ".join(
                            f"'{b['title']}' ({b.get('multiple')}x its channel median)" for b in _br[:3]))
                    _ex = [e.get("title") for e in (_ev.get("related_examples") or []) if e.get("title")]
                    if _ex:
                        _ctx_parts.append("Related competitor videos: " + "; ".join(f"'{t}'" for t in _ex[:4]))
                    if _rc.get("original_angle_hint"):
                        _ctx_parts.append(f"Suggested original angle: {_rc['original_angle_hint']}")
                    if _rc.get("premise"):
                        _ctx_parts.append(f"Story premise to realise faithfully: {_rc['premise']}")
                    if _ev.get("own_history_note"):
                        _ctx_parts.append(f"Channel history: {_ev['own_history_note']}.")
                    try:
                        import json as _js
                        _prof = _js.loads(self.store.feature(f"CHANNEL_PROFILE:{job['channel_id']}", "") or "{}")
                        if _prof.get("median_retention_pct") is not None and _prof["median_retention_pct"] < 35:
                            _ctx_parts.append(f"Viewers drop early on this channel (median retention {_prof['median_retention_pct']}%). "
                                              "Open with the central mystery in the first 30 seconds — no slow setup, no greeting.")
                        if _prof.get("strong_ctr_words"):
                            _ctx_parts.append(f"Title words that historically earn clicks here: {', '.join(_prof['strong_ctr_words'][:6])}.")
                    except Exception:
                        pass
                try:
                    import json as _js3
                    _prof_store = _js3.loads(self.store.feature(f"CHANNEL_PROFILE:{job['channel_id']}", "") or "{}")
                    if _prof_store.get("median_retention_pct") is not None and _prof_store["median_retention_pct"] < 35:
                        _ctx_parts.append(f"Viewers drop early on this channel (median retention {_prof_store['median_retention_pct']}%). "
                                          "Open with the central mystery in the first 30 seconds — no slow setup, no greeting.")
                    if _prof_store.get("strong_ctr_words"):
                        _ctx_parts.append(f"Title words that historically earn clicks here: {', '.join(_prof_store['strong_ctr_words'][:6])}.")
                except Exception:
                    pass
                _research_ctx = "\n".join(_ctx_parts)
                _lang_codes = {"en": "English", "es": "Spanish", "de": "German", "fr": "French",
                               "it": "Italian", "pt": "Portuguese", "hi": "Hindi", "ja": "Japanese",
                               "zh": "Mandarin Chinese"}
                _language = _lang_codes.get(str(channel.get("language") or "en").lower()[:2], "English")
                def _write(top, nic, mins):
                    try:
                        return llm.write_script(top, nic, mins, context=_research_ctx, language=_language)
                    except TypeError:
                        return llm.write_script(top, nic, mins)
                try:
                    script = _write(topic, niche, target_minutes)
                except Exception as e:
                    _cur = self.store.get_job(job_id)
                    if _cur and _cur.get("state") == "cancelled":
                        raise InterruptedError("cancelled by user")
                    # Quota/auth death on the cloud brain: PAUSE (don't silently
                    # degrade to template junk) unless the user forced it.
                    _is_or = type(llm).__name__ == "OpenRouterProvider"
                    _msg = str(e).lower()
                    if _is_or and not payload.get("force") and any(k in _msg for k in ("429", "quota", "rate", "unauthorized", "401", "403", "no provably-free", "key not set")):
                        self.store.update_job(job_id, state="paused",
                                              error=f"Cloud brain unavailable ({e}). Reconnect OpenRouter or set BRAIN_BOOST=local.")
                        self.store.update_video(video_id, status="paused_quota", metadata={"error": str(e)})
                        return {"status": "paused_quota", "video_id": video_id}
                    if payload.get("autopilot") and not payload.get("force"):
                        self.store.update_job(job_id, state="paused",
                                              error=f"Autopilot paused: real LLM failed ({type(llm).__name__}: {e}). "
                                                    "No template fallback in Auto mode — fix the model/key, it retries next cycle.")
                        self.store.update_video(video_id, status="paused_llm", metadata={"error": str(e)})
                        self.store.log_event("production_paused_llm", f"Video paused — LLM failed, no silent template fallback: {e}",
                                             channel_id=job["channel_id"], video_id=video_id, job_id=job_id, actor="autopilot")
                        return {"status": "paused_llm", "video_id": video_id}
                    degraded.append(f"template script fallback ({type(llm).__name__} failed: {e})")
                    script = prov.TemplateLLM().write_script(topic, niche, target_minutes)
                    script["provider_note"] = f"{type(llm).__name__} failed ({e}); template fallback used"
                # duration gate: word count must roughly match the requested length
                def _words(s):
                    return sum(len(sc.get("narration", "").split()) for sc in s.get("scenes", []))
                # Calibrate to the REAL narration pace (Kokoro ≈185wpm measured,
                # not the assumed 150): a 10-min target must PLAY ≥10:00.
                _tts_env = _os.environ.get("STUDIO_TTS_PROVIDER", "")
                _brand_voice = ""
                try:
                    _bv = channel.get("brand_json") if isinstance(channel.get("brand_json"), dict) else {}
                    _brand_voice = str((_bv or {}).get("voice") or "")
                except Exception:
                    _brand_voice = ""
                _wpm = 175.0 if (_tts_env == "kokoro" or str(payload.get("voice") or "").startswith("kokoro")
                                 or _brand_voice.startswith("kokoro") or (not _tts_env and not _brand_voice)) else 150.0
                if _tts_env == "say":
                    _wpm = 165.0
                # Measured pace from recent TTS assets (words/duration of past
                # jobs) beats any constant — clamp sane, fall back to hint.
                try:
                    _mw = 0.0; _md = 0.0
                    for _pj in self.store.list_jobs(limit=30):
                        _pcp = _pj.get("checkpoint") or {}
                        _psc = (_pcp.get("script") or {}).get("scenes") or []
                        _ptts = _pcp.get("tts_assets") or []
                        if _psc and _ptts:
                            _mw += sum(len(x.get("narration", "").split()) for x in _psc)
                            _md += sum(float(x.get("duration_sec") or 0) for x in _ptts)
                    if _md > 120:
                        _wpm = max(120.0, min(220.0, _mw / _md * 60.0))
                except Exception:
                    pass
                # YouTube unverified channels hard-limit uploads at 15:00 —
                # cap the effective target so actuals always land safely under.
                _eff_target = min(float(target_minutes), 12.5)
                if _eff_target != float(target_minutes):
                    logger.warning("target %smin clamped to 12.5min (YouTube 15min unverified limit)", target_minutes)
                _expected = max(30, int(_eff_target * _wpm * 1.04))
                _w = _words(script)
                _ratio = round(_w / _expected, 2) if _expected else 0
                if (_ratio < 0.6 or _ratio > 1.5) and not isinstance(llm, prov.TemplateLLM):
                    try:
                        _fix = _write(topic, niche, target_minutes * (1.0 / max(_ratio, 0.1)) if _ratio > 0 else target_minutes)
                        if abs(_words(_fix) / _expected - 1) < abs(_ratio - 1):
                            script = _fix
                            _w = _words(script); _ratio = round(_w / _expected, 2)
                    except Exception:
                        logger.warning("duration rewrite pass failed", exc_info=True)
                # Lengthening loop: real LLMs under-deliver long scripts (output
                # caps / short scenes) — append continuation chunks until the
                # word count matches the target. Without this a 10-min video
                # silently renders at ~3.5 min and fails QC duration.
                _cont_rounds = 0
                _small_chunks = 0
                while _ratio < 0.92 and _cont_rounds < 9 and not isinstance(llm, prov.TemplateLLM):
                    self._ckpt(job, stage="script")  # cancellation checkpoint between chunks
                    _remaining_min = max(1.0, (_expected - _w) / _wpm)
                    _last = (script["scenes"][-1].get("narration", "") if script.get("scenes") else "")
                    _secs = ", ".join(dict.fromkeys(str(x.get("section", "")) for x in script["scenes"] if x.get("section")))
                    _tail_scenes = "\n".join(
                        f"- [{x.get('section', '')}] {x.get('narration', '')[:200]}" for x in script["scenes"][-3:])
                    _ctx2 = (_research_ctx + f"\nContinue this exact same video script from scene {len(script['scenes'])} — "
                                             f"do NOT restart the story, no new cold-open hook.\n"
                                             f"Sections so far: {_secs}.\n"
                                             f"Immediately preceding scenes (continue directly from these):\n{_tail_scenes}\n"
                                             f"Write the NEXT part only (new scenes continuing seamlessly, "
                                             f"new section titles — do not repeat earlier scenes, titles, or phrasing). "
                                             f"Aim for about {_remaining_min:.0f} more minutes.")
                    _chunk = None
                    _last_err = None
                    for _attempt in range(3):
                        _mins_try = min(_remaining_min, 3.5) / (2 ** _attempt)
                        try:
                            try:
                                _chunk = llm.write_script(topic, niche, _mins_try, context=_ctx2, language=_language)
                            except TypeError:
                                _chunk = llm.write_script(topic, niche, _mins_try)
                            break
                        except Exception as e:
                            # truncated/invalid JSON on long chunks: retry with
                            # a HALVED ask (smaller output fits reliably)
                            _last_err = e
                            logger.warning("continuation chunk (%.1f min) failed: %s — retrying halved", _mins_try, e)
                    if _chunk is None:
                        degraded.append(f"script continuation failed ({_last_err}); video shorter than target")
                        break
                    _before = _w
                    for _sc in _chunk.get("scenes", []):
                        _sc["index"] = len(script["scenes"])
                        script["scenes"].append(_sc)
                    script.setdefault("claims", []).extend(_chunk.get("claims") or [])
                    _w = _words(script); _ratio = round(_w / _expected, 2) if _expected else 0
                    _cont_rounds += 1
                    if _w - _before < 40:
                        _small_chunks += 1
                        if _small_chunks >= 2:
                            degraded.append("script continuation stalled (<40 words twice); accepting shorter script")
                            break
                    else:
                        _small_chunks = 0
                if _cont_rounds:
                    script["duration_check_rounds"] = _cont_rounds
                script["duration_check"] = {"words": _w, "expected_words": _expected,
                                            "ratio": _ratio, "ok": 0.6 <= _ratio <= 1.5}
                _seen_sec: dict = {}
                for _sc2 in script["scenes"]:
                    _t2 = str(_sc2.get("section", "")).strip()
                    if _t2:
                        _n2 = _seen_sec.get(_t2.lower(), 0)
                        _seen_sec[_t2.lower()] = _n2 + 1
                        if _n2:
                            _sc2["section"] = f"{_t2} ({_n2 + 1})"
                # 2b fact-check: one repair pass on flagged scenes, then re-flag
                _fictional = any(k in (niche + " " + topic).lower() for k in
                                 ("mystery", "sci-fi", "science fiction", "story", "stories", "fiction", "tale", "horror"))
                fc = factcheck_script(script, fictional=_fictional)
                if fc["flags"] and not isinstance(llm, prov.TemplateLLM):
                    try:
                        flagged_text = "\n".join(f["text"] for f in fc["flags"])
                        repair_prompt = (
                            "Rewrite these narration lines removing any invented statistics, "
                            "dates, or absolute claims. Keep meaning and length. Output JSON only: "
                            '{"lines": ["...", "..."]}\n\n' + flagged_text)
                        if hasattr(llm, "generate_text"):
                            out = llm.generate_text(repair_prompt, max_tokens=1024)
                        else:
                            model = llm.pick_free_text_model()
                            out = llm.complete(model["id"], [{"role": "user", "content": repair_prompt}],
                                               pricing=model["pricing"])
                        import json as _json
                        lines = _json.loads(out[out.find("["):out.rfind("]") + 1])
                        by_scene = {}
                        for f, ln in zip(fc["flags"], lines):
                            by_scene.setdefault(f["scene"], ln)
                        for sc in script["scenes"]:
                            if sc["index"] in by_scene and str(by_scene[sc["index"]]).strip():
                                sc["narration"] = str(by_scene[sc["index"]]).strip()
                        script["factcheck_repair"] = "applied"
                    except Exception as e:
                        degraded.append(f"fact-check repair failed: {e}")
                        script["factcheck_repair"] = f"failed: {e}"
                _fictional = any(k in (niche + " " + topic).lower() for k in
                                 ("mystery", "sci-fi", "science fiction", "story", "stories", "fiction", "tale", "horror"))
                fc = factcheck_script(script, fictional=_fictional)
                script["factcheck"] = fc
                cp = self._ckpt(job, stage="script", script=script)
                job = self.store.get_job(job_id)

            # 3 storyboard (with beat splitting: long narration scenes become
            # multiple visual beats so a 10-min video has 70+ panels, not 30
            # held stills — the direct fix for "images are not enough")
            if "storyboard" not in cp:
                cp = self._ckpt(job, stage="storyboard")  # label BEFORE split/enhance work
                job = self.store.get_job(job_id)
                storyboard = split_beats(cp["script"]["scenes"], int(payload.get("beat_words") or 34))
                cp = self._ckpt(job, storyboard=storyboard)
                job = self.store.get_job(job_id)

            # 4 images: batch prompt-engineering (one brain call), small-gen +
            # upscale ladder, per-scene checkpointing.
            img_provider = prov.get_image_provider(store=self.store)
            scene_assets = cp.get("scene_assets") or []
            done_idx = {a["index"] for a in scene_assets}
            _ch = self.store.get_channel(job["channel_id"]) or {}
            _brand = _ch.get("brand_json") if isinstance(_ch.get("brand_json"), dict) else {}
            _style_bible = (_brand or {}).get("visual_style", "") if isinstance(_brand, dict) else ""
            if isinstance(_brand, dict) and _brand.get("palette"):
                _style_bible = f"{_style_bible} palette: {_brand['palette']}".strip()
            enhanced = cp.get("enhanced_prompts_v2")  # v2: de-triggered prompts (v1 cache poisoned)
            _char_bible = cp.get("character_bible")
            if enhanced is None:
                cp = self._ckpt(job, stage="images")  # label BEFORE prompt-enhancement LLM call
                job = self.store.get_job(job_id)
                try:
                    _llm = prov.get_llm_provider(strict_free=self.store.strict_free_mode, store=self.store)
                    if _char_bible is None:
                        _char_bible = prov.extract_character_bible(cp["script"]["scenes"], _llm)
                    _briefs = [sc["image_prompt"] for sc in cp["storyboard"]]
                    _enh = prov.enhance_image_prompts(_briefs, _style_bible, _llm,
                                                     context=f"Video topic: {topic}. Channel niche: {niche}.",
                                                     characters=_char_bible)
                    enhanced = {str(k): v for k, v in _enh.items()}
                except Exception as e:
                    logger.warning("image prompt enhancement failed: %s", e)
                    degraded.append("image prompt enhancement failed (raw prompts used)")
                    enhanced = {}
                    _char_bible = _char_bible or []
                _ck_kw = {"enhanced_prompts_v2": enhanced}
                if _char_bible:
                    _ck_kw["character_bible"] = _char_bible  # never cache an empty bible: retry on resume
                cp = self._ckpt(job, stage="images", **_ck_kw)
                job = self.store.get_job(job_id)
            _char_bible = _char_bible or []
            # generation ladder (fast + light): generate LOW (576p), AI-upscale
            # (ESRGAN) to the 2K target — lower activation RAM than 720p/1080p
            # generation, and the upscaler restores the detail that matters.
            if target_h <= 1440:
                gen_w, gen_h = 1152, 648  # oversize: center-crop to 1024x576 drops edge glyphs
            else:
                gen_w, gen_h = 1280, 720
            upscaler = prov.get_upscaler()
            # Stage-exclusive: only FLUX resident during image generation
            try:
                prov.free_heavy_models(except_kind="image")
            except Exception:
                logger.warning("model unload before image stage failed", exc_info=True)
            # Character reference sheets (Flux2Klein image= conditioning):
            # one approved portrait per recurring character, reused as the
            # visual identity anchor for every panel they appear in.
            _char_sheets: dict = {}
            _use_ref = _os.environ.get("STUDIO_REF_CONDITIONING", "0") == "1"
            _want_sheets = _use_ref or True  # sheets are cheap one-time; selective use below
            if _want_sheets and _char_bible and not str(getattr(img_provider, "id", "")).startswith("procedural"):
                _sheet_dir = vdir / "characters"
                for _c in _char_bible:
                    _slug = "".join(ch if ch.isalnum() else "_" for ch in str(_c.get("name", "char")).lower())[:24]
                    _sheet = _sheet_dir / f"{_slug}.png"
                    if not _sheet.exists():
                        try:
                            _sheet_dir.mkdir(parents=True, exist_ok=True)
                            _sheet_prompt = (f"single character portrait, front view, "
                                             f"{prov.sanitize_brief(str(_c.get('descriptor', '')))}, {prov.canonical_style_text(_style_bible)}, plain dark background, every surface plain and unmarked")
                            img_provider.generate(_sheet_prompt, _sheet, width=768, height=768,
                                                  seed=prov.scene_seed(video_id, 0, str(_c.get("name")), 999))
                        except TypeError:
                            try:
                                img_provider.generate(_sheet_prompt, _sheet, width=768, height=768)
                            except Exception as e:
                                logger.warning("character sheet failed for %s: %s", _c.get("name"), e)
                                continue
                        except Exception as e:
                            logger.warning("character sheet failed for %s: %s", _c.get("name"), e)
                            continue
                    if _sheet.exists():
                        _char_sheets[str(_c.get("name"))] = _sheet
            # unique-prompt ledger (seeded from already-generated assets on resume)
            import hashlib as _hl
            _prompt_counts: dict = {}
            try:
                for _a in self.store.list_assets(video_id):
                    if _a.get("kind") == "image":
                        _p = (_a.get("provenance") or {}).get("prompt")
                        if _p:
                            _h = _hl.md5(str(_p).encode()).hexdigest()
                            _prompt_counts[_h] = _prompt_counts.get(_h, 0) + 1
            except Exception:
                logger.warning("could not seed prompt ledger from assets", exc_info=True)
            for sc in cp["storyboard"]:
                if sc["index"] in done_idx:
                    continue
                raw_path = vdir / f"scene_{sc['index']:04d}_raw.png"
                img_path = vdir / f"scene_{sc['index']:04d}.png"
                prov_used = getattr(img_provider, "id", "procedural-pillow")
                prompt = enhanced.get(str(sc["index"])) or sc["image_prompt"]
                # Guaranteed-unique prompts: LLM enhancement repeats prompts
                # across beats, and beats split from one scene share a brief —
                # identical prompt => identical seed => duplicate stills (QC
                # images_not_duplicated). Vary repeats with scene specifics.
                _phash = _hl.md5(prompt.encode()).hexdigest()
                _var = _prompt_counts.get(_phash, 0)  # nth occurrence -> seed variation n (prompt text stays clean)
                _prompt_counts[_phash] = _var + 1
                _matched_char = prov.matched_character(prompt, sc.get("narration", ""), _char_bible)
                _seed = prov.scene_seed(video_id, int(sc["index"]), _matched_char, _var)
                _ref = _char_sheets.get(_matched_char) if _matched_char else None
                if _ref is None and _char_sheets and _matched_char:
                    _ref = _char_sheets.get(_matched_char)
                # selective: reference conditioning costs ~2x/panel — only for close-ups
                if _ref is not None and not any(k in prompt.lower() for k in ("close-up", "close up", "portrait", "face", "headshot")):
                    _ref = None
                gen_info = {"gen": f"{gen_w}x{gen_h}", "target": f"{target_w}x{target_h}",
                            "seed": _seed, "character": _matched_char,
                            "ref_sheet": bool(_ref), "variation": _var}
                try:
                    try:
                        img_provider.generate(prompt, raw_path, width=gen_w, height=gen_h, seed=_seed, ref_image=_ref)
                    except TypeError:
                        try:
                            img_provider.generate(prompt, raw_path, width=gen_w, height=gen_h, seed=_seed)
                        except TypeError:
                            img_provider.generate(prompt, raw_path, width=gen_w, height=gen_h)
                except Exception as e:
                    # guaranteed fallback: never fail a whole video on one provider
                    logger.warning("image provider failed for scene %s: %s", sc.get("index"), e)
                    _d = f"procedural image fallback for scene(s) (provider error: {e})"
                    if _d not in degraded:
                        degraded.append(_d)
                    prov.ProceduralImageProvider().generate(sc["image_prompt"], raw_path)
                    prov_used = "procedural-pillow (fallback)"
                # deterministic glyph cleanup on the RAW panel (before upscale
                # sharpens anything): center-crop margins, then bottom-strip clone-blend
                try:
                    prov.center_crop_image(raw_path, 1024, 576)
                    prov.clean_panel_edges(raw_path)
                except Exception:
                    pass
                # upscale small-gen to target (always available Lanczos fallback)
                try:
                    if prov_used.startswith("procedural"):
                        prov.ProceduralImageProvider().generate(prompt, img_path, width=target_w, height=target_h)
                    else:
                        upscaler.upscale(raw_path, target_w, target_h, img_path)
                        gen_info["upscaler"] = getattr(upscaler, "last_upscaler", None) or getattr(upscaler, "id", "?")
                        if "lanczos" in str(gen_info["upscaler"]) and "ESRGAN" not in str(gen_info["upscaler"]):
                            _d = f"AI upscale unavailable at 2K (used {gen_info['upscaler']})"
                            if _d not in degraded:
                                degraded.append(_d)
                except Exception as _ue:
                    degraded.append(f"upscale to 2K failed ({_ue}); native gen size used")
                    img_path = raw_path
                self.store.add_asset(video_id, "image", str(img_path), sc["index"],
                                     {"provider": prov_used, "prompt": prompt, **gen_info})
                scene_assets.append({"index": sc["index"], "image": str(img_path), "provider": prov_used})
                cp = self._ckpt(job, stage="images", scene_assets=scene_assets,
                                progress={"images_done": len(scene_assets), "images_total": len(cp["storyboard"])})
                job = self.store.get_job(job_id)
            stage_timings["images"] = round(_time.time() - _t_start, 1)

            try:
                prov.free_heavy_models(except_kind="tts")
            except Exception:
                logger.warning("model unload before TTS failed", exc_info=True)
            # 5 tts (brand voice wired; provider recorded once, reused on resume
            # so QC never certifies old mock audio under a new provider's name)
            _brand_tts = channel.get("brand_json") if isinstance(channel.get("brand_json"), dict) else {}
            if payload.get("voice"):
                _brand_tts = {**(_brand_tts or {}), "voice": payload["voice"]}
            tts_provider = prov.get_tts_provider(store=self.store, brand=_brand_tts or {})
            tts_used = cp.get("tts_provider_used") or getattr(tts_provider, "id", "mock")
            if not cp.get("tts_provider_used") and cp.get("tts_assets"):
                try:
                    _prov_rows = [a for a in self.store.list_assets(video_id) if a["kind"] == "audio"]
                    if _prov_rows:
                        tts_used = (_prov_rows[0].get("provenance") or {}).get("provider", tts_used)
                        cp["tts_provider_used"] = tts_used
                except Exception:
                    pass
            tts_assets = {a["index"]: a for a in cp.get("tts_assets", [])}
            duration_by_idx = {}
            for sc in cp["storyboard"]:
                if sc["index"] in tts_assets:
                    duration_by_idx[sc["index"]] = tts_assets[sc["index"]]["duration_sec"]
                    continue
                audio_path = vdir / f"scene_{sc['index']:04d}.wav"
                try:
                    res = tts_provider.synthesize(sc["narration"], audio_path)
                except Exception as e:
                    logger.warning("TTS failed for scene %s: %s", sc.get("index"), e)
                    _d = f"mock tone-TTS fallback (provider error: {e})"
                    if _d not in degraded:
                        degraded.append(_d)
                    res = prov.MockTTSProvider().synthesize(sc["narration"], audio_path)
                    tts_used = "mock-tone-tts (fallback)"
                audio_path = Path(res.get("path", audio_path))
                self.store.add_asset(video_id, "audio", str(audio_path), sc["index"],
                                     {"provider": res.get("provider", tts_used)})
                tts_assets[sc["index"]] = {"index": sc["index"], "audio": str(audio_path),
                                           "duration_sec": res["duration_sec"],
                                           "provider": res.get("provider", tts_used)}
                cp.setdefault("tts_provider_used", res.get("provider", tts_used))
                tts_used = cp["tts_provider_used"]
                duration_by_idx[sc["index"]] = res["duration_sec"]
                cp = self._ckpt(job, stage="tts", tts_assets=list(tts_assets.values()),
                                tts_provider_used=tts_used,
                                progress={"tts_done": len(tts_assets), "tts_total": len(cp["storyboard"])})
                job = self.store.get_job(job_id)

            try:
                prov.free_heavy_models()
            except Exception:
                logger.warning("model unload before STT verify failed", exc_info=True)
            # 5b STT verification: transcribe real narration, compare to script
            if "stt_verify" not in cp:
                cp = self._ckpt(job, stage="stt_verify")  # label BEFORE the Whisper pass
                job = self.store.get_job(job_id)
                want = _os.environ.get("STUDIO_VERIFY_STT", "auto")
                use_whisper = want == "mlx-whisper" or (
                    want == "auto" and prov._bench_ok(self.store, "mlx-whisper"))
                report = {"mode": "mlx-whisper" if use_whisper else "script-aligned (known-text)",
                          "scenes": []}
                if use_whisper:
                    stt = prov.MLXWhisperSTT()
                    try:
                        # one transcription pass over the joined narration (model load once)
                        joined_wav = vdir / "narration_joined.wav"
                        concat_list = vdir / "tts_concat.txt"
                        concat_list.write_text("".join(
                            f"file '{Path(tts_assets[sc['index']]['audio']).resolve()}'\n"
                            for sc in cp["storyboard"]))
                        import subprocess as _sp
                        _sp.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                                 "-i", str(concat_list), "-c:a", "pcm_s16le", "-ar", "16000",
                                 str(joined_wav)], check=True, capture_output=True, timeout=600)
                        try:
                            full = stt.transcribe_full(joined_wav, word_timestamps=True)
                        except TypeError:
                            full = stt.transcribe_full(joined_wav)
                        # assign heard words to scenes by cumulative narration timing
                        bounds, cur = [], 0.0
                        for sc in cp["storyboard"]:
                            d = float(tts_assets[sc["index"]]["duration_sec"])
                            bounds.append((cur, cur + d))
                            cur += d
                        heard_words = []  # (start, word)
                        for seg in full.get("segments", []):
                            for w in seg.get("words", []):
                                heard_words.append((float(w.get("start", 0)), str(w.get("word", ""))))
                        heard_per_scene = assign_heard(bounds, heard_words, full.get("text", ""))
                        for sc, heard in zip(cp["storyboard"], heard_per_scene):
                            s0 = bounds[sc["index"]][0] if sc["index"] < len(bounds) else 0.0
                            wt = [{"word": w.strip(), "start": round(st - s0, 3),
                                   "end": round(st - s0 + 0.25, 3)}
                                  for st, w in heard_words if bounds[sc["index"]][0] - 0.5 <= st < bounds[sc["index"]][1]] \
                                if sc["index"] < len(bounds) else []
                            report["scenes"].append({
                                "index": sc["index"], "overlap": _word_overlap(sc["narration"], heard),
                                "heard": heard[:200], "word_timings": wt})
                    except Exception as e:
                        degraded.append(f"Whisper verification failed ({e}); script-aligned timings used")
                        report["mode"] = f"mlx-whisper failed ({e}); script-aligned fallback"
                        report["scenes"] = []
                cp = self._ckpt(job, stage="stt_verify", stt_verify=report)
                job = self.store.get_job(job_id)

            # assemble render scenes with cumulative timing -------------
            render_scenes, cursor, chapters = [], 0.0, []
            seen_sections = set()
            img_by_idx = {a["index"]: a for a in scene_assets}
            wt_by_idx = {}
            for _rs in (cp.get("stt_verify") or {}).get("scenes", []):
                if _rs.get("word_timings"):
                    wt_by_idx[_rs["index"]] = _rs["word_timings"]
            for sc in cp["storyboard"]:
                dur = float(duration_by_idx.get(sc["index"], prov.estimate_duration_sec(sc["narration"])))
                is_chapter_start = sc.get("section") not in seen_sections
                if is_chapter_start:
                    chapters.append({"title": sc.get("section", "Chapter"), "start_sec": round(cursor, 1)})
                    seen_sections.add(sc.get("section"))
                render_scenes.append({
                    "image": img_by_idx[sc["index"]]["image"],
                    "audio": tts_assets[sc["index"]]["audio"],
                    "duration": dur, "motion": sc.get("motion", "static"),
                    "atmosphere": render_mod.pick_atmosphere(
                        f"{sc.get('section','')} {sc.get('visual_brief','')} {sc.get('narration','')}"),
                    "chapter_start": bool(is_chapter_start),
                    "subtitle": sc["narration"], "start": cursor,
                    "word_timings": wt_by_idx.get(sc["index"]),
                })
                cursor += dur

            # 6 render ---------------------------------------------------
            if "rendered_path" not in cp:
                cp = self._ckpt(job, stage="render")  # label BEFORE the long encode
                job = self.store.get_job(job_id)
                if not shutil.which("ffmpeg"):
                    raise RuntimeError("ffmpeg not found on PATH (brew install ffmpeg). Assets are checkpointed.")
                out = vdir / "final.mp4"
                # caption + music configuration: payload overrides channel brand
                _caps = {**(channel.get("brand_json", {}).get("captions") or {} if isinstance(channel.get("brand_json"), dict) else {}),
                         **(payload.get("captions") or {})}
                _cap_mode = _caps.get("mode") or "burned"
                _render_profile = str(payload.get("render_profile")
                                      or (_brand or {}).get("render_profile") or "cinematic-2k")
                if _render_profile == "cinematic-2k":
                    _caps = {**_caps, "preset": "cinematic-2k"}  # readable pill on bright scenes, always
                elif not _caps.get("preset"):
                    _caps = {**_caps, "preset": "karaoke"}
                _cap_style = {k: v for k, v in _caps.items() if k != "mode"}
                if _caps.get("preset") and "preset" not in _cap_style:
                    _cap_style["preset"] = _caps["preset"]
                _mus = {**(channel.get("brand_json", {}).get("music") or {} if isinstance(channel.get("brand_json"), dict) else {}),
                        **(payload.get("music") or {})}
                _music_arg = True
                _niche_l = (niche + " " + topic).lower()
                if _mus.get("mood"):
                    _mood = _mus["mood"]
                else:
                    _tone_text = " ".join(sc.get("narration", "") + " " + sc.get("section", "")
                                           for sc in cp["script"]["scenes"]).lower()
                    _mood_scores = {
                        "dark": sum(_tone_text.count(w) for w in ("dark", "shadow", "death", "dead", "void", "blood", "scream", "terror", "horror", "silence")),
                        "cinematic": sum(_tone_text.count(w) for w in ("chase", "escape", "battle", "storm", "explosion", "run", "falling")),
                        "inspirational": sum(_tone_text.count(w) for w in ("hope", "dawn", "home", "light", "return", "alive", "morning")),
                        "calm": sum(_tone_text.count(w) for w in ("quiet", "gentle", "slowly", "soft")),
                    }
                    _mood = max(_mood_scores, key=_mood_scores.get) if max(_mood_scores.values()) > 0 else \
                        ("dark" if any(k in _niche_l for k in ("dark", "mystery", "noir", "horror", "sci-fi")) else "calm")
                # Music modes (Settings → Music):
                #  auto (default): rotate the user's imported library per video
                #    (never same track back-to-back, random start offset); if the
                #    library is empty, fall back to an ultra-light generated bed.
                #  import: one specific track.  generated: light bed.  off: none.
                _music_info = {"mode": "auto", "mood": _mood}
                _music_arg = "generated-light"
                _music_offset = 0.0
                _mode = str(_mus.get("mode") or "auto")
                if _mode == "off":
                    _music_arg = False; _music_info = {"mode": "off"}
                elif _mode == "import" and _mus.get("track"):
                    _track = self.data_dir / "music" / Path(str(_mus["track"])).name
                    if _track.exists():
                        _music_arg = _track; _music_info = {"mode": "import", "track": _track.name}
                    else:
                        _music_info = {"mode": "light-generated (import track missing)", "mood": _mood}
                elif _mode == "generated":
                    _music_info = {"mode": "light-generated", "mood": _mood}
                if _mode in ("auto", "import") and _music_arg == "generated-light":
                    try:
                        _lib = sorted(f for f in (self.data_dir / "music").glob("*")
                                      if f.is_file() and f.suffix.lower() in (".mp3", ".wav", ".flac", ".ogg", ".m4a"))
                    except Exception:
                        _lib = []
                    if _lib:
                        _h = prov.stable_seed(video_id)
                        _pick = _lib[_h % len(_lib)]
                        _prev = self.store.feature(f"LAST_MUSIC_TRACK:{job['channel_id']}", "")
                        if len(_lib) > 1 and _pick.name == _prev:
                            _pick = _lib[(_h + 1) % len(_lib)]
                        _music_offset = float((_h // 7) % 180)
                        _music_arg = _pick
                        _music_info = {"mode": "library-rotate", "track": _pick.name, "offset_sec": _music_offset}
                        self.store.set_feature(f"LAST_MUSIC_TRACK:{job['channel_id']}", _pick.name)
                    elif _mode == "auto":
                        _music_info = {"mode": "light-generated (library empty)", "mood": _mood}
                def _on_seg(done_n, total_n):
                    try:
                        _j = self.store.get_job(job_id)
                        if _j:
                            _cp2 = dict(_j.get("checkpoint") or {})
                            _cp2["progress"] = {"render_done": done_n, "render_total": total_n}
                            self.store.update_job(job_id, checkpoint=_cp2)
                    except Exception:
                        pass
                render_mod.render_video(render_scenes, vdir / "render_work", out,
                                        width=target_w, height=target_h, chapters=chapters,
                                        music=_music_arg, seed_text=f"{video_id}|{topic}", mood=_mood,
                                        profile=_render_profile,
                                        music_offset=_music_offset,
                                        light_generated=(_music_arg == "generated-light"),
                                        caption_mode=_cap_mode, caption_style=_cap_style or None,
                                        on_progress=_on_seg)
                cp = self._ckpt(job, stage="render", rendered_path=str(out),
                                duration_sec=round(cursor, 1), chapters=chapters,
                                music_info=_music_info, caption_mode=_cap_mode,
                                encoder=render_mod.detect_encoder(shutil.which("ffmpeg") or "ffmpeg"))
                job = self.store.get_job(job_id)
                self.store.add_asset(video_id, "video", str(out), None,
                                     {"provider": "ffmpeg-compositor-v2", "encoder": cp.get("encoder"),
                                      "resolution": f"{target_w}x{target_h}"})

            chapters = sanitize_chapters(chapters)
            # 7 qc v2 -----------------------------------------------------
            cp = self._ckpt(job, stage="qc")  # label BEFORE the decode/QC pass
            job = self.store.get_job(job_id)
            qc = qc_video(Path(cp["rendered_path"]), expected_scenes=len(render_scenes),
                          scenes=render_scenes,
                          images=[a["image"] for a in scene_assets],
                          tts_used=tts_used, target_width=target_w,
                          target_minutes=target_minutes)
            _fc = cp["script"].get("factcheck") or {}
            _fact_ok = not _fc.get("flags")
            _dur_ok = bool((cp["script"].get("duration_check") or {}).get("ok", True))
            _audio_providers = {str(a.get("provider") or "") for a in tts_assets.values()}
            _mock_present = any("mock" in p.lower() for p in _audio_providers)
            _prev_deg = cp.get("degraded_reasons") or []
            degraded = list(_prev_deg) + [d for d in degraded if d not in _prev_deg]
            _stt_scenes = (cp.get("stt_verify") or {}).get("scenes") or []
            _stt_mode = str((cp.get("stt_verify") or {}).get("mode", ""))
            _stt_ok = True
            if _stt_scenes and _stt_mode.startswith("mlx-whisper"):
                _ovs = sorted(float(x.get("overlap") or 0) for x in _stt_scenes)
                _stt_ok = _ovs[len(_ovs) // 2] >= 0.85
                if not _stt_ok:
                    degraded.append(f"STT verification median overlap {_ovs[len(_ovs)//2]:.2f} < 0.85 (narration may mismatch script)")
            metadata_publish_ready = bool(qc["verdict"] == "pass" and _fact_ok and _dur_ok and not _mock_present and _stt_ok
                                          and not (payload.get("autopilot") and degraded))
            cp = self._ckpt(job, stage="qc", qc=qc, degraded_reasons=degraded)
            job = self.store.get_job(job_id)
            stage_timings["render_qc"] = round(_time.time() - _t_start, 1)

            # 8 thumbnail studio + metadata -------------------------------
            cp = self._ckpt(job, stage="thumbnail")  # label BEFORE thumbnail/metadata work
            job = self.store.get_job(job_id)
            from .research_engine import is_fiction_text as _is_fiction
            _fiction = _is_fiction(f"{niche} {topic}")
            title = clean_display_title(cp["script"].get("title") or cp["script"]["topic"], topic)
            stills = [Path(a["image"]) for a in scene_assets]
            from . import render as _rm
            # YouTube thumbnails: always 1280x720 (<2MB limit) regardless of video res
            thumbs = _rm.make_thumbnail_variants(title, stills, vdir / "thumbnails", 1280, 720) \
                if hasattr(_rm, "make_thumbnail_variants") else []
            # Thumbnail rotation: cycle the primary variant per published video
            # so CTR data can eventually teach which still style wins.
            _pub_count = len([v for v in self.store.list_videos(limit=200) if v.get("published_at")])
            _thumb_variant = (_pub_count % len(thumbs)) if thumbs else 0
            try:
                _prof_tv = _prof_now.get("best_thumbnail_variant") if isinstance(_prof_now, dict) else None
                if _prof_tv is not None and thumbs and int(_prof_tv) < len(thumbs):
                    _thumb_variant = int(_prof_tv)  # CTR-proven winner
                else:
                    for _exp in self.store.list_experiments(job["channel_id"]):
                        _var = str(_exp.get("variant") or "")
                        if _var.startswith("thumbnail_variant:") and not _exp.get("decision"):
                            _n = int(_var.split(":", 1)[1])
                            if thumbs and _n < len(thumbs):
                                _thumb_variant = _n
                            break
            except Exception:
                pass
            thumb = thumbs[_thumb_variant] if thumbs else render_mod.make_thumbnail(title, vdir / "thumbnail.png", 1280, 720)
            final_thumb = vdir / "thumbnail.png"
            if thumbs:
                import shutil as _sh2
                _sh2.copyfile(thumbs[_thumb_variant], final_thumb)
                thumb = final_thumb
            for th in thumbs:
                self.store.add_asset(video_id, "thumbnail", str(th), None, {"provider": "thumbnail-studio"})
            _genre_short = ("dark sci-fi" if "sci-fi" in niche.lower() or "science fiction" in niche.lower()
                            else "mystery" if "mystery" in niche.lower() else "original")
            _cand = ([title, f"{title} — Full {_genre_short} Story", f"{title} | {_genre_short.capitalize()}"]
                     if _fiction else
                     [title, f"{title}: What Most People Get Wrong",
                      f"Understanding {title} — The Core Pattern",
                      f"{title}, Explained Properly"])
            _cand = list(dict.fromkeys(c for c in _cand if c))
            _prof_now = {}
            try:
                import json as _js2
                _prof_now = _js2.loads(self.store.feature(f"CHANNEL_PROFILE:{job['channel_id']}", "") or "{}")
            except Exception:
                _prof_now = {}
            _patterns_now = None
            try:
                _payload_rc = payload.get("research_context") or {}
                if isinstance(_payload_rc, dict):
                    _patterns_now = (_payload_rc.get("evidence") or {}).get("title_patterns")
            except Exception:
                _patterns_now = None
            _cand.sort(key=lambda c: score_title_candidate(c, _prof_now, _patterns_now), reverse=True)
            metadata = {
                "title_options": _cand,
                "description": build_description(
                    display_title=title, niche=niche, chapters=chapters,
                    first_narration=(cp["script"]["scenes"][0].get("narration", "") if cp["script"].get("scenes") else ""),
                    fiction=_fiction),
                "tags": build_tags(title, topic, niche),
                "chapters": chapters,
                "idea": cp.get("idea"), "qc": qc,
                "factcheck": cp["script"].get("factcheck"),
                "stt_verify": cp.get("stt_verify"),
                "providers": {"image": getattr(img_provider, "id", "?"), "tts": tts_used,
                              "llm": cp["script"].get("provider", "?"), "render": f"ffmpeg-v2-{_render_profile}",
                              "encoder": cp.get("encoder"), "music": cp.get("music_info"),
                              "captions": cp.get("caption_mode")},
                "duration_check": cp["script"].get("duration_check"),
                "stage_durations": cp.get("stage_durations"),
                "resolution": f"{target_w}x{target_h}",
                "stage_timings_sec": stage_timings,
                "publish_ready": metadata_publish_ready,
                "degraded_reasons": degraded,
                "thumbnails": [str(t) for t in thumbs],
                "thumbnail_variant": _thumb_variant,
                "note": "publish_ready requires QC v2 pass + no unresolved fact flags + real narration.",
            }
            self.store.update_video(
                video_id,
                status="rendered_qc_pass" if metadata_publish_ready else "rendered_blocked",
                title=metadata["title_options"][0], duration_sec=cp.get("duration_sec"),
                path=cp["rendered_path"], thumbnail_path=str(thumb),
                quality_score=qc["score"], metadata=metadata)
            self.store.update_job(job_id, state="done", checkpoint={**cp, "stage": "done"})
            # Auto-publish operator (toggle-gated inside publish_video):
            # AUTO_UPLOAD off -> skipped record; QC fail -> blocked; no YouTube
            # connection -> simulator receipt + local export remains the product.
            publish_out = None
            try:
                from .publishing import publish_video as _pub
                _v = self.store.get_video(video_id)
                if _v:
                    publish_out = _pub(self.store, _v)
            except Exception as e:
                publish_out = {"status": "publish_error", "error": str(e)}
            # activity + notification (owner trust layer)
            try:
                from .notify import notify as _notify
                self.store.log_event("production_done", f"Video rendered: {topic}",
                                     actor="autopilot" if payload.get("autopilot") else "manual",
                                     channel_id=job["channel_id"], video_id=video_id, job_id=job_id,
                                     detail={"publish": publish_out, "qc": qc["verdict"], "degraded_reasons": degraded})
                if publish_out and publish_out.get("status") in ("uploaded", "simulated"):
                    _notify("YoVideo Maker", f"Video ready: {topic}")
                elif not metadata_publish_ready:
                    _notify("YoVideo Maker — blocked", f"Video needs attention: {topic}")
            except Exception:
                logger.exception("completion event/notify failed (video itself is saved)")
            try:
                prov.free_heavy_models()
            except Exception:
                pass
            return {"status": "done", "video_id": video_id, "path": cp["rendered_path"],
                    "degraded_reasons": degraded,
                    "qc": qc, "idea": cp.get("idea"), "metadata": metadata, "publish": publish_out}

        except InterruptedError:
            try:
                prov.free_heavy_models()
            except Exception:
                pass
            self.store.update_job(job_id, state="cancelled", error="cancelled by user")
            self.store.log_event("production_cancelled", f"Production cancelled: {topic}",
                                 channel_id=job["channel_id"], video_id=video_id, job_id=job_id)
            raise
        except Exception as e:  # checkpoint preserved; job resumable
            try:
                prov.free_heavy_models()
            except Exception:
                pass
            self.store.update_job(job_id, state="failed", error=str(e))
            self.store.update_video(video_id, status="failed", metadata={"error": str(e)})
            try:
                from .notify import notify as _notify2
                self.store.log_event("production_failed", f"Production failed: {topic} — {e}",
                                     channel_id=job["channel_id"], video_id=video_id, job_id=job_id,
                                     detail={"error": str(e)[:300]})
                _notify2("YoVideo Maker — failed", f"{topic}: {str(e)[:80]}")
            except Exception:
                logger.exception("failure event/notify failed")
            raise
