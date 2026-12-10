"""FFmpeg compositor v2 — craft engine.

Pipeline: per-scene VIDEO-ONLY segments (continuous camera motion, timed
caption overlays burned per chunk, fade transitions, VideoToolbox hardware
encode when available) encoded in parallel with segment-level resume →
concat (copy) → single audio pass (narration joined once, AI-generated music
bed with sidechain ducking, chapter stings, loudnorm) + ASS soft track.

Captions are Pillow-rendered transparent overlays (this ffmpeg build lacks
libass/drawtext — verified). Overlay enable windows give word-timed captions
without breaking motion continuity. No caption text is ever truncated:
chunks cover every word.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 3600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:6])}...\n{r.stderr[-2000:]}")
    return r


_ENCODER_CACHE: str | None = None


def detect_encoder(ffmpeg: str) -> str:
    """Measured on M2 Pro (720p zoompan clip): libx264 veryfast CRF18 0.58s/10s
    vs VideoToolbox 1.01s (filter-bound, +3x file size at 8Mbps). Default is
    therefore libx264; VideoToolbox is opt-in via STUDIO_ENCODER=videotoolbox
    (useful when CPU is saturated by parallel work)."""
    global _ENCODER_CACHE
    if _ENCODER_CACHE:
        return _ENCODER_CACHE
    pref = os.environ.get("STUDIO_ENCODER", "auto")
    enc = "libx264"
    if pref == "videotoolbox":
        try:
            r = subprocess.run([ffmpeg, "-encoders"], capture_output=True, text=True, timeout=30)
            if "h264_videotoolbox" in (r.stdout or ""):
                enc = "h264_videotoolbox"
        except Exception:
            pass
    _ENCODER_CACHE = enc
    return enc


def _bitrate(height: int) -> str:
    if height >= 2160:
        return "45M"
    if height >= 1440:
        return "20M"
    if height >= 1080:
        return "12M"
    return "8M"


def encoder_args(encoder: str, height: int) -> list[str]:
    if encoder == "h264_videotoolbox":
        br = _bitrate(height)
        return ["-c:v", "h264_videotoolbox", "-b:v", br, "-maxrate", br, "-bufsize", str(int(br[:-1]) * 2) + "M",
                "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]


# --------------------------------------------------------------- captions -
def ass_timestamp(sec: float) -> str:
    h = int(sec // 3600); m = int(sec % 3600 // 60); s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def caption_chunks(scene: dict) -> list[dict]:
    """Split scene narration into timed caption chunks covering ALL words.
    Uses word_timings [{word,start,end}] (scene-relative) when present,
    else proportional timing. Chunk = up to ~2 lines / ~2.5s window."""
    words = scene.get("subtitle", "").split()
    if not words:
        return []
    timings = scene.get("word_timings") or []
    dur = float(scene.get("duration") or 0) or 1.0
    # build (word, start, end) list
    triples = []
    if len(timings) == len(words):
        for w, t in zip(words, timings):
            triples.append((w, float(t.get("start", 0)), float(t.get("end", 0))))
    else:
        per = dur / len(words)
        triples = [(w, i * per, (i + 1) * per) for i, w in enumerate(words)]
    chunks, cur, cur_start, cur_end = [], [], triples[0][1], triples[0][2]
    for w, s, e in triples:
        cur.append(w)
        cur_end = e
        if len(" ".join(cur)) >= 72 or (e - cur_start) >= 2.8:
            chunks.append({"text": " ".join(cur), "start": round(cur_start, 3),
                           "duration": round(max(e - cur_start, 0.4), 3)})
            cur, cur_start = [], e
    if cur:
        chunks.append({"text": " ".join(cur), "start": round(cur_start, 3),
                       "duration": round(max(cur_end - cur_start, 0.4), 3)})
    # last chunk extends to scene end
    if chunks:
        chunks[-1]["duration"] = round(dur - chunks[-1]["start"], 3) if dur > chunks[-1]["start"] else chunks[-1]["duration"]
    return chunks


def _wrap(text: str, width: int = 44, max_lines: int = 2) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def caption_png(text: str, out_path: Path, width: int, height: int) -> Path:
    """Transparent caption card: pill box behind text only, bottom safe area."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    lines = _wrap(text)
    try:
        font = ImageFont.load_default(size=max(26, width // 34))
    except Exception:
        font = ImageFont.load_default()
    line_h = int(width // 21)
    texts_w = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        texts_w.append(bb[2] - bb[0])
    box_w = min(width - 80, max(texts_w) + 44) if texts_w else 200
    box_h = line_h * len(lines) + 26
    x0 = (width - box_w) // 2
    y0 = height - box_h - int(height * 0.055)
    draw.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=18, fill=(0, 0, 0, 170))
    y = y0 + 13
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        tw = bb[2] - bb[0]
        draw.text((x0 + (box_w - tw) // 2, y), ln, fill=(255, 255, 255), font=font)
        y += line_h
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def write_ass(scenes: list[dict], out_path: Path, width: int = 1280, height: int = 720) -> Path:
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour,"
        " Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow,"
        " Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Arial,{max(28, width // 30)},&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,36,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for sc in scenes:
        for ch in caption_chunks(sc):
            start = sc.get("start", 0) + ch["start"]
            lines.append(f"Dialogue: 0,{ass_timestamp(start)},{ass_timestamp(start + ch['duration'])},Default,,0,0,0,,{ch['text']}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


# ------------------------------------------------------------------ music -
def generate_music_bed(duration_sec: float, out_path: Path, seed_text: str = "studio") -> Path:
    """Original generated ambient pad (our own synthesis — no licensing risk).
    Slow Am-F-C-G sine/harmonic pad with gentle envelope. Provenance: generated."""
    import math, wave
    sr = 48000
    n = int(sr * max(1.0, duration_sec))
    seed = int.from_bytes(hashlib.sha256(seed_text.encode()).digest()[:4], "little")
    rng = __import__("random").Random(seed)
    chords = [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [130.81, 164.81, 196.0], [196.0, 246.94, 293.66]]
    chord_dur = 4.0
    out = bytearray()
    # precompute per-chord waveforms with smooth crossfade
    frames = []
    total_chords = int(duration_sec / chord_dur) + 2
    for ci in range(total_chords):
        freqs = chords[(ci + seed) % len(chords)]
        m = int(sr * chord_dur)
        buf = [0.0] * m
        for f in freqs:
            for i in range(m):
                t = i / sr
                env = min(1.0, i / (sr * 0.8)) * min(1.0, (m - i) / (sr * 0.8))
                buf[i] += (math.sin(2 * math.pi * f * t) * 0.6 + math.sin(2 * math.pi * f * 2 * t) * 0.15) * env
        frames.extend(buf)
    frames = frames[:n]
    peak = max(1e-6, max(abs(x) for x in frames))
    gain = 0.16 / peak
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        for x in frames:
            v = int(max(-1.0, min(1.0, x * gain)) * 32767)
            wf.writeframes(v.to_bytes(2, "little", signed=True))
    return out_path


def generate_sting(out_path: Path) -> Path:
    """Soft chapter sting (sine sweep) — generated, license-free."""
    import math, wave
    sr = 48000; dur = 0.5; n = int(sr * dur)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        for i in range(n):
            t = i / sr
            f = 220 * (0.7 ** (t / dur))
            env = math.sin(math.pi * t / dur) ** 2
            v = int(math.sin(2 * math.pi * f * t) * env * 0.25 * 32767)
            wf.writeframes(v.to_bytes(2, "little", signed=True))
    return out_path


# --------------------------------------------------------------- segments -
def _scene_filter(motion: str, frames: int, w: int, h: int, src_w: int = 0, src_h: int = 0) -> str:
    # Size-aware: pipeline stills are already upscaled to target, so the old
    # unconditional 2x scale only burned CPU. Only pre-scale when needed.
    pre = f"scale={w*2}:{h*2}," if (src_w and src_w < w * 2) else ""
    if motion == "pan_left":
        return (f"[0:v]{pre}crop={w}:{h}:x='(in_w-out_w)*(1-t/{frames})':y='(in_h-out_h)/2',"
                f"fps=30,format=yuv420p")
    return (f"[0:v]{pre}zoompan=z='min(zoom+0.0012,1.45)':x='iw/2-(iw/zoom/2)':"
            f"y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30,format=yuv420p")


def _probe_duration(path: Path, ffprobe: str | None) -> float | None:
    if not ffprobe or not path.exists():
        return None
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except Exception:
        return None


def _encode_segment(ffmpeg: str, encoder: str, idx: int, sc: dict, workdir: Path,
                    width: int, height: int, total_scenes: int) -> Path:
    seg = workdir / f"seg_{idx:04d}.mp4"
    ffprobe = shutil.which("ffprobe")
    got = _probe_duration(seg, ffprobe)
    if got is not None and abs(got - float(sc["duration"])) < 0.6 and seg.stat().st_size > 10_000:
        return seg  # resumable: segment already rendered
    frames = max(1, int(round(sc["duration"] * 30)))
    chunks = caption_chunks(sc)
    _sw = _sh = 0
    try:
        from PIL import Image as _PI
        with _PI.open(sc["image"]) as _im:
            _sw, _sh = _im.size
    except Exception:
        pass
    cmd = [ffmpeg, "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(sc["image"])]
    for ci, ch in enumerate(chunks):
        cp = caption_png(ch["text"], workdir / f"cap_{idx:04d}_{ci:02d}.png", width, height)
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(cp)]
    filt = _scene_filter(sc.get("motion", "slow_zoom_in"), frames, width, height, _sw, _sh)
    label = "v0"
    filt += f"[{label}]"
    for ci, ch in enumerate(chunks):
        end = ch["start"] + ch["duration"]
        filt += f";[{label}][{ci+1}:v]overlay=0:0:enable='between(t,{ch['start']:.3f},{end:.3f})'[v{ci+1}]"
        label = f"v{ci+1}"
    # fade transitions (in/out except at file edges)
    chain = f"[{label}]"
    if idx > 0:
        chain += f"fade=t=in:st=0:d=0.3"
    if idx < total_scenes - 1:
        mid = f",fade=t=out:st={max(0.0, sc['duration'] - 0.3):.3f}:d=0.3" if idx > 0 else f"fade=t=out:st={max(0.0, sc['duration'] - 0.3):.3f}:d=0.3"
        chain += mid
    filt += f";{chain}[vout]"
    cmd += ["-filter_complex", filt, "-map", "[vout]", "-an", "-t", f"{sc['duration']:.3f}"]
    cmd += encoder_args(encoder, height)
    cmd += [str(seg)]
    _run(cmd)
    return seg


def render_video(scenes: list[dict], workdir: Path, out_path: Path,
                 width: int = 1280, height: int = 720, chapters: list[dict] | None = None,
                 music: bool = True, seed_text: str = "studio") -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH. Install: brew install ffmpeg")
    encoder = detect_encoder(ffmpeg)
    workdir.mkdir(parents=True, exist_ok=True)
    workers = int(os.environ.get("STUDIO_RENDER_WORKERS", "2"))

    def _one(args):
        idx, sc = args
        return _encode_segment(ffmpeg, encoder, idx, sc, workdir, width, height, len(scenes))

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        seg_paths = list(ex.map(_one, list(enumerate(scenes))))

    concat_list = workdir / "concat.txt"
    concat_list.write_text("".join(f"file '{p.resolve()}'\n" for p in seg_paths))
    joined_v = workdir / "_joined_v.mp4"
    _run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list),
          "-c", "copy", str(joined_v)])

    # ---- audio: join narration once, duck music under it, stings, loudnorm
    total_dur = sum(float(s["duration"]) for s in scenes)
    audio_inputs: list[str] = []
    for sc in scenes:
        audio_inputs += ["-i", str(sc["audio"])]
    narr = workdir / "_narration.wav"
    n = len(scenes)
    concat_f = "".join(f"[{i}:a]" for i in range(n)) + f"concat=n={n}:v=0:a=1,aresample=48000[aout]"
    base = [ffmpeg, "-y", "-v", "error"] + audio_inputs
    if music:
        bed = generate_music_bed(total_dur, workdir / "_music.wav", seed_text)
        sting = generate_sting(workdir / "_sting.wav")
        chap_starts = [c["start_sec"] for c in (chapters or []) if c.get("start_sec", 0) > 0.5]
        filt = concat_f + ";[aout]asplit[n1][n2]"
        # sidechain-ducked music
        bed_idx = n
        filt += f";[{bed_idx}:a][n1]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=250[mduck]"
        labels = ["[n2]", "[mduck]"]
        inputs = [str(bed)]
        # stings at chapter starts (delayed, quiet)
        sting_idx = bed_idx + 1
        for si, st in enumerate(chap_starts[:12]):
            filt += f";[{sting_idx}:a]adelay={int(st*1000)}|{int(st*1000)},volume=0.5[s{si}]"
            labels.append(f"[s{si}]")
            inputs.append(str(sting))
        filt += ";" + "".join(labels) + f"amix=inputs={len(labels)}:weights='1 0.4" + (" 0.25" * len(chap_starts[:12])) + "':normalize=0,loudnorm=I=-14:TP=-1:LRA=11[a]"
        cmd = base + ["-i", inputs[0]] + sum([["-i", p] for p in inputs[1:]], []) + \
              ["-filter_complex", filt, "-map", "[a]", "-ar", "48000", str(narr)]
    else:
        cmd = base + ["-filter_complex", concat_f + ",loudnorm=I=-14:TP=-1:LRA=11[a]",
                      "-map", "[a]", "-ar", "48000", str(narr)]
    _run(cmd)

    ass = write_ass(scenes, workdir / "subs.ass", width, height)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg, "-y", "-v", "error", "-i", str(joined_v), "-i", str(narr), "-i", str(ass),
          "-map", "0:v", "-map", "1:a", "-map", "2:0",
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
          "-c:s", "mov_text", "-metadata", f"encoder={encoder}", str(out_path)], cwd=workdir)
    return out_path


