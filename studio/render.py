"""FFmpeg compositor: stills + gentle camera motion (Ken Burns/pan) + narration
tracks + ASS subtitles burned in, loudness-normalised for YouTube (-14 LUFS).
Scene-graph in (list of dicts), one MP4 out. Swappable: any renderer that
consumes the same scene list can replace this module.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def _run(cmd: list[str], cwd: Path | None = None):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:6])}...\n{r.stderr[-2000:]}")
    return r


def ass_timestamp(sec: float) -> str:
    h = int(sec // 3600); m = int(sec % 3600 // 60); s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def write_ass(scenes: list[dict], out_path: Path) -> Path:
    """scenes: [{start, duration, subtitle}] -> styled ASS (chunked lines)."""
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour,"
        " Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow,"
        " Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,Arial,42,&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,36,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for sc in scenes:
        text = " ".join(sc.get("subtitle", "").split())
        # chunk into <=42 char lines on word boundaries
        words, chunks, cur = text.split(), [], ""
        for w in words:
            if len(cur) + len(w) + 1 > 42 and cur:
                chunks.append(cur); cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            chunks.append(cur)
        if not chunks:
            continue
        per = sc["duration"] / len(chunks)
        for i, ch in enumerate(chunks):
            start = sc["start"] + i * per
            end = start + per
            lines.append(
                f"Dialogue: 0,{ass_timestamp(start)},{ass_timestamp(end)},Default,,0,0,0,,{ch}"
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def _scene_filter(motion: str, frames: int, w: int, h: int) -> str:
    if motion == "pan_left":
        return (f"[0:v]scale={w*2}:{h*2},crop={w}:{h}:x='(in_w-out_w)*(1-t/{frames})':y='(in_h-out_h)/2',"
                f"fps=30,format=yuv420p[v]")
    # default: slow zoom in (Ken Burns)
    return (f"[0:v]scale={w*2}:{h*2},zoompan=z='min(zoom+0.0012,1.45)':x='iw/2-(iw/zoom/2)':"
            f"y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30,format=yuv420p[v]")


def _wrap(text: str, width: int = 38, max_lines: int = 3) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _burn_subtitle_image(image_path: Path, text: str, out_path: Path) -> Path:
    """Burn scene subtitles onto the still with Pillow.

    Why not ffmpeg's `subtitles` filter? Minimal/local ffmpeg builds may lack
    libass (verified on this machine: 'Unknown filter subtitles'). Pillow is
    already a hard dependency, so this path works everywhere. The same timing
    is also written as .ass and muxed as a soft mov_text track."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    lines = _wrap(text)
    try:
        font = ImageFont.load_default(size=max(24, w // 36))
    except Exception:
        font = ImageFont.load_default()
    draw = ImageDraw.Draw(img, "RGBA")
    line_h = int(w // 22)
    box_h = line_h * len(lines) + 28
    draw.rectangle([0, h - box_h, w, h], fill=(0, 0, 0, 165))
    y = h - box_h + 14
    for ln in lines:
        bbox = draw.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((w - tw) // 2, y), ln, fill=(255, 255, 255), font=font)
        y += line_h
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def render_video(scenes: list[dict], workdir: Path, out_path: Path,
                 width: int = 1280, height: int = 720) -> Path:
    """scenes: [{image, audio, duration, motion, subtitle, start}]"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH. Install: brew install ffmpeg")
    workdir.mkdir(parents=True, exist_ok=True)
    seg_paths = []
    for i, sc in enumerate(scenes):
        frames = max(1, int(round(sc["duration"] * 30)))
        seg = workdir / f"seg_{i:04d}.mp4"
        subbed = _burn_subtitle_image(Path(sc["image"]), sc.get("subtitle", ""), workdir / f"subbed_{i:04d}.png")
        cmd = [ffmpeg, "-y", "-v", "error", "-loop", "1", "-i", str(subbed),
               "-i", str(sc["audio"]),
               "-filter_complex", _scene_filter(sc.get("motion", "slow_zoom_in"), frames, width, height),
               "-map", "[v]", "-map", "1:a", "-t", f"{sc['duration']:.3f}",
               "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ar", "48000", "-ac", "2", str(seg)]
        _run(cmd)
        seg_paths.append(seg)

    concat_list = workdir / "concat.txt"
    concat_list.write_text("".join(f"file '{p.resolve()}'\n" for p in seg_paths))
    joined = workdir / "_joined.mp4"
    _run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list),
          "-c", "copy", str(joined)])

    ass = write_ass(scenes, workdir / "subs.ass")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Subtitles already burned in via Pillow; mux the ASS timing as a soft
    # mov_text track too, and loudness-normalise audio (YouTube ≈ -14 LUFS).
    _run([ffmpeg, "-y", "-v", "error", "-i", str(joined), "-i", str(ass),
          "-map", "0:v", "-map", "0:a", "-map", "1:0",
          "-af", "loudnorm=I=-14:TP=-1:LRA=11",
          "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-ac", "2",
          "-c:s", "mov_text", str(out_path)], cwd=workdir)
    return out_path


def make_thumbnail(title: str, out_path: Path, width: int = 1280, height: int = 720) -> Path:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (width, height), (24, 28, 48))
    d = ImageDraw.Draw(img)
    for y in range(height):
        t = y / height
        d.line([(0, y), (width, y)], fill=(int(24 + 60 * t), int(28 + 30 * t), int(48 + 80 * t)))
    try:
        font = ImageFont.load_default(size=64)
        small = ImageFont.load_default(size=30)
    except Exception:
        font = small = ImageFont.load_default()
    # wrap title
    words, lines, cur = title.split(), [], ""
    for w in words:
        if len(cur) + len(w) > 22 and cur:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    y = height // 2 - len(lines) * 40
    for ln in lines[:3]:
        d.text((60, y), ln.upper(), fill=(255, 255, 255), font=font)
        y += 84
    d.text((60, height - 70), "AUTONOMOUS YOUTUBE STUDIO", fill=(140, 200, 255), font=small)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path
