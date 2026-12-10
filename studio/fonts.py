"""Font loading for captions/thumbnails: bundled Inter Bold (OFL) first,
system fonts second, Pillow default LAST with a loud failure if it would
render below readable size (the old silent 10px fallback caused artifacts)."""
from __future__ import annotations

from pathlib import Path

from PIL import ImageFont

_BUNDLED = Path(__file__).resolve().parent / "assets" / "fonts" / "Inter-Bold.ttf"
_SYSTEM_CANDIDATES = [
    "Arial Bold.ttf", "Arial.ttf", "HelveticaNeue.ttc", "Helvetica.ttc",
    "Verdana Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def caption_font(size: int):
    size = int(size)
    if _BUNDLED.exists():
        return ImageFont.truetype(str(_BUNDLED), size)
    for name in _SYSTEM_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    raise RuntimeError(
        "No usable bold font found (bundled Inter missing and no system font). "
        "Captions would be illegible — refusing to render tiny fallback text."
    )


def font_name() -> str:
    try:
        return str(caption_font(20).getname())
    except Exception:
        return "unavailable"
