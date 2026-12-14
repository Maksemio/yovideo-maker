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


def encoder_args(encoder: str, height: int, quality: str = "final") -> list[str]:
    """quality='segment' = near-lossless intermediates (survive re-encode);
    'final' = delivery encode."""
    if encoder == "h264_videotoolbox":
        br = _bitrate(height)
        if quality == "segment":
            br = br[:-1] + "M" if br.endswith("M") else br
            br = f"{int(br[:-1]) * 2}M"
        elif height >= 1440:
            br = "18M"
        return ["-c:v", "h264_videotoolbox", "-b:v", br, "-maxrate", br, "-bufsize", str(int(br[:-1]) * 2) + "M",
                "-pix_fmt", "yuv420p"]
    crf = "10" if quality == "segment" else "17"
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p"]


XFADE_DUR = 0.5


def zoompan_filter(idx: int, seg_dur: float, width: int, height: int, fps: int = 30) -> str:
    """Ken Burns: 4% slow zoom over the segment, alternating direction by
    panel parity, pre-scaled to 3840 wide (jitter-free). Returns filter tail
    starting from the still-input label [0:v]."""
    frames = max(1, int(round(seg_dur * fps)))
    if idx % 2 == 0:  # zoom in 1.00 -> 1.04
        z = f"1+0.04*on/{frames}"
    else:             # zoom out 1.04 -> 1.00
        z = f"1.04-0.04*on/{frames}"
    return (f"[0:v]scale=3840:-2,zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={width}x{height}:fps={fps},format=yuv420p")


def xfade_offsets(durations: list[float], fade: float = XFADE_DUR) -> list[float]:
    """xfade offsets for segment durations where every segment after the
    first carries a +fade head extension. Total output = sum(narration durs)."""
    offsets = []
    acc = 0.0
    for i, d in enumerate(durations):
        if i == 0:
            acc = d
        else:
            offsets.append(round(acc - fade, 3))
            acc = acc + (d + fade) - fade  # = acc + d … (kept explicit)
            acc = acc  # output length so far after this xfade
            acc = sum(durations[:i + 1])
    return offsets


# --------------------------------------------------------------- captions -
def ass_timestamp(sec: float) -> str:
    h = int(sec // 3600); m = int(sec % 3600 // 60); s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def caption_chunks(scene: dict, max_chars: int = 72, max_dur: float = 2.8) -> list[dict]:
    """Split scene narration into timed caption chunks covering ALL words.
    Uses word_timings [{word,start,end}] (scene-relative) when present,
    else proportional timing. Karaoke preset passes smaller windows."""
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
        # break BEFORE exceeding bounds (old code overshot by one word)
        if cur and (len(" ".join(cur)) + len(w) + 1 > max_chars or (e - cur_start) >= max_dur):
            chunks.append({"text": " ".join(cur), "start": round(cur_start, 3),
                           "duration": round(max(cur_end - cur_start, 0.4), 3)})
            cur, cur_start = [], s
        cur.append(w)
        cur_end = e
    if cur:
        chunks.append({"text": " ".join(cur), "start": round(cur_start, 3),
                       "duration": round(max(cur_end - cur_start, 0.4), 3)})
    # last chunk extends to scene end
    if chunks:
        chunks[-1]["duration"] = round(dur - chunks[-1]["start"], 3) if dur > chunks[-1]["start"] else chunks[-1]["duration"]
    return chunks


def _wrap_px(text: str, font, max_w: int, draw) -> list[str]:
    """Pixel-measured wrap (old char-count wrap overflowed for wide glyphs)."""
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) > max_w and cur:
            lines.append(cur); cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


CAPTION_PRESETS = {
    "minimal": {"pill": False, "stroke": 2, "uppercase": False, "highlight_last": False},
    "pop": {"pill": True, "stroke": 0, "uppercase": True, "highlight_last": True},
    "classic": {"pill": True, "stroke": 0, "uppercase": False, "highlight_last": False},
    "lower_third": {"pill": True, "stroke": 0, "uppercase": False, "highlight_last": False},
    "karaoke": {"pill": True, "stroke": 0, "uppercase": True, "highlight_last": True},
    "cinematic": {"pill": False, "stroke": 2, "uppercase": False, "highlight_last": False, "letterbox": True},
    # 2K cinema subtitles: minimalist pill (50% black), no pop/highlight,
    # MarginV-equivalent bottom = 5.2% of frame height (75px @1440p)
    "cinematic-2k": {"pill": True, "pill_alpha": 205, "stroke": 1, "uppercase": False,
                     "highlight_last": False, "bottom_frac": 0.052, "font_size_frac": 0.042, "shadow": 2},
}


