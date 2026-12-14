from pathlib import Path

from studio import render as rm
from studio.providers import enhance_image_prompts, TemplateLLM

ROOT = Path(__file__).resolve().parent.parent


def test_zoom_only_in_cinematic_profile():
    # Clean profile stays zoom-free full-frame (the old invariant);
    # Ken Burns zoompan lives ONLY in the cinematic-2k profile helper.
    f = rm._scene_filter("slow_zoom_in", 300, 1280, 720, 1280, 720)
    assert "zoompan" not in f
    assert "crop=" not in f  # full-frame: nothing cropped away
    zin = rm.zoompan_filter(0, 8.0, 2560, 1440)
    zout = rm.zoompan_filter(1, 8.0, 2560, 1440)
    assert "zoompan" in zin and "3840" in zin and "2560x1440" in zin
    assert zin != zout  # alternates zoom-in / zoom-out by panel parity
    assert "1+0.04" in zin and "1.04-0.04" in zout


def test_atmosphere_selection():
    a = rm.pick_atmosphere("A dark alley in the rain at night")
    assert "rain" in a and "grain" in a
    b = rm.pick_atmosphere("A bright morning meadow")
    assert "rain" not in b and "grain" in b  # grain is the comic-print default


def test_dark_comic_is_default_style():
    # De-triggered painterly default (no "graphic novel/comic/illustration"
    # anywhere in the prompt chain — those words primed glyph artifacts).
    out = enhance_image_prompts(["a lone figure in a corridor"], "", TemplateLLM())
    low = out[0].lower()
    assert "painterly" in low and "ink" in low
    for trigger in ("graphic novel", "comic illustration", "no text", "watermark"):
        assert trigger not in low, (trigger, low)
    app_tsx = (ROOT / "apps/web/src/App.tsx").read_text()
    assert "Psychological mystery & dark sci-fi stories" in app_tsx  # wizard factory default niche
    assert "painterly dark story scene" in app_tsx  # wizard factory default style bible


def test_five_design_skins_and_midnight_default():
    css = (ROOT / "apps/web/src/styles.css").read_text()
    for skin in ("midnight", "minimalist", "modern", "tech", "hacker"):
        assert f'[data-theme="{skin}"]' in css, skin
    # structural differences beyond colors
    assert '[data-theme="hacker"] nav button .label::before' in css
    assert '[data-theme="tech"] nav button' in css
    assert '[data-theme="minimalist"] .card' in css
    assert "data-layout" not in css  # old layout axis deleted
    index_html = (ROOT / "apps/web/index.html").read_text()
    assert 'data-theme="midnight"' in index_html  # default skin


def test_four_surface_navigation():
    app_tsx = (ROOT / "apps/web/src/App.tsx").read_text()
    for label in ("Dashboard", "Create", "Library", "Settings"):
        assert f"label: '{label}'" in app_tsx
    # legacy views are no longer primary nav destinations
    assert "id: 'research'" not in app_tsx
    assert "id: 'analytics'" not in app_tsx
