"""Production orchestrator: research → script → storyboard → images → TTS →
subtitles → render → QC → thumbnail/metadata. Durable: every stage writes a
checkpoint into the job row, so a crash/sleep resumes instead of restarting.
Deterministic workflow conducting provider tools — never a free-running agent.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from . import providers as prov
from .research import score_idea
from . import render as render_mod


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
             "-vf", "blackdetect=d=0.5:pix_th=0.10", "-af",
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
        checks.append({"name": "duration_vs_target", "pass": exp * 0.6 <= dur <= exp * 1.5,
                       "detail": f"actual {round(dur)}s vs target ~{round(exp)}s"})
    checks.append({"name": "resolution_ok", "pass": (info.get("width") or 0) >= int(target_width * 0.9),
                   "detail": f"{info.get('width')}x{info.get('height')} (target {target_width}w)"})
    checks.append({"name": "scenes_present", "pass": expected_scenes > 0, "detail": f"{expected_scenes} scenes"})
    # not mostly black
    black = stats.get("black_total_sec")
    checks.append({"name": "not_mostly_black",
                   "pass": (black is None and dur == 0) or (black is not None and dur > 0 and black / dur < 0.3),
                   "detail": f"black {black}s / {round(dur,1)}s"})
    # not silent (digital silence / mock-silent)
    mv = stats.get("max_volume_db")
    silent = mv in ("-inf", None) and stats.get("decode_ok")
    checks.append({"name": "audio_not_silent", "pass": not silent and mv != "-inf",
                   "detail": f"max_volume {mv} dB"})
    # loudness near -14 LUFS (lenient window; loudnorm usually lands ±1)
    li = stats.get("loudness_i")
    checks.append({"name": "loudness_ok", "pass": li is None or (-17 <= li <= -11),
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
        checks.append({"name": "images_not_duplicated", "pass": dupes <= max(1, len(hashes) // 5),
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
            variant = "wide establishing view" if bi == 0 else ("closer detail view" if bi == 1 else "alternate angle, dramatic framing")
            out.append({**sc, "narration": chunk,
                        "image_prompt": f"{sc.get('visual_brief') or sc.get('image_prompt') or ''}, {variant}",
                        "transition": "panel_cut", "beat": bi})
    for i, sc in enumerate(out):
        sc["index"] = i
    return out


# ------------------------------------------------------------- pipeline ---
STAGES = ["research", "script", "factcheck", "storyboard", "images", "tts", "stt_verify", "render", "qc", "thumbnail"]


class ProductionPipeline:
    def __init__(self, store, data_dir: Path):
        self.store = store
        self.data_dir = Path(data_dir)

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
        import time as _time
        _t_start = _time.time()
        stage_timings: dict[str, float] = {}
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
        _res = str(payload.get("resolution") or (_brand or {}).get("output_resolution") or "1280x720")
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
            # 1 research / idea gate ------------------------------------
            if "idea" not in cp:
                cp = self._ckpt(job, stage="research")  # label BEFORE scoring work
                job = self.store.get_job(job_id)
                idea = score_idea(topic, niche, target_minutes)
                cp = self._ckpt(job, idea=idea)
                job = self.store.get_job(job_id)
                _deep = payload.get("deep_score")
                if idea["score"] < 55 and not (_deep and _deep >= 55) and not payload.get("force"):
                    self.store.update_job(job_id, state="paused",
                                          error=f"Weak idea (score {idea['score']}). "
                                                "Resubmit with force=true or a sharper angle.")
                    self.store.update_video(video_id, status="paused_weak_idea", metadata={"idea": idea})
                    return {"status": "paused_weak_idea", "video_id": video_id, "idea": idea}
                # niche lock (enforced in code, not just UI text): a locked channel
                # rejects off-niche topics regardless of phrasing tricks.
                _locked = bool(channel.get("locked"))
                _relevance = (idea.get("breakdown") or {}).get("channel_relevance", 0)
                if _locked and _relevance < 18 and not payload.get("force"):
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
                    if _ev.get("own_history_note"):
                        _ctx_parts.append(f"Channel history: {_ev['own_history_note']}.")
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
                    # Quota/auth death on the cloud brain: PAUSE (don't silently
                    # degrade to template junk) unless the user forced it.
                    _is_or = type(llm).__name__ == "OpenRouterProvider"
                    _msg = str(e).lower()
                    if _is_or and not payload.get("force") and any(k in _msg for k in ("429", "quota", "rate", "unauthorized", "401", "403", "no provably-free", "key not set")):
                        self.store.update_job(job_id, state="paused",
                                              error=f"Cloud brain unavailable ({e}). Reconnect OpenRouter or set BRAIN_BOOST=local.")
                        self.store.update_video(video_id, status="paused_quota", metadata={"error": str(e)})
                        return {"status": "paused_quota", "video_id": video_id}
                    script = prov.TemplateLLM().write_script(topic, niche, target_minutes)
                    script["provider_note"] = f"{type(llm).__name__} failed ({e}); template fallback used"
                # duration gate: word count must roughly match the requested length
                def _words(s):
                    return sum(len(sc.get("narration", "").split()) for sc in s.get("scenes", []))
                _expected = max(30, int(150 * target_minutes))
                _w = _words(script)
                _ratio = round(_w / _expected, 2) if _expected else 0
                if (_ratio < 0.6 or _ratio > 1.5) and not isinstance(llm, prov.TemplateLLM):
                    try:
                        _fix = _write(topic, niche, target_minutes * (1.0 / max(_ratio, 0.1)) if _ratio > 0 else target_minutes)
                        if abs(_words(_fix) / _expected - 1) < abs(_ratio - 1):
                            script = _fix
                            _w = _words(script); _ratio = round(_w / _expected, 2)
                    except Exception:
                        pass
                script["duration_check"] = {"words": _w, "expected_words": _expected,
                                            "ratio": _ratio, "ok": 0.6 <= _ratio <= 1.5}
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
            enhanced = cp.get("enhanced_prompts")
            if enhanced is None:
                cp = self._ckpt(job, stage="images")  # label BEFORE prompt-enhancement LLM call
                job = self.store.get_job(job_id)
                try:
                    _llm = prov.get_llm_provider(strict_free=self.store.strict_free_mode, store=self.store)
                    _briefs = [sc["image_prompt"] for sc in cp["storyboard"]]
                    _enh = prov.enhance_image_prompts(_briefs, _style_bible, _llm,
                                                     context=f"Video topic: {topic}. Channel niche: {niche}.")
                    enhanced = {str(k): v for k, v in _enh.items()}
                except Exception:
                    enhanced = {}
                cp = self._ckpt(job, stage="images", enhanced_prompts=enhanced)
                job = self.store.get_job(job_id)
            # generation ladder: generate below target, upscale to target
            if target_h <= 720:
                gen_w, gen_h = 1024, 576
            elif target_h <= 1080:
                gen_w, gen_h = 1024, 576
            elif target_h <= 1440:
                gen_w, gen_h = 1280, 720
            else:
                gen_w, gen_h = 1280, 720
            upscaler = prov.get_upscaler()
            for sc in cp["storyboard"]:
                if sc["index"] in done_idx:
                    continue
                raw_path = vdir / f"scene_{sc['index']:04d}_raw.png"
                img_path = vdir / f"scene_{sc['index']:04d}.png"
                prov_used = getattr(img_provider, "id", "procedural-pillow")
                prompt = enhanced.get(str(sc["index"])) or sc["image_prompt"]
                gen_info = {"gen": f"{gen_w}x{gen_h}", "target": f"{target_w}x{target_h}",
                            "seed": prov.stable_seed(prompt)}
                try:
                    try:
                        img_provider.generate(prompt, raw_path, width=gen_w, height=gen_h, seed=prov.stable_seed(prompt))
                    except TypeError:
                        img_provider.generate(prompt, raw_path, width=gen_w, height=gen_h)
                except Exception:
                    # guaranteed fallback: never fail a whole video on one provider
                    prov.ProceduralImageProvider().generate(sc["image_prompt"], raw_path)
                    prov_used = "procedural-pillow (fallback)"
                # upscale small-gen to target (always available Lanczos fallback)
                try:
                    if prov_used.startswith("procedural"):
                        prov.ProceduralImageProvider().generate(prompt, img_path, width=target_w, height=target_h)
                    else:
                        upscaler.upscale(raw_path, target_w, target_h, img_path)
                        gen_info["upscaler"] = getattr(upscaler, "id", "?")
                except Exception:
                    img_path = raw_path
                self.store.add_asset(video_id, "image", str(img_path), sc["index"],
                                     {"provider": prov_used, "prompt": prompt, **gen_info})
                scene_assets.append({"index": sc["index"], "image": str(img_path), "provider": prov_used})
                cp = self._ckpt(job, stage="images", scene_assets=scene_assets,
                                progress={"images_done": len(scene_assets), "images_total": len(cp["storyboard"])})
                job = self.store.get_job(job_id)
            stage_timings["images"] = round(_time.time() - _t_start, 1)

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
                except Exception:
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

            # 5b STT verification: transcribe real narration, compare to script
            if "stt_verify" not in cp:
                cp = self._ckpt(job, stage="stt_verify")  # label BEFORE the Whisper pass
                job = self.store.get_job(job_id)
                import os as _os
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
                _cap_style = {k: v for k, v in _caps.items() if k != "mode"}
                if _caps.get("preset") and "preset" not in _cap_style:
                    _cap_style["preset"] = _caps["preset"]
                _mus = {**(channel.get("brand_json", {}).get("music") or {} if isinstance(channel.get("brand_json"), dict) else {}),
                        **(payload.get("music") or {})}
                _music_arg = True
                _niche_l = (niche + " " + topic).lower()
                _mood = _mus.get("mood") or ("dark" if any(k in _niche_l for k in ("dark", "mystery", "noir", "horror", "sci-fi")) else "calm")
                _music_info = {"mode": "generated", "mood": _mood}
                if _mus.get("mode") == "off":
                    _music_arg = False; _music_info = {"mode": "off"}
                elif _mus.get("mode") == "import" and _mus.get("track"):
                    _track = self.data_dir / "music" / Path(str(_mus["track"])).name
                    if _track.exists():
                        _music_arg = _track; _music_info = {"mode": "import", "track": _track.name}
                    else:
                        _music_info = {"mode": "generated-fallback (import track missing)", "mood": _mood}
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
                                        music=_music_arg, seed_text=topic, mood=_mood,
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
            metadata_publish_ready = bool(qc["verdict"] == "pass" and _fact_ok and _dur_ok and not _mock_present)
            cp = self._ckpt(job, stage="qc", qc=qc)
            job = self.store.get_job(job_id)
            stage_timings["render_qc"] = round(_time.time() - _t_start, 1)

            # 8 thumbnail studio + metadata -------------------------------
            cp = self._ckpt(job, stage="thumbnail")  # label BEFORE thumbnail/metadata work
            job = self.store.get_job(job_id)
            title = cp["script"]["topic"]
            stills = [Path(a["image"]) for a in scene_assets]
            from . import render as _rm
            thumbs = _rm.make_thumbnail_variants(title, stills, vdir / "thumbnails", target_w, target_h) \
                if hasattr(_rm, "make_thumbnail_variants") else []
            thumb = thumbs[0] if thumbs else render_mod.make_thumbnail(title, vdir / "thumbnail.png", target_w, target_h)
            final_thumb = vdir / "thumbnail.png"
            if thumbs:
                import shutil as _sh2
                _sh2.copyfile(thumbs[0], final_thumb)
                thumb = final_thumb
            for th in thumbs:
                self.store.add_asset(video_id, "thumbnail", str(th), None, {"provider": "thumbnail-studio"})
            metadata = {
                "title_options": [f"{title}: What Most People Get Wrong",
                                  f"Understanding {title} — The Core Pattern",
                                  f"{title}, Explained Properly"],
                "description": (f"{title} — a clear, structured breakdown.\n\n"
                                + "\n".join(f"{c['start_sec']:.0f}s {c['title']}" for c in chapters)
                                + f"\n\nProduced locally by YoVideo Maker "
                                  f"(images: {getattr(img_provider,'id','procedural')}, "
                                  f"voice: {tts_used}). Verify facts via the chapter sources before publishing."),
                "tags": [w for w in topic.lower().replace("?", "").split() if len(w) > 3][:8],
                "chapters": chapters,
                "idea": cp.get("idea"), "qc": qc,
                "factcheck": cp["script"].get("factcheck"),
                "stt_verify": cp.get("stt_verify"),
                "providers": {"image": getattr(img_provider, "id", "?"), "tts": tts_used,
                              "llm": cp["script"].get("provider", "?"), "render": "ffmpeg-v2",
                              "encoder": cp.get("encoder"), "music": cp.get("music_info"),
                              "captions": cp.get("caption_mode")},
                "duration_check": cp["script"].get("duration_check"),
                "stage_durations": cp.get("stage_durations"),
                "resolution": f"{target_w}x{target_h}",
                "stage_timings_sec": stage_timings,
                "publish_ready": metadata_publish_ready,
                "thumbnails": [str(t) for t in thumbs],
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
                                     detail={"publish": publish_out, "qc": qc["verdict"]})
                if publish_out and publish_out.get("status") in ("uploaded", "simulated"):
                    _notify("YoVideo Maker", f"Video ready: {topic}")
                elif not metadata_publish_ready:
                    _notify("YoVideo Maker — blocked", f"Video needs attention: {topic}")
            except Exception:
                pass
            return {"status": "done", "video_id": video_id, "path": cp["rendered_path"],
                    "qc": qc, "idea": cp.get("idea"), "metadata": metadata, "publish": publish_out}

        except InterruptedError:
            self.store.update_job(job_id, state="cancelled", error="cancelled by user")
            self.store.log_event("production_cancelled", f"Production cancelled: {topic}",
                                 channel_id=job["channel_id"], video_id=video_id, job_id=job_id)
            raise
        except Exception as e:  # checkpoint preserved; job resumable
            self.store.update_job(job_id, state="failed", error=str(e))
            self.store.update_video(video_id, status="failed", metadata={"error": str(e)})
            try:
                from .notify import notify as _notify2
                self.store.log_event("production_failed", f"Production failed: {topic} — {e}",
                                     channel_id=job["channel_id"], video_id=video_id, job_id=job_id,
                                     detail={"error": str(e)[:300]})
                _notify2("YoVideo Maker — failed", f"{topic}: {str(e)[:80]}")
            except Exception:
                pass
            raise
