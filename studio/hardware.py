"""Hardware profiler: detect this Mac and recommend an honest capability tier.

Tier is derived from unified memory (the binding constraint on Apple Silicon)
minus a reserve for macOS + frontend + render. Benchmark-derived numbers are
stored per-machine later; this module only classifies.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, asdict


@dataclass
class HardwareProfile:
    chip: str
    architecture: str
    os_version: str
    total_ram_gb: float
    cpu_cores: int
    free_disk_gb: float
    ffmpeg_available: bool
    ffmpeg_version: str | None
    say_available: bool  # macOS built-in TTS (demo/zero-install narration)
    tier: str  # entry | balanced | studio
    inference_budget_gb: float
    notes: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def _sysctl(key: str) -> str | None:
    try:
        out = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except Exception:
        return None


def classify_tier(ram_gb: float) -> tuple[str, float, list[str]]:
    """Reserve: ~2GB OS/frontend baseline + 25% safety headroom for render."""
    budget = max(1.0, ram_gb - 2.0 - 0.25 * ram_gb)
    if ram_gb < 16:
        return "entry", budget, [
            "Small quantized LLMs only; sequential (one heavy model at a time).",
            "Lightweight image model; prefer 5-10 min videos.",
        ]
    if ram_gb < 32:
        return "balanced", budget, [
            "Mid-size quantized LLMs; FLUX.2-klein-4B only if smoke test passes.",
            "Recommended for 10-20 min videos with narrative-paced scenes.",
        ]
    return "studio", budget, [
        "Larger quantized LLMs; higher-resolution image variants.",
        "Multiple light tasks may run beside one heavy task.",
    ]


def probe() -> HardwareProfile:
    chip = _sysctl("machdep.cpu.brand_string") or platform.processor() or "unknown"
    cores = os.cpu_count() or 0
    mem_bytes = _sysctl("hw.memsize")
    ram_gb = round(int(mem_bytes) / 1e9, 1) if mem_bytes and mem_bytes.isdigit() else 16.0

    disk = shutil.disk_usage(os.path.expanduser("~"))
    free_gb = round(disk.free / 1e9, 1)

    ffmpeg = shutil.which("ffmpeg")
    ffver = None
    if ffmpeg:
        try:
            out = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=5)
            ffver = out.stdout.splitlines()[0] if out.stdout else None
        except Exception:
            pass

    tier, budget, notes = classify_tier(ram_gb)
    if not ffmpeg:
        notes.append("FFmpeg not found on PATH — rendering disabled until installed (brew install ffmpeg).")
    if free_gb < 20:
        notes.append("Low free disk space (<20GB) — model downloads may fail.")

    return HardwareProfile(
        chip=chip,
        architecture=platform.machine(),
        os_version=f"{platform.system()} {platform.release()}",
        total_ram_gb=ram_gb,
        cpu_cores=cores,
        free_disk_gb=free_gb,
        ffmpeg_available=bool(ffmpeg),
        ffmpeg_version=ffver,
        say_available=platform.system() == "Darwin" and bool(shutil.which("say")),
        tier=tier,
        inference_budget_gb=round(budget, 1),
        notes=notes,
    )
