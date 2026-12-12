"""Hardware profiler: detect this Mac and recommend an honest capability tier.

Tier is derived from unified memory (the binding constraint on Apple Silicon)
minus a reserve for macOS + frontend + render. Benchmark-derived numbers are
stored per-machine later; this module only classifies.
"""
from __future__ import annotations

import os
import platform
import shutil
import os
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
        out = subprocess.run(["/usr/sbin/sysctl" if os.path.exists("/usr/sbin/sysctl") else "sysctl", "-n", key], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except Exception:
        return None


def classify_tier(ram_gb: float) -> tuple[str, float, list[str]]:
    """Delegates to tiers.py (single source of truth for tier definitions)."""
    from .tiers import tier_for_ram, inference_budget_gb, TIERS
    tier = tier_for_ram(ram_gb)
    notes = [TIERS[tier]["notes"]]
    if ram_gb < 16:
        notes.append("Small quantized LLMs only; sequential (one heavy model at a time).")
    return tier, inference_budget_gb(ram_gb), notes


def probe() -> HardwareProfile:
    chip = _sysctl("machdep.cpu.brand_string") or platform.processor() or "unknown"
    cores = os.cpu_count() or 0
    mem_bytes = _sysctl("hw.memsize")
    # GiB (2^30): a "16 GB" Mac has 16 GiB of RAM — dividing by 1e9 inflated it
    # to 17.2 and misclassified every 16 GB machine as the next tier up.
    ram_gb = round(int(mem_bytes) / 2**30, 1) if mem_bytes and mem_bytes.isdigit() else 16.0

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