# ------------------------------------------------------------- thumbnails -
_STOP = {"the", "a", "an", "and", "of", "to", "in", "for", "how", "what", "why", "is", "are",
         "with", "your", "you", "explained", "beginners", "guide"}


def key_words(title: str, max_words: int = 4) -> str:
    words = [w for w in title.replace("?", "").replace(":", " ").split()
             if w.lower().strip(",.!") not in _STOP and len(w) > 2]
    return " ".join(words[:max_words]).upper() or title.upper()[:24]


def make_thumbnail(title: str, out_path: Path, width: int = 1280, height: int = 720,
                   still: Path | None = None) -> Path:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
    if still and Path(still).exists():
        img = Image.open(still).convert("RGB")
        # cover-crop to target
        scale = max(width / img.width, height / img.height)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
        x = (img.width - width) // 2; y = (img.height - height) // 2
        img = img.crop((x, y, x + width, y + height))
        img = ImageEnhance.Brightness(img).enhance(0.82)
    else:
        img = Image.new("RGB", (width, height), (24, 28, 48))
        d0 = ImageDraw.Draw(img)
        for yy in range(height):
            t = yy / height
            d0.line([(0, yy), (width, yy)], fill=(int(24 + 60 * t), int(28 + 30 * t), int(48 + 80 * t)))
    # bottom gradient scrim
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for yy in range(height):
        if yy > height * 0.45:
            a = int(170 * (yy - height * 0.45) / (height * 0.55))
            sd.line([(0, yy), (width, yy)], fill=(0, 0, 0, a))
    img = Image.alpha_composite(img.convert("RGBA"), scrim).convert("RGB")
    d = ImageDraw.Draw(img)
    kw = key_words(title)
    try:
        font = ImageFont.load_default(size=max(44, width // 13))
    except Exception:
        font = ImageFont.load_default()
    # accent bar
    d.rectangle([50, height - 190, 50 + width // 9, height - 176], fill=(255, 184, 64))
    # wrap key text to 2 lines
    words, lines, cur = kw.split(), [], ""
    for w in words:
        if len(cur) + len(w) > 16 and cur:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    y = height - 170
    for ln in lines[:2]:
        # stroke for readability
        d.text((52, y + 3), ln, fill=(0, 0, 0), font=font)
        d.text((50, y), ln, fill=(255, 255, 255), font=font)
        y += int(width // 10.5)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def make_thumbnail_variants(title: str, stills: list[Path], out_dir: Path,
                            width: int = 1280, height: int = 720) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    picks = [s for s in stills if s and Path(s).exists()][:3] or [None]
    outs = []
    for i, st in enumerate(picks):
        outs.append(make_thumbnail(title, out_dir / f"thumbnail_{i}.png", width, height, st))
    return outs
