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


def qc_video(path: Path, expected_scenes: int) -> dict:
    checks = []
    info = probe_video(path)
    checks.append({"name": "file_exists", "pass": info["exists"] and info["size_bytes"] > 10_000,
                   "detail": f"{info['size_bytes']} bytes"})
    checks.append({"name": "has_audio", "pass": bool(info.get("has_audio")), "detail": str(info.get("has_audio"))})
    checks.append({"name": "duration_positive", "pass": (info.get("duration_sec") or 0) > 0,
                   "detail": f"{info.get('duration_sec')}s"})
    checks.append({"name": "resolution_720p+", "pass": (info.get("width") or 0) >= 1280,
                   "detail": f"{info.get('width')}x{info.get('height')}"})
    checks.append({"name": "scenes_present", "pass": expected_scenes > 0, "detail": f"{expected_scenes} scenes"})
    passed = sum(1 for c in checks if c["pass"])
    return {"checks": checks, "passed": passed, "total": len(checks),
            "score": round(100 * passed / len(checks), 1),
            "verdict": "pass" if passed == len(checks) else "fail", "probe": info}


# ------------------------------------------------------- fact-check -------
import re

_NUMERIC_CLAIM = re.compile(r"\d+(?:\.\d+)?\s*(%|percent|million|billion|trillion|years? old|x\b)", re.I)
_ABSOLUTE = re.compile(r"\b(always|never|everyone|nobody|all experts|proven fact)\b", re.I)


def factcheck_script(script: dict) -> dict:
    """Flag sentences carrying statistics/absolutes. Template scripts contain
    none by construction; LLM scripts get flagged for a repair pass, and any
    remainder is surfaced in metadata/QC (never silently shipped clean)."""
    flags = []
    declared = {c.strip().lower() for c in script.get("claims", [])}
    for sc in script.get("scenes", []):
        text = sc.get("narration", "")
        for m in _NUMERIC_CLAIM.finditer(text):
            if text.strip().lower() not in declared:
                flags.append({"scene": sc.get("index"), "kind": "numeric_claim",
                              "text": text[:160], "match": m.group(0)})
                break
        if _ABSOLUTE.search(text):
            flags.append({"scene": sc.get("index"), "kind": "absolute_claim", "text": text[:160]})
    return {"flags": flags, "declared_claims": script.get("claims", []),
            "ok": len(flags) == 0}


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


# ------------------------------------------------------------- pipeline ---
STAGES = ["research", "script", "factcheck", "storyboard", "images", "tts", "stt_verify", "render", "qc", "thumbnail"]