def caption_png(text: str, out_path: Path, width: int, height: int, style: dict | None = None) -> Path:
    """Transparent caption card rendered at full frame size with a real font.
    Fixes vs v1: bundled Inter Bold, pixel wrap, resolution-scaled padding,
    text stroke, no silent tiny-font fallback. Style keys: preset, mode
    handled by caller, font_size (px, optional), position (bottom|center),
    uppercase, highlight (bool)."""
    from PIL import Image, ImageDraw
    from .fonts import caption_font
    style = dict(style or {})
    preset_name = style.pop("preset", "classic")
    merged = {**CAPTION_PRESETS.get(preset_name, CAPTION_PRESETS["classic"]), **style}
    if merged.get("uppercase"):
        text = text.upper()
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fsize = int(merged.get("font_size") or (height * float(merged["font_size_frac"]) if merged.get("font_size_frac") else max(24, height // 20)))
    if merged.get("font_size_scale"):
        fsize = int(fsize * float(merged["font_size_scale"]))
    font = caption_font(fsize)
    line_h = int(fsize * 1.25)
    max_w = int(width * 0.84)
    lines = _wrap_px(text, font, max_w, draw) or [text]
    pad_x, pad_y = max(12, width // 64), max(8, fsize // 3)
    radius = max(8, width // 96)
    texts_w = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        texts_w.append(bb[2] - bb[0])
    box_w = min(width - 2 * pad_x, (max(texts_w) if texts_w else 0) + pad_x * 2)
    box_h = line_h * len(lines) + pad_y * 2 - (line_h - fsize)
    bottom = int(height * float(merged.get("bottom_frac") or 0.08))
    y0 = (height - box_h) // 2 if merged.get("position") == "center" else height - box_h - bottom
    lower = preset_name == "lower_third"
    x0 = width // 20 if lower else (width - box_w) // 2
    if merged.get("pill", True):
        draw.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=radius,
                               fill=(0, 0, 0, int(merged.get("pill_alpha", 185))))
    stroke = int(merged.get("stroke") or 0)
    y = y0 + pad_y
    for li, ln in enumerate(lines):
        bb = draw.textbbox((0, 0), ln, font=font)
        tw = bb[2] - bb[0]
        tx = x0 + pad_x if lower else x0 + (box_w - tw) // 2
        if merged.get("highlight_last") and li == len(lines) - 1 and " " in ln:
            head, last = ln.rsplit(" ", 1)
            draw.text((tx, y), head + " ", fill=(255, 255, 255), font=font, stroke_width=stroke, stroke_fill=(0, 0, 0))
            hw = draw.textlength(head + " ", font=font)
            draw.text((tx + hw, y), last, fill=(255, 184, 64), font=font, stroke_width=stroke, stroke_fill=(0, 0, 0))
        else:
            if merged.get("shadow"):
                _sh = int(merged["shadow"])
                draw.text((tx + _sh, y + _sh), ln, fill=(0, 0, 0, 200), font=font, stroke_width=stroke, stroke_fill=(0, 0, 0))
            draw.text((tx, y), ln, fill=(255, 255, 255), font=font, stroke_width=stroke, stroke_fill=(0, 0, 0))
        y += line_h
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def write_ass(scenes: list[dict], out_path: Path, width: int = 1280, height: int = 720,
              style: dict | None = None) -> Path:
    style = style or {}
    _preset = CAPTION_PRESETS.get(style.get("preset", "classic"), {})
    _scale = float(style.get("font_size_scale") or 1.0)
    _cinema = style.get("preset") == "cinematic-2k"
    _fsize = int((height * 0.038 if _cinema else max(24, height // 20)) * _scale)
    _align = 5 if style.get("position") == "center" else 2
    _upper = bool(_preset.get("uppercase") or style.get("uppercase"))
    _karaoke = style.get("preset") == "karaoke"
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("{", r"\{").replace("}", r"\}")
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour,"
        " Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow,"
        " Alignment, MarginL, MarginR, MarginV, Encoding",
        (f"Style: Default,Inter,{_fsize},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,4,1,2,{_align},40,40,{int(height * 0.052)},1"
         if _cinema else
         f"Style: Default,Inter,{_fsize},&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,3,1,{_align},40,40,36,1"),
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for sc in scenes:
        chunks = caption_chunks(sc, max_chars=20, max_dur=1.4) if _karaoke else caption_chunks(sc)
        for ch in chunks:
            start = sc.get("start", 0) + ch["start"]
            txt = esc(ch["text"].upper() if _upper else ch["text"])
            if _karaoke:
                # true karaoke: per-word \kf sweep (centiseconds per word)
                _ws = txt.split()
                if len(_ws) > 1:
                    _cs = max(1, int(ch["duration"] * 100 / len(_ws)))
                    txt = " ".join(f"{{\\kf{_cs}}}{w}" for w in _ws)
            lines.append(f"Dialogue: 0,{ass_timestamp(start)},{ass_timestamp(start + ch['duration'])},Default,,0,0,0,,{txt}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


# ------------------------------------------------------------------ music -
# Original procedural music engine v2: many progressions/moods/layers seeded
# per video, so no two videos share a bed. All synthesis is ours (no licence
# risk, monetization-safe). Imported user tracks are handled by the caller.
_MUSIC_MOODS = {
    "calm": {"chord_dur": 4.0, "layers": ("pad",), "gain": 0.15,
             "progressions": [[[220, 261.63, 329.63], [174.61, 220, 261.63], [130.81, 164.81, 196], [196, 246.94, 293.66]],
                              [[261.63, 329.63, 392], [220, 261.63, 329.63], [174.61, 220, 261.63], [196, 246.94, 293.66]]]},
    "upbeat": {"chord_dur": 2.0, "layers": ("pad", "arp", "bass"), "gain": 0.17,
               "progressions": [[[261.63, 329.63, 392], [196, 246.94, 293.66], [220, 261.63, 329.63], [174.61, 220, 261.63]],
                                [[220, 261.63, 329.63], [174.61, 220, 261.63], [261.63, 329.63, 392], [196, 246.94, 293.66]]]},
    "cinematic": {"chord_dur": 5.0, "layers": ("pad", "bass"), "gain": 0.16,
                  "progressions": [[[146.83, 220, 293.66], [164.81, 246.94, 329.63], [130.81, 196, 261.63], [110, 164.81, 220]]]},
    "corporate": {"chord_dur": 2.5, "layers": ("pad", "arp"), "gain": 0.15,
                  "progressions": [[[261.63, 329.63, 392], [220, 261.63, 329.63], [174.61, 220, 261.63], [196, 246.94, 293.66]]]},
    "lofi": {"chord_dur": 3.0, "layers": ("pad", "arp"), "gain": 0.14,
             "progressions": [[[196, 246.94, 293.66], [220, 261.63, 329.63], [174.61, 220, 261.63], [164.81, 207.65, 246.94]],
                              [[146.83, 174.61, 220], [164.81, 196, 246.94], [196, 246.94, 293.66], [174.61, 220, 261.63]]]},
    "dark": {"chord_dur": 5.0, "layers": ("pad", "bass"), "gain": 0.16,
             "progressions": [[[110, 130.81, 164.81], [98, 123.47, 146.83], [87.31, 110, 130.81], [82.41, 98, 123.47]],
                              [[146.83, 174.61, 220], [130.81, 164.81, 196], [110, 130.81, 164.81], [98, 123.47, 146.83]]]},
    "inspirational": {"chord_dur": 2.5, "layers": ("pad", "arp", "bass"), "gain": 0.16,
                      "progressions": [[[261.63, 329.63, 392], [246.94, 293.66, 369.99], [174.61, 220, 261.63], [196, 246.94, 293.66]],
                                       [[329.63, 392, 493.88], [261.63, 329.63, 392], [220, 261.63, 329.63], [196, 246.94, 293.66]]]},
}
MUSIC_MOODS = tuple(_MUSIC_MOODS.keys())


def generate_light_bed(duration_sec: float, out_path: Path, seed_text: str = "studio") -> Path:
    """Ultra-light background bed: slow sparse pad chords only — no melody,
    no pulse, no arp. Designed to sit far under narration and be felt, not
    heard (the 'light background music' option). Deterministic per seed."""
    import math, random, wave
    sr = 48000
    n = int(sr * max(1.0, duration_sec))
    seed = int.from_bytes(hashlib.sha256(f"light:{seed_text}".encode()).digest()[:8], "little")
    rng = random.Random(seed)
    chords = [[220, 261.63, 329.63], [174.61, 220, 261.63], [196, 246.94, 293.66], [164.81, 196, 246.94]]
    _tr = 2 ** (rng.choice([-2, -1, 0, 1, 2]) / 12)
    chords = [[f * _tr for f in ch] for ch in chords]
    chord_dur = 8.0 * rng.choice([0.85, 1.0, 1.0, 1.15])
    frames = [0.0] * n
    def _tone(start_s, dur_s, freq, amp):
        s0 = int(start_s * sr); m = int(dur_s * sr)
        for i in range(max(0, m)):
            idx = s0 + i
            if idx >= n:
                break
            t = i / sr
            env = min(1.0, i / (sr * 1.2)) * min(1.0, (m - i) / (sr * 1.2))
            frames[idx] += (math.sin(2 * math.pi * freq * t) + 0.18 * math.sin(4 * math.pi * freq * t)) * amp * env
    rot = seed % 4
    for ci in range(int(duration_sec / chord_dur) + 2):
        for f in chords[(ci + rot) % 4]:
            _tone(ci * chord_dur, chord_dur, f, 0.10)
    peak = max(1e-6, max(abs(x) for x in frames))
    gain = 0.10 / peak
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        buf = bytearray()
        for x in frames:
            v = int(max(-32767, min(32767, x * gain * 32767)))
            buf += v.to_bytes(2, "little", signed=True)
        wf.writeframes(bytes(buf))
    return out_path


def generate_music_bed(duration_sec: float, out_path: Path, seed_text: str = "studio",
                       mood: str = "calm") -> Path:
    """Procedural music v2: mood × progression × seeded layers (pad/arp/bass).
    Deterministic per seed; different seeds/moods produce audibly different beds."""
    import math, random, wave
    sr = 48000
    n = int(sr * max(1.0, duration_sec))
    seed = int.from_bytes(hashlib.sha256(f"{mood}:{seed_text}".encode()).digest()[:8], "little")
    rng = random.Random(seed)
    cfg = _MUSIC_MOODS.get(mood, _MUSIC_MOODS["calm"])
    prog = cfg["progressions"][seed % len(cfg["progressions"])]
    rotation = seed % len(prog)
    transpose = 2 ** (rng.choice([-2, -1, 0, 0, 1, 2]) / 12)
    chord_dur = cfg["chord_dur"] * rng.choice([0.9, 1.0, 1.0, 1.1])
    frames = [0.0] * n

    def add_tone(start_s, dur_s, freq, amp, harmonics=(1.0,)):
        s0 = int(start_s * sr); m = int(dur_s * sr)
        for i in range(max(0, m)):
            idx = s0 + i
            if idx >= n:
                break
            t = i / sr
            env = min(1.0, i / (sr * 0.25)) * min(1.0, (m - i) / (sr * 0.25))
            v = 0.0
            for hi, ha in enumerate(harmonics):
                v += math.sin(2 * math.pi * freq * (hi + 1) * t) * ha
            frames[idx] += v * amp * env

    # per-mood timbre: harmonic recipe differs audibly between beds
    _harmonics = {"dark": (1.0, 0.35, 0.10), "cinematic": (1.0, 0.22, 0.06),
                  "inspirational": (1.0, 0.28, 0.12), "upbeat": (1.0, 0.18),
                  "lofi": (0.8, 0.30, 0.08), "calm": (1.0, 0.15), "corporate": (1.0, 0.18)}.get(mood, (1.0, 0.15))
    _melody_on = mood in ("cinematic", "inspirational", "dark", "lofi")
    _pulse_on = mood in ("cinematic", "dark", "upbeat")
    _mel_deg = 0
    total_chords = int(duration_sec / chord_dur) + 2
    for ci in range(total_chords):
        base = ci * chord_dur
        # intensity arc: sparse intro/outro, full middle (chapter-level dynamics)
        _frac = base / max(1.0, duration_sec)
        _sparse = _frac < 0.12 or _frac > 0.92
        freqs = [f * transpose for f in prog[(ci + rotation) % len(prog)]]
        if "pad" in cfg["layers"]:
            for f in freqs:
                add_tone(base, chord_dur, f, 0.20, _harmonics)
        if "bass" in cfg["layers"]:
            add_tone(base, chord_dur, freqs[0] / 2, 0.22, (1.0, 0.25, 0.06))
        if "arp" in cfg["layers"] and not _sparse:
            step = chord_dur / 8
            for k in range(8):
                f = freqs[rng.randrange(len(freqs))] * (2 if rng.random() < 0.3 else 1)
                add_tone(base + k * step, step * 0.9, f, 0.10, _harmonics)
        if _pulse_on and not _sparse:
            for k in range(2):
                add_tone(base + k * chord_dur / 2, 0.22, 55.0 * transpose, 0.16, (1.0, 0.3))
        if _melody_on and not _sparse:
            # seeded random-walk melody over chord tones + octave (variation per video)
            _mel_deg = max(0, min(7, _mel_deg + rng.choice([-2, -1, -1, 0, 1, 1, 2])))
            _pool = sorted(freqs) + [f * 2 for f in freqs]
            add_tone(base, chord_dur * 0.9, _pool[_mel_deg % len(_pool)], 0.075, _harmonics)
    peak = max(1e-6, max(abs(x) for x in frames))
    gain = cfg["gain"] / peak
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        buf = bytearray()
        for x in frames:
            v = int(max(-1.0, min(1.0, x * gain)) * 32767)
            buf += v.to_bytes(2, "little", signed=True)
        wf.writeframes(bytes(buf))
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
def _scene_filter(motion: str, frames: int, w: int, h: int, src_w: int = 0, src_h: int = 0,
                  atmosphere: list[str] | None = None) -> str:
    """Full-frame base (NO crop-zoom — slow zoom deleted by design: it cropped
    ~31% of every frame at 1.45x and felt narrow/boring over long videos).
    Motion now = atmosphere filters + overlay weather + panel transitions.
    Legacy motion values ('slow_zoom_in'/'pan_left') map to static full-frame."""
    parts = []
    if src_w and src_w < w:
        parts.append(f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}")
    parts.append("fps=30")
    for fx in (atmosphere or []):
        if fx == "grain":
            parts.append("noise=alls=7:allf=t")
        elif fx == "vignette":
            parts.append("vignette=PI/4")
        elif fx == "fog":
            parts.append("vignette=PI/3")
        elif fx == "flicker":
            parts.append("eq=brightness='0.025*sin(2*PI*t*1.7)':eval=frame")
        elif fx == "letterbox":
            parts.append(f"crop={w}:{h}*0.86:0:{h}*0.07,scale={w}:{h}")
    parts.append("format=yuv420p")
    return "[0:v]" + ",".join(parts)


def _atmos_frames(kind: str, workdir: Path, width: int, height: int, count: int = 24) -> Path:
    """Procedural animated overlay frames (rain streaks / rising embers),
    cached per render. Returns the directory holding %02d.png frames."""
    from PIL import Image, ImageDraw
    import random as _random
    d = workdir / f"atmos_{kind}_{width}x{height}"
    if d.exists() and any(d.glob("*.png")):
        return d
    d.mkdir(parents=True, exist_ok=True)
    rng = _random.Random(42 if kind == "rain" else 7)
    drops = [(rng.randint(0, width), rng.randint(0, height), rng.randint(14, 30)) for _ in range(260)]
    embers = [(rng.randint(0, width), rng.randint(0, height), rng.uniform(0.6, 2.2), rng.randint(1, 3)) for _ in range(90)]
    for fi in range(count):
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        if kind == "rain":
            for x, y, ln in drops:
                yy = (y + fi * 26) % (height + 40) - 20
                dr.line([(x, yy), (x - ln // 5, yy + ln)], fill=(190, 210, 235, 110), width=2)
        else:  # embers
            for x, y, sp, r in embers:
                yy = (y - fi * sp * 3) % height
                dr.ellipse([x - r, yy - r, x + r, yy + r], fill=(255, 170, 60, 170))
        img.save(d / f"{fi:02d}.png")
    return d


def _gutter_png(workdir: Path, width: int, height: int) -> Path:
    """Comic panel gutter flash frame (white border, transparent center)."""
    from PIL import Image, ImageDraw
    p = workdir / f"gutter_{width}x{height}.png"
    if not p.exists():
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        bw = max(6, width // 160)
        dr.rectangle([0, 0, width - 1, height - 1], outline=(255, 255, 255, 255), width=bw)
        p.parent.mkdir(parents=True, exist_ok=True)
        img.save(p)
    return p


ATMOSPHERE_KEYWORDS = {
    "rain": ("rain", "storm", "downpour", "wet street", "umbrella"),
    "embers": ("fire", "flame", "ember", "burning", "inferno", "spark"),
    "fog": ("fog", "mist", "smoke", "haze", "shadow", "dark alley"),
    "flicker": ("lightning", "thunder", "electric", "storm", "flicker"),
    "grain": ("dark", "noir", "mystery", "night", "gritty", "comic"),
    "vignette": ("cinematic", "moody", "dark", "noir", "mystery"),
}


def pick_atmosphere(text: str, base: list[str] | None = None) -> list[str]:
    """Word-boundary keyword matching (substring matching caused false hits
    like 'sparked his interest' -> embers)."""
    import re as _re
    t = (text or "").lower()
    out = list(base or [])
    for name, kws in ATMOSPHERE_KEYWORDS.items():
        if any(_re.search(r"\b" + _re.escape(k) + r"\b", t) for k in kws) and name not in out:
            out.append(name)
    if "grain" not in out:
        out.append("grain")
    return out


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


def _segment_key(idx: int, sc: dict, chunks: list[dict], style: dict | None, caption_mode: str,
                 profile: str = "clean", seg_dur: float | None = None, w: int = 0, h: int = 0) -> str:
    """Content hash for segment cache: image identity + captions + style.
    (Old key was index+duration only — regenerated images/captions were
    silently ignored because stale segments were reused.)"""
    p = Path(sc["image"])
    try:
        st = p.stat()
        ident = f"{p.resolve()}:{st.st_size}:{int(st.st_mtime)}"
    except Exception:
        ident = str(p)
    payload = "|".join([ident, sc.get("motion", ""), f"{sc['duration']:.2f}",
                        caption_mode, repr(sorted((style or {}).items())),
                        ",".join(sc.get("atmosphere") or []),
                        profile, f"{seg_dur or sc['duration']:.2f}",
                        f"{w}x{h}@30",
                        ";".join(f"{c['text']}@{c.get('start', 0):.2f}+{c.get('duration', 0):.2f}" for c in chunks)])
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def _encode_segment(ffmpeg: str, encoder: str, idx: int, sc: dict, workdir: Path,
                    width: int, height: int, total_scenes: int,
                    caption_mode: str = "burned", caption_style: dict | None = None,
                    profile: str = "clean", seg_dur: float | None = None, head_ext: float = 0.0) -> Path:
    _cinematic = profile == "cinematic-2k"
    _seg_dur = float(seg_dur if seg_dur is not None else sc["duration"])
    chunks = (caption_chunks(sc, max_chars=20, max_dur=1.4)
              if (caption_style or {}).get("preset") == "karaoke" else caption_chunks(sc)) \
        if caption_mode in ("burned", "both") else []
    key = _segment_key(idx, sc, chunks, caption_style, caption_mode, profile, _seg_dur, width, height)
    seg = workdir / f"seg_{idx:04d}_{key}.mp4"
    ffprobe = shutil.which("ffprobe")
    got = _probe_duration(seg, ffprobe)
    if got is not None and abs(got - _seg_dur) < 0.6 and seg.stat().st_size > 10_000:
        return seg  # resumable AND content-identical
    frames = max(1, int(round(_seg_dur * 30)))
    _sw = _sh = 0
    try:
        from PIL import Image as _PI
        with _PI.open(sc["image"]) as _im:
            _sw, _sh = _im.size
    except Exception:
        pass
    cmd = [ffmpeg, "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(sc["image"])]
    for ci, ch in enumerate(chunks):
        cp = caption_png(ch["text"], workdir / f"cap_{idx:04d}_{ci:02d}.png", width, height, caption_style)
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(cp)]
    atmosphere = [] if _cinematic else list(sc.get("atmosphere") or [])
    atmos_inputs: list[int] = []
    next_input = 1 + len(chunks)
    for kind in ("rain", "embers"):
        if kind in atmosphere:
            frames_dir = _atmos_frames(kind, workdir, width, height)
            cmd += ["-loop", "1", "-framerate", "30", "-i", str(frames_dir / "%02d.png")]
            atmos_inputs.append(next_input)
            next_input += 1
    gutter_input = None
    if not _cinematic and sc.get("chapter_start") and idx > 0:
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(_gutter_png(workdir, width, height))]
        gutter_input = next_input
        next_input += 1
    if _cinematic:
        # Ken Burns from a 3840-wide pre-scale (jitter-free), alternating zoom
        filt = zoompan_filter(idx, _seg_dur, width, height)
        label = "v0"
        filt += f"[{label}]"
    else:
        filt = _scene_filter(sc.get("motion", "static"), frames, width, height, _sw, _sh, atmosphere)
        if (caption_style or {}).get("preset") == "cinematic" and "letterbox" not in atmosphere:
            atmosphere = atmosphere + ["letterbox"]
            filt = _scene_filter(sc.get("motion", "static"), frames, width, height, _sw, _sh, atmosphere)
        label = "v0"
        filt += f"[{label}]"
    for ci, ch in enumerate(chunks):
        _cs = ch["start"] + head_ext
        end = _cs + ch["duration"]
        filt += f";[{label}][{ci+1}:v]overlay=0:0:enable='between(t,{_cs:.3f},{end:.3f})'[v{ci+1}]"
        label = f"v{ci+1}"
    for ai in atmos_inputs:
        filt += f";[{label}][{ai}:v]overlay=0:0[v{ai}]"
        label = f"v{ai}"
    if gutter_input is not None:
        filt += f";[{label}][{gutter_input}:v]overlay=0:0:enable='between(t,0,0.18)'[vg]"
        label = "vg"
    # clean profile: hard cut; cinematic: assembly pass crossfades segments
    filt += f";[{label}]null[vout]"
    cmd += ["-filter_complex", filt, "-map", "[vout]", "-an", "-t", f"{_seg_dur:.3f}"]
    cmd += encoder_args(encoder, height, "segment" if _cinematic else "final")
    cmd += [str(seg)]
    _run(cmd)
    return seg


def _assemble_cinematic(ffmpeg: str, seg_paths: list[Path], durations: list[float],
                        workdir: Path, width: int, height: int) -> Path:
    """Cinematic assembly: xfade chain (0.5s) + unified film grain, encoded
    once (VideoToolbox 18M on Apple Silicon, else libx264 CRF17). Segment
    durations already include the +0.5s head extension after the first, so
    total runtime == sum(narration durations) exactly."""
    out = workdir / "_assembled.mp4"
    inputs: list[str] = []
    for pth in seg_paths:
        inputs += ["-i", str(pth)]
    if len(seg_paths) == 1:
        filt = "[0:v]noise=alls=4:allf=t+u,format=yuv420p[vout]"
    else:
        offsets = xfade_offsets(durations)
        filt = "[0:v][1:v]" + f"xfade=transition=fade:duration={XFADE_DUR}:offset={offsets[0]:.3f}[vx1]"
        for i in range(2, len(seg_paths)):
            filt += f";[vx{i-1}][{i}:v]xfade=transition=fade:duration={XFADE_DUR}:offset={offsets[i-1]:.3f}[vx{i}]"
        filt += f";[vx{len(seg_paths)-1}]noise=alls=4:allf=t+u,format=yuv420p[vout]"
    enc = "libx264"
    try:
        r = subprocess.run([ffmpeg, "-encoders"], capture_output=True, text=True, timeout=30)
        if "h264_videotoolbox" in (r.stdout or ""):
            enc = "h264_videotoolbox"
    except Exception:
        pass
    cmd = [ffmpeg, "-y", "-v", "error"] + inputs + \
          ["-filter_complex", filt, "-map", "[vout]", "-an"] + encoder_args(enc, height, "final") + [str(out)]
    _run(cmd)
    return out, enc


def _assemble_hardcut_trimmed(ffmpeg: str, seg_paths: list[Path], durations: list[float],
                              workdir: Path, width: int, height: int) -> tuple[Path, str]:
    """Fallback when xfade assembly fails: re-encode segments WITHOUT their
    +0.5s head extensions (trimmed) and hard-concat — total runtime stays
    exactly sum(narration durations), never the drifted concat-copy."""
    out = workdir / "_assembled.mp4"
    inputs: list[str] = []
    for pth in seg_paths:
        inputs += ["-i", str(pth)]
    filt_parts = []
    for i in range(len(seg_paths)):
        head = XFADE_DUR if i > 0 else 0.0
        filt_parts.append(f"[{i}:v]trim=start={head:.3f}:duration={durations[i]:.3f},setpts=PTS-STARTPTS[v{i}]")
    filt = ";".join(filt_parts) + ";" + "".join(f"[v{i}]" for i in range(len(seg_paths))) +            f"concat=n={len(seg_paths)}:v=1:a=0,format=yuv420p[vout]"
    enc = "libx264"
    try:
        r = subprocess.run([ffmpeg, "-encoders"], capture_output=True, text=True, timeout=30)
        if "h264_videotoolbox" in (r.stdout or ""):
            enc = "h264_videotoolbox"
    except Exception:
        pass
    cmd = [ffmpeg, "-y", "-v", "error"] + inputs + \
          ["-filter_complex", filt, "-map", "[vout]", "-an"] + encoder_args(enc, height, "final") + [str(out)]
    _run(cmd)
    return out, enc


def render_video(scenes: list[dict], workdir: Path, out_path: Path,
                 width: int = 1280, height: int = 720, chapters: list[dict] | None = None,
                 music=True, seed_text: str = "studio", mood: str = "calm",
                 caption_mode: str = "burned", caption_style: dict | None = None,
                 on_progress=None, music_offset: float = 0.0, light_generated: bool = False,
                 profile: str = "clean") -> Path:
    """profile='cinematic-2k': Ken Burns zoompan segments + xfade assembly +
    film grain + cinema subtitles. profile='clean': hard cuts, no effects.
    music: True/'generated-light' -> ultra-light sparse bed; 'generated'
    -> full procedural bed in `mood`; Path -> imported track looped from
    `music_offset`; False/'off' -> narration only.
    caption_mode: burned (default) | soft | both | off."""
    _cinematic = profile == "cinematic-2k"
    # Hard cuts only (user direction): no atmosphere overlays, no letterbox.
    for _sc in scenes:
        _sc["atmosphere"] = []
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH. Install: brew install ffmpeg")
    encoder = detect_encoder(ffmpeg)
    workdir.mkdir(parents=True, exist_ok=True)
    workers = int(os.environ.get("STUDIO_RENDER_WORKERS", "2"))
    done_count = {"n": 0}
    import threading as _th
    _lock = _th.Lock()

    _durations = [float(sc["duration"]) for sc in scenes]
    _seg_durs = [d + (XFADE_DUR if ( _cinematic and i > 0) else 0.0) for i, d in enumerate(_durations)]

    def _one(args):
        idx, sc = args
        p = _encode_segment(ffmpeg, encoder, idx, sc, workdir, width, height, len(scenes),
                            caption_mode, caption_style, profile=profile,
                            seg_dur=_seg_durs[idx], head_ext=(XFADE_DUR if (_cinematic and idx > 0) else 0.0))
        with _lock:
            done_count["n"] += 1
            if on_progress:
                try:
                    on_progress(done_count["n"], len(scenes))
                except Exception:
                    pass
        return p

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        seg_paths = list(ex.map(_one, list(enumerate(scenes))))

    _used_encoder = encoder
    if _cinematic:
        try:
            joined_v, _used_encoder = _assemble_cinematic(ffmpeg, seg_paths, _durations, workdir, width, height)
        except Exception:
            import logging as _lg
            _lg.getLogger("yovideo.render").exception("cinematic assembly failed — falling back to trimmed hard-cut re-encode")
            joined_v, _used_encoder = _assemble_hardcut_trimmed(ffmpeg, seg_paths, _durations, workdir, width, height)
    else:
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
    music_on = music is True or (isinstance(music, str) and music not in ("off", "")) or isinstance(music, Path)
    if music_on:
        if isinstance(music, Path) and music.exists():
            bed = music
            _off = ["-ss", str(music_offset)] if music_offset and music_offset > 0 else []
            bed_input_args = ["-stream_loop", "-1"] + _off + ["-i", str(bed)]
        elif light_generated or (isinstance(music, str) and music == "generated-light"):
            bed = generate_light_bed(total_dur, workdir / "_music.wav", seed_text)
            bed_input_args = ["-i", str(bed)]
        else:
            bed = generate_music_bed(total_dur, workdir / "_music.wav", seed_text,
                                     mood if isinstance(music, str) and music != "generated" else mood)
            bed_input_args = ["-i", str(bed)]
        # narration + music bed only — no chapter stings (clean, unobtrusive)
        filt = concat_f + ";[aout]asplit[n1][n2]"
        bed_idx = n
        filt += f";[{bed_idx}:a][n1]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=250[mduck]"
        filt += ";[n2][mduck]amix=inputs=2:weights='1 0.4':normalize=0,loudnorm=I=-14:TP=-1:LRA=11[a]"
        cmd = base + bed_input_args + \
              ["-filter_complex", filt, "-map", "[a]", "-ar", "48000", str(narr)]
    else:
        cmd = base + ["-filter_complex", concat_f + ",loudnorm=I=-14:TP=-1:LRA=11[a]",
                      "-map", "[a]", "-ar", "48000", str(narr)]
    _run(cmd)

    ass = write_ass(scenes, workdir / "subs.ass", width, height, caption_style)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Copy subs.ass next to the video for download/reuse
    try:
        (out_path.parent / "subs.ass").write_bytes(ass.read_bytes())
    except Exception:
        pass
    sub_args = []
    if caption_mode in ("soft", "both"):
        sub_args = ["-map", "2:0", "-c:s", "mov_text",
                    "-disposition:s:0", "default" if caption_mode == "soft" else "none"]
    _run([ffmpeg, "-y", "-v", "error", "-i", str(joined_v), "-i", str(narr), "-i", str(ass),
          "-map", "0:v", "-map", "1:a", *sub_args,
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
          "-metadata", f"encoder={_used_encoder if _cinematic else encoder}", str(out_path)], cwd=workdir)
    try:
        (workdir / "_encoder.txt").write_text(_used_encoder if _cinematic else encoder)
    except Exception:
        pass
    # prune bulky intermediates (segments + caption cards) after success —
    # resumability only matters until the final file exists
    try:
        for _f in list(workdir.glob("seg_*.mp4")) + list(workdir.glob("cap_*.png")):
            _f.unlink(missing_ok=True)
    except Exception:
        pass
    return out_path


# ------------------------------------------------------------- thumbnails -
_STOP = {"the", "a", "an", "and", "of", "to", "in", "for", "how", "what", "why", "is", "are",
         "with", "your", "you", "explained", "beginners", "guide", "from", "into", "over", "under", "with", "upon", "per"}


def key_words(title: str, max_words: int = 3) -> str:
    """Thumbnail punch text: 2-3 words max (readable at 320px mobile size).
    Numbers kept (they're hooks: '10 Years', '3:47 AM')."""
    words = [w for w in title.replace("?", "").replace(":", " ").split()
             if w.lower().strip(",.!") not in _STOP and (len(w) > 2 or any(ch.isdigit() for ch in w))]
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
    # halftone dots (comic print texture) over the scrim area
    hd = ImageDraw.Draw(img)
    step = max(10, width // 64)
    for hy in range(int(height * 0.5), height, step):
        for hx in range(0, width, step):
            r = max(1, (hy - int(height * 0.5)) // step // 3)
            hd.ellipse([hx, hy, hx + r * 2, hy + r * 2], fill=(0, 0, 0))
    d = ImageDraw.Draw(img)
    kw = key_words(title, max_words=3)
    from .fonts import caption_font
    # shrink-to-fit: reduce font until the key text fits 2 lines within width
    fsize = max(44, width // 13)
    font = caption_font(fsize)
    def _wrap2(text, fnt):
        ws, ls, c = text.split(), [], ""
        for w in ws:
            trial = f"{c} {w}".strip()
            if d.textlength(trial, font=fnt) > width - 100 and c:
                ls.append(c); c = w
            else:
                c = trial
        if c:
            ls.append(c)
        return ls
    lines = _wrap2(kw, font)
    # shrink-to-fit BOTH width (<=2 lines) and height (text block must end
    # above the bottom edge — the old fixed 170px block clipped line 2)
    _block_h = lambda n, fs: int(n * fs * 1.25)
    while fsize > 24 and (len(lines) > 2 or _block_h(min(2, len(lines)), fsize) > height * 0.34):
        fsize = int(fsize * 0.85)
        font = caption_font(fsize)
        lines = _wrap2(kw, font)
    lines = lines[:2]
    _bar_y = height - _block_h(len(lines), fsize) - 34
    d.rectangle([50, _bar_y, 50 + width // 9, _bar_y + 14], fill=(255, 184, 64))
    y = _bar_y + 24
    for ln in lines:
        sw = max(2, width // 320)
        d.text((50, y), ln, fill=(255, 255, 255), font=font, stroke_width=sw, stroke_fill=(0, 0, 0))
        y += int(fsize * 1.25)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def make_thumbnail_variants(title: str, stills: list[Path], out_dir: Path,
                            width: int = 1280, height: int = 720) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # pick by visual energy (contrast/sharpness proxy) instead of first stills
    def _score(p: Path) -> float:
        try:
            from PIL import Image, ImageStat
            with Image.open(p) as im:
                g = im.convert("L")
                st = ImageStat.Stat(g)
                mean = float(st.mean[0])
                # penalize blown-out / near-uniform frames (white bursts score
                # high stddev but make unreadable thumbnails)
                score = float(st.stddev[0])
                small = g.resize((128, 72))
                px = list(small.getdata())
                white_frac = sum(1 for v in px if v >= 250) / max(1, len(px))
                if white_frac > 0.22:
                    score *= 0.12
                elif white_frac > 0.12:
                    score *= 0.45
                if mean > 215:
                    score *= 0.15
                elif mean > 195:
                    score *= 0.5
                if mean < 25:
                    score *= 0.4
                return score
        except Exception:
            return 0.0
    usable = [s for s in stills if s and Path(s).exists()]
    ranked = sorted(usable, key=_score, reverse=True)
    # spread picks across the video (best, middle, late) for variety
    picks: list[Path | None] = []
    if ranked:
        picks.append(ranked[0])
        if len(ranked) > 2:
            picks.append(ranked[len(ranked) // 2])
        if len(ranked) > 1 and ranked[-1] not in picks:
            picks.append(ranked[-1])
    picks = picks[:3] or [None]
    outs = []
    for i, st in enumerate(picks):
        outs.append(make_thumbnail(title, out_dir / f"thumbnail_{i}.png", width, height, st))
    return outs