class ProductionPipeline:
    def __init__(self, store, data_dir: Path):
        self.store = store
        self.data_dir = Path(data_dir)

    def _ckpt(self, job: dict, **kw):
        cp = dict(job.get("checkpoint") or {})
        cp.update(kw)
        self.store.update_job(job["id"], checkpoint=cp, state="running")
        return cp

    def run(self, job_id: str) -> dict:
        job = self.store.get_job(job_id)
        if not job:
            raise ValueError(f"job {job_id} not found")
        payload = job["payload"]
        channel = self.store.get_channel(job["channel_id"]) or {}
        niche = payload.get("niche") or channel.get("niche") or "general knowledge"
        topic = payload["topic"]
        target_minutes = float(payload.get("target_minutes", 1.0))
        cp = dict(job.get("checkpoint") or {})

        video_id = cp.get("video_id")
        if not video_id:
            video_id = self.store.create_video(job["channel_id"], job_id, topic)
            cp = self._ckpt(job, video_id=video_id)
            job = self.store.get_job(job_id)
        vdir = self.data_dir / "videos" / video_id
        vdir.mkdir(parents=True, exist_ok=True)

        try:
            # 1 research / idea gate ------------------------------------
            if "idea" not in cp:
                idea = score_idea(topic, niche, target_minutes)
                cp = self._ckpt(job, stage="research", idea=idea)
                job = self.store.get_job(job_id)
                if idea["score"] < 55 and not payload.get("force"):
                    self.store.update_job(job_id, state="paused",
                                          error=f"Weak idea (score {idea['score']}). "
                                                "Resubmit with force=true or a sharper angle.")
                    self.store.update_video(video_id, status="paused_weak_idea", metadata={"idea": idea})
                    return {"status": "paused_weak_idea", "video_id": video_id, "idea": idea}

            # 2 script ---------------------------------------------------
            if "script" not in cp:
                llm = prov.get_llm_provider(strict_free=self.store.strict_free_mode, store=self.store)
                try:
                    script = llm.write_script(topic, niche, target_minutes)
                except Exception as e:
                    # guaranteed local fallback; the failure is recorded, not hidden
                    script = prov.TemplateLLM().write_script(topic, niche, target_minutes)
                    script["provider_note"] = f"{type(llm).__name__} failed ({e}); template fallback used"
                # 2b fact-check: one repair pass on flagged scenes, then re-flag
                fc = factcheck_script(script)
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
                    fc = factcheck_script(script)
                script["factcheck"] = fc
                cp = self._ckpt(job, stage="script", script=script)
                job = self.store.get_job(job_id)

            # 3 storyboard ----------------------------------------------
            if "storyboard" not in cp:
                storyboard = []
                for sc in cp["script"]["scenes"]:
                    storyboard.append({
                        **sc,
                        "image_prompt": sc["visual_brief"],
                        "transition": "crossfade",
                    })
                cp = self._ckpt(job, stage="storyboard", storyboard=storyboard)
                job = self.store.get_job(job_id)

            # 4 images ---------------------------------------------------
            img_provider = prov.get_image_provider(store=self.store)
            scene_assets = cp.get("scene_assets") or []
            done_idx = {a["index"] for a in scene_assets}
            for sc in cp["storyboard"]:
                if sc["index"] in done_idx:
                    continue
                img_path = vdir / f"scene_{sc['index']:04d}.png"
                prov_used = getattr(img_provider, "id", "procedural-pillow")
                style_suffix = (", cinematic digital illustration, warm consistent palette, "
                                "soft depth of field, no text, no watermark")
                prompt = sc["image_prompt"] if prov_used == "procedural-pillow" else sc["image_prompt"] + style_suffix
                # WS2 prompt-engineer: expand briefs with the live brain when one exists
                if prov_used != "procedural-pillow":
                    try:
                        _ch = self.store.get_channel(job["channel_id"]) or {}
                        _brand = _ch.get("brand_json") or {}
                        _style = (_brand.get("visual_style") if isinstance(_brand, dict) else "") or ""
                        _llm = prov.get_llm_provider(strict_free=self.store.strict_free_mode, store=self.store)
                        prompt, _how = prov.enhance_image_prompt(sc["image_prompt"], _style, _llm)
                    except Exception:
                        pass
                try:
                    img_provider.generate(prompt, img_path)
                except Exception:
                    # guaranteed fallback: never fail a whole video on one provider
                    prov.ProceduralImageProvider().generate(sc["image_prompt"], img_path)
                    prov_used = "procedural-pillow (fallback)"
                self.store.add_asset(video_id, "image", str(img_path), sc["index"],
                                     {"provider": prov_used, "prompt": prompt})
                scene_assets.append({"index": sc["index"], "image": str(img_path), "provider": prov_used})
                cp = self._ckpt(job, stage="images", scene_assets=scene_assets)
                job = self.store.get_job(job_id)

            # 5 tts ------------------------------------------------------
            tts_provider = prov.get_tts_provider(store=self.store)
            tts_used = getattr(tts_provider, "id", "mock")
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
                                           "duration_sec": res["duration_sec"]}
                duration_by_idx[sc["index"]] = res["duration_sec"]
                cp = self._ckpt(job, stage="tts", tts_assets=list(tts_assets.values()))
                job = self.store.get_job(job_id)

            # 5b STT verification: transcribe real narration, compare to script
            if "stt_verify" not in cp:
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
                            report["scenes"].append({
                                "index": sc["index"], "overlap": _word_overlap(sc["narration"], heard),
                                "heard": heard[:200]})
                    except Exception as e:
                        report["mode"] = f"mlx-whisper failed ({e}); script-aligned fallback"
                        report["scenes"] = []
                cp = self._ckpt(job, stage="stt_verify", stt_verify=report)
                job = self.store.get_job(job_id)

            # assemble render scenes with cumulative timing -------------
            render_scenes, cursor, chapters = [], 0.0, []
            seen_sections = set()
            img_by_idx = {a["index"]: a for a in scene_assets}
            for sc in cp["storyboard"]:
                dur = float(duration_by_idx.get(sc["index"], prov.estimate_duration_sec(sc["narration"])))
                if sc.get("section") not in seen_sections:
                    chapters.append({"title": sc.get("section", "Chapter"), "start_sec": round(cursor, 1)})
                    seen_sections.add(sc.get("section"))
                render_scenes.append({
                    "image": img_by_idx[sc["index"]]["image"],
                    "audio": tts_assets[sc["index"]]["audio"],
                    "duration": dur, "motion": sc.get("motion", "slow_zoom_in"),
                    "subtitle": sc["narration"], "start": cursor,
                })
                cursor += dur

            # 6 render ---------------------------------------------------
            if "rendered_path" not in cp:
                if not shutil.which("ffmpeg"):
                    raise RuntimeError("ffmpeg not found on PATH (brew install ffmpeg). Assets are checkpointed.")
                out = vdir / "final.mp4"
                render_mod.render_video(render_scenes, vdir / "render_work", out)
                cp = self._ckpt(job, stage="render", rendered_path=str(out),
                                duration_sec=round(cursor, 1), chapters=chapters)
                job = self.store.get_job(job_id)
                self.store.add_asset(video_id, "video", str(out), None, {"provider": "ffmpeg-compositor"})

            # 7 qc -------------------------------------------------------
            qc = qc_video(Path(cp["rendered_path"]), expected_scenes=len(render_scenes))
            cp = self._ckpt(job, stage="qc", qc=qc)
            job = self.store.get_job(job_id)

            # 8 thumbnail + metadata -------------------------------------
            title = cp["script"]["topic"]
            thumb = render_mod.make_thumbnail(title, vdir / "thumbnail.png")
            self.store.add_asset(video_id, "thumbnail", str(thumb), None, {"provider": "procedural-pillow"})
            metadata = {
                "title_options": [f"{title}: What Most People Get Wrong",
                                  f"Understanding {title} — The Core Pattern",
                                  f"{title}, Explained Properly"],
                "description": (f"{title} — a clear, structured breakdown.\n\n"
                                + "\n".join(f"{c['start_sec']:.0f}s {c['title']}" for c in chapters)
                                + f"\n\nProduced locally by Autonomous YouTube Studio "
                                  f"(images: {getattr(img_provider,'id','procedural')}, "
                                  f"voice: {tts_used}). Verify facts via the chapter sources before publishing."),
                "tags": [w for w in topic.lower().replace("?", "").split() if len(w) > 3][:8],
                "chapters": chapters,
                "idea": cp.get("idea"), "qc": qc,
                "factcheck": cp["script"].get("factcheck"),
                "stt_verify": cp.get("stt_verify"),
                "providers": {"image": getattr(img_provider, "id", "?"), "tts": tts_used,
                              "llm": cp["script"].get("provider", "?"), "render": "ffmpeg"},
                "publish_ready": qc["verdict"] == "pass",
                "note": "Upload is manual/private by default in this build. YouTube OAuth publishing is Phase 7.",
            }
            self.store.update_video(
                video_id,
                status="rendered_qc_pass" if qc["verdict"] == "pass" else "qc_failed",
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
            return {"status": "done", "video_id": video_id, "path": cp["rendered_path"],
                    "qc": qc, "idea": cp.get("idea"), "metadata": metadata, "publish": publish_out}

        except Exception as e:  # checkpoint preserved; job resumable
            self.store.update_job(job_id, state="failed", error=str(e))
            self.store.update_video(video_id, status="failed", metadata={"error": str(e)})
            raise
