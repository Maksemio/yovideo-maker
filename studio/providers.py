"""Provider layer. Every capability sits behind an interface so a model can
be swapped without touching the pipeline. Paid fallback is structurally
impossible under STRICT_FREE_MODE (enforced in `assert_free()`/router).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path


class ProviderUnavailable(RuntimeError):
    pass


class PaidModelBlocked(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Free-model guardrail
# --------------------------------------------------------------------------
def _price_is_zero(v) -> bool:
    try:
        return float(v) == 0.0
    except (TypeError, ValueError):
        return False


def is_free(pricing: dict | None) -> bool:
    """True only if we can *prove* prompt+completion cost is zero."""
    if not pricing:
        return False
    return _price_is_zero(pricing.get("prompt")) and _price_is_zero(pricing.get("completion"))


def assert_free(model_id: str, pricing: dict | None, strict: bool):
    if strict and not is_free(pricing):
        raise PaidModelBlocked(
            f"STRICT_FREE_MODE: refusing model '{model_id}' (pricing={pricing}). "
            "No paid fallback exists."
        )


# --------------------------------------------------------------------------
# LLM providers
# --------------------------------------------------------------------------
class TemplateLLM:
    """Deterministic zero-download script writer. Honest fallback: structured,
    topic-aware, but generic. Real quality comes from MLX/OpenRouter providers.
    It never invents statistics — claims are phrased as questions/structure."""

    id = "local-template-llm"

    def write_script(self, topic: str, niche: str, target_minutes: float, tone: str = "clear and engaging") -> dict:
        # ~150 wpm narration. Scenes of ~35-50 words => 8-20s scenes.
        total_words = int(150 * target_minutes)
        per_scene = 34  # template bodies average ~27-34 words; 42 underst delivered length
        n_scenes = max(3, min(120, round(total_words / per_scene)))
        sections = [
            ("The hook", f"{topic} — most people get this wrong, and by the end of this video you'll see exactly why it matters."),
            ("Why it matters", f"Let's start where it actually begins: what {topic} is, why anyone should care, and what changes when you understand it properly."),
            ("The core idea", f"At the centre of {topic} is a simple pattern. Once you can name the pattern, you start seeing it everywhere — and that's when things get interesting."),
            ("Going deeper", f"Now let's pressure-test that idea. The best way to understand {topic} is to look at where the simple version breaks down, and what the experts actually argue about."),
            ("A concrete example", f"Consider a concrete case. Walk through it step by step — setup, tension, turning point — and notice how each choice changes the outcome."),
            ("The common trap", f"Here's the mistake almost everyone makes with {topic}: they optimise the visible part and ignore the constraint that actually decides the result."),
            ("Putting it together", f"So let's rebuild the whole picture from the pieces: {topic}, the core pattern, the exception, and the trap. That's the complete model."),
            ("The takeaway", f"If you remember one thing about {topic}, make it this: find the deciding constraint first, and the rest of the decisions get much easier."),
        ]
        scenes = []
        for i in range(n_scenes):
            sec_title, body = sections[min(i * len(sections) // max(n_scenes, 1), len(sections) - 1)] if i else sections[0]
            if i == 0:
                narration = body
            elif i == n_scenes - 1:
                narration = ("And that's the full picture. If this helped you see "
                             f"{topic} more clearly, stick around — there's much more to explore in {niche}. See you in the next one.")
            else:
                # rotate body sentences with connective tissue; no fabricated facts/numbers
                narration = body
            scenes.append({
                "index": i,
                "section": sec_title,
                "narration": narration,
                "visual_brief": f"Illustration for: {sec_title} — {topic}",
                "motion": "static",
            })
        return {"topic": topic, "niche": niche, "tone": tone, "scenes": scenes,
                "title": topic, "claims": [], "provider": self.id}


# --------------------------------------------------------------------------
# Shared scene-script generation (real LLMs write JSON; template is fallback)
# --------------------------------------------------------------------------
def script_prompt(topic: str, niche: str, target_minutes: float, context: str = "",
                  language: str = "English") -> str:
    n = max(4, min(120, round(175 * target_minutes / 42)))
    ctx = f"\nResearch context (use the angle and evidence; do not mention 'research'):\n{context}\n" if context else ""
    _fiction = any(k in (topic + " " + niche).lower() for k in
                   ("fiction", "story", "stories", "horror", "novel", "tale", "sci-fi", "science fiction", "mystery"))
    _structure = ("\n- STORY STRUCTURE (fiction): scene 0 cold-open hook (the mystery in one breath, no intro), "
                  "then escalating revelation beats, a midpoint twist, a climax revelation, and a final scene "
                  "that lands the ending AND invites viewers to subscribe for the next story. "
                  "Section titles must be distinct chapter names — never repeat a title pattern.\n"
                  "- RETENTION: no greetings or slow introductions. Every ~2 scenes must add a new discovery, "
                  "revelation or complication that deepens the central mystery. Believable crew: distinct "
                  "personalities who disagree, make mistakes and react naturally. The ending must explain the "
                  "clues — no random twists, no unexplained mysteries.\n"
                  if _fiction else
                  "\n- Clear structure: hook, setup, core content with rising stakes, payoff, memorable close.\n")
    return f"""You are a professional YouTube scriptwriter. Write a narration script for a video.
Topic: {topic}
Channel niche: {niche}
Write the narration in {language}.
Target length: about {target_minutes} minutes (~{n} scenes, 35-50 words of narration per scene).
{ctx}
Rules:{_structure}- Compelling opening hook in scene 0. Clear structure, natural spoken language, no filler intros.
- NEVER invent statistics, dates, quotations or named studies. If you state a fact, it must be common knowledge; otherwise phrase as explanation/question.
- Each scene needs: section (chapter title), narration (spoken text only), visual_brief (one concrete image description), motion (always "static" — movement comes from scene cuts, not camera zooms).
- Consistency: if a character or place recurs, describe them with IDENTICAL words every time (same age, hair, outfit, features). Keep compositions wide with breathing room; main subject in the upper two-thirds with the ground continuing to the bottom edge.
- visual_brief must never mention signs, screens, books, maps, documents, labels, logos or lettering — every surface is plain and unmarked.
- Also return "title": a compelling, specific YouTube title for THIS video (max 70 characters). For a fictional story, the story's own intriguing title (e.g. "The Whispering Signal from Europa") — never a meta label like "Deep dive: ...". For non-fiction, a clear benefit-driven title.
- Return ONLY a JSON object: {{"title": "...", "scenes": [{{"index":0,"section":"...","narration":"...","visual_brief":"...","motion":"static"}}], "claims": ["any factual claim made, verbatim"]}}
No markdown fences, no commentary."""


def _regex_extract_scenes(text: str) -> list[dict]:
    """Last-resort scene extraction from malformed LLM JSON: pair each
    narration string with the following visual_brief. Internal unescaped
    quotes survive because we anchor on the visual_brief key."""
    import re as _re
    scenes = []
    for m in _re.finditer(r'"narration"\s*:\s*"', text):
        rest = text[m.end():]
        vb = _re.search(r'"\s*,\s*"visual_brief"\s*:\s*"', rest)
        if not vb:
            continue
        narration = rest[:vb.start()].strip().replace('\\"', '"').replace("\\n", " ")
        rest2 = rest[vb.end():]
        endm = _re.search(r'"\s*,\s*"(motion|index)"', rest2) or _re.search(r'"\s*[,}]', rest2)
        brief = (rest2[:endm.start()] if endm else rest2[:200]).strip().replace('\\"', '"')
        sec_m = _re.search(r'"section"\s*:\s*"([^"]{0,80})"', text[max(0, m.start() - 240):m.start()])
        scenes.append({"index": len(scenes),
                       "section": sec_m.group(1) if sec_m else "Chapter",
                       "narration": narration, "visual_brief": brief, "motion": "static"})
    return scenes


def parse_script_json(text: str, topic: str, niche: str, provider_id: str) -> dict:
    """Robustly extract the scenes JSON from LLM output; validate shape."""
    import re as _re
    text = _re.sub(r"<think>.*?</think>", "", text, flags=_re.S)  # Qwen3 thinking-mode leakage
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ProviderUnavailable(f"{provider_id}: no JSON object in output")
    try:
        data = json.loads(cleaned[start:end + 1])
    except Exception:
        # Tolerant repair: LLMs often emit unescaped quotes inside narration
        # strings (strict json.loads dies; the scenes are still usable).
        # Extract narration/visual_brief pairs by regex instead.
        _rx = _regex_extract_scenes(cleaned)
        if len(_rx) >= 2:
            _tm = _re.search(r'"title"\s*:\s*"([^"]{1,100})"', cleaned)
            return {"topic": topic, "niche": niche, "tone": "model-written",
                    "title": (_tm.group(1).strip() if _tm else topic),
                    "scenes": _rx, "claims": [], "provider": provider_id,
                    "parse_repaired": True}
        raise
    scenes_in = data.get("scenes") or []
    scenes = []
    for i, sc in enumerate(scenes_in):
        narration = str(sc.get("narration", "")).strip()
        if not narration:
            continue
        scenes.append({
            "index": i,
            "section": str(sc.get("section") or "Chapter"),
            "narration": narration,
            "visual_brief": str(sc.get("visual_brief") or f"Illustration: {topic}"),
            "motion": "static",
        })
    if len(scenes) < 2:
        raise ProviderUnavailable(f"{provider_id}: only {len(scenes)} usable scenes parsed")
    for i, sc in enumerate(scenes):
        sc["index"] = i
    _title = " ".join(str(data.get("title") or "").split()).strip(" \"\'“”")[:100]
    return {"topic": topic, "niche": niche, "tone": "model-written",
            "title": _title or topic,
            "scenes": scenes, "claims": [str(c) for c in (data.get("claims") or [])],
            "provider": provider_id}


class OpenRouterProvider:
    """Free-models-only remote LLM. Catalogue fetched live (never hardcoded)."""

    id = "openrouter-free-dynamic"
    API = "https://openrouter.ai/api/v1/models"

    def __init__(self, api_key: str | None = None, strict_free: bool = True, timeout: float = 20.0,
                 model_preference: str | None = None, store=None):
        self.api_key = api_key or ""
        if not self.api_key and store is not None:
            try:
                from .publishing import load_token
                self.api_key = load_token(store, "openrouter-api-key") or ""
            except Exception:
                pass
        if not self.api_key:
            self.api_key = os.environ.get("STUDIO_OPENROUTER_KEY", "")
        self.strict_free = strict_free
        self.timeout = timeout
        self.model_preference = model_preference
        self.last_models: list[dict] = []

    def fetch_free_models(self) -> list[dict]:
        import httpx
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        with httpx.Client(timeout=self.timeout, headers=headers) as c:
            r = c.get(self.API)
            r.raise_for_status()
            data = r.json()
        models = data.get("data", [])
        free = []
        for m in models:
            pricing = m.get("pricing") or {}
            if self.strict_free and not is_free(pricing):
                continue
            free.append({"id": m.get("id"), "pricing": pricing,
                         "context_length": m.get("context_length"),
                         "name": m.get("name")})
        self.last_models = free
        return free

    def complete(self, model_id: str, messages: list[dict], pricing: dict | None = None,
                 max_tokens: int = 4096) -> str:
        # With no pricing proof under strict mode, refuse: unknown price == not free.
        assert_free(model_id, pricing, self.strict_free)
        if not self.api_key:
            raise ProviderUnavailable("OpenRouter key not set (connect it in Settings).")
        import httpx
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        with httpx.Client(timeout=300, headers=headers) as c:
            r = c.post("https://openrouter.ai/api/v1/chat/completions",
                       json={"model": model_id, "messages": messages, "max_tokens": max_tokens}, headers=headers)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]

    def pick_free_text_model(self) -> dict:
        cands = [m for m in self.fetch_free_models()
                 if (m.get("context_length") or 0) >= 32768 and m["id"] and ":free" in m["id"]]
        if not cands:
            raise ProviderUnavailable("No provably-free OpenRouter text model available right now.")
        if self.model_preference:
            for m in cands:
                if m["id"] == self.model_preference:
                    return m
        # Prefer general chat models over decider/rerank specialized ones;
        # among those, Gemma-class models first (Brain Boost quality bar),
        # then largest context.
        skip = ("decider", "rerank", "embed", "toolcall", "span-")
        cands.sort(key=lambda m: (any(sk in m["id"] for sk in skip),
                                  "gemma" not in m["id"].lower(),
                                  -(m.get("context_length") or 0)))
        return cands[0]

    def write_script(self, topic: str, niche: str, target_minutes: float, context: str = "", language: str = "English") -> dict:
        model = self.pick_free_text_model()
        text = self.complete(model["id"], [
            {"role": "system", "content": "You output only valid JSON."},
            {"role": "user", "content": script_prompt(topic, niche, target_minutes, context, language)},
        ], pricing=model["pricing"], max_tokens=int(min(16384, 340 * target_minutes + 1024)))
        script = parse_script_json(text, topic, niche, f"openrouter:{model['id']}")
        return script


class MLXLLMProvider:
    """Local Apple-Silicon LLM via mlx-lm. Model is loaded once and cached —
    reloading per call would dominate every production run."""
    id = "mlx-qwen3"

    def __init__(self, model_id: str | None = None):
        self.model_id = model_id or os.environ.get("STUDIO_LLM_MODEL_ID", "mlx-community/Qwen3-8B-4bit")
        self._model = None
        self._tokenizer = None

    def unload(self):
        """Free the weights (LLM must not stay resident during the 16GB FLUX
        stage on a 32GB Mac — co-residency swaps/thrashes)."""
        self._model = None
        self._tokenizer = None
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:
            pass

    def _load(self):
        if self._model is None:
            try:
                from mlx_lm import load
            except ImportError as e:
                raise ProviderUnavailable(
                    "mlx-lm not installed. Run: uv sync --extra mlx"
                ) from e
            self._model, self._tokenizer = load(self.model_id)
        return self._model, self._tokenizer

    def generate_text(self, prompt: str, max_tokens: int = 2048) -> str:
        from mlx_lm import generate
        model, tokenizer = self._load()
        # Qwen3 chat template with thinking disabled when supported
        try:
            messages = [{"role": "user", "content": prompt}]
            try:
                text_prompt = tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
            except TypeError:
                text_prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        except Exception:
            text_prompt = prompt
        try:
            return generate(model, tokenizer, prompt=text_prompt, max_tokens=max_tokens, verbose=False)
        except Exception as e:
            if "memory" not in str(e).lower() and "metal" not in str(e).lower() and "command buffer" not in str(e).lower():
                raise
            # Metal OOM (e.g. a concurrent benchmark/download subprocess):
            # free everything, reload fresh, retry once.
            import gc as _gc
            self.unload()
            _gc.collect()
            model, tokenizer = self._load()
            return generate(model, tokenizer, prompt=text_prompt, max_tokens=max_tokens, verbose=False)

    def write_script(self, topic: str, niche: str, target_minutes: float, context: str = "", language: str = "English") -> dict:
        need = int(340 * target_minutes) + 1024  # narration+briefs+JSON at real token rates
        text = self.generate_text(script_prompt(topic, niche, target_minutes, context, language),
                                  max_tokens=max(2048, min(16384, need)))
        return parse_script_json(text, topic, niche, f"mlx:{self.model_id}")


# --------------------------------------------------------------------------
# Image providers
# --------------------------------------------------------------------------
def _seed(prompt: str) -> int:
    return int(hashlib.sha256(prompt.encode()).hexdigest()[:8], 16)


class ProceduralImageProvider:
    """Art-directed deterministic stills. Always works; used for tests/demos
    and as an offline fallback when no diffusion model is installed."""
    id = "procedural-pillow"

    def generate(self, prompt: str, out_path: Path, width: int = 1280, height: int = 720) -> Path:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
        rng = random.Random(_seed(prompt))
        # vertical gradient from palette seeded by prompt
        top = (rng.randint(15, 60), rng.randint(20, 70), rng.randint(60, 130))
        bottom = (rng.randint(90, 170), rng.randint(60, 130), rng.randint(30, 90))
        img = Image.new("RGB", (width, height))
        px = img.load()
        for y in range(height):
            t = y / max(height - 1, 1)
            c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            for x in range(0, width, 4):
                for dx in range(4):
                    if x + dx < width:
                        px[x + dx, y] = c
        draw = ImageDraw.Draw(img, "RGBA")
        # soft circles / horizon shapes
        for _ in range(26):
            r = rng.randint(20, 160)
            cx, cy = rng.randint(-50, width), rng.randint(-50, height)
            col = (rng.randint(180, 255), rng.randint(180, 255), rng.randint(200, 255), rng.randint(18, 60))
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
        draw.line([(0, int(height * 0.72)), (width, int(height * 0.62))], fill=(255, 255, 255, 70), width=3)
        # NO text of any kind is ever drawn into generated art (user rule:
        # images must be picture-only — shapes, light and texture only).
        img = img.filter(ImageFilter.GaussianBlur(radius=0.6))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "PNG")
        return out_path


def stable_seed(text: str) -> int:
    """Deterministic seed (sha256) — identical prompts reproduce identical
    images across runs/processes. Python's hash() is randomized per process."""
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


class DiffusersImageProvider:
    """FLUX.2-klein / SDXL via Diffusers on MPS. Gated: raises with install
    instructions until optional deps exist, and is only auto-selected after
    an on-device smoke test (see registry notes)."""
    id = "flux.2-klein-4b"

    def __init__(self, model_id: str | None = None):
        self.model_id = model_id or os.environ.get("STUDIO_IMAGE_MODEL", "black-forest-labs/FLUX.2-klein-4B")
        self.id = "dreamlike-photoreal-2.0" if "dreamlike" in self.model_id.lower() else "flux.2-klein-4b"
        self._pipe = None

    def unload(self):
        """Drop the diffusion pipeline + MPS cache (16GB) — stage-exclusive
        loading keeps total RSS inside a 32GB budget with <5GB swap."""
        self._pipe = None
        try:
            import torch
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception:
            pass
        try:
            import gc as _gc
            _gc.collect()
        except Exception:
            pass

    def _load_pipe(self):
        if self._pipe is not None:
            return self._pipe
        try:
            import torch
            import diffusers
        except ImportError as e:
            raise ProviderUnavailable(
                "diffusers/torch not installed. Run: uv sync --extra diffusers "
                "then smoke-test memory/speed on this Mac before enabling."
            ) from e
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        # Auto-dispatch by the repo's pipeline config class (Flux2KleinPipeline
        # for FLUX.2-klein, StableDiffusionPipeline for SD1.5 fine-tunes, ...).
        # Forcing one class here breaks every other model.
        pipe = diffusers.DiffusionPipeline.from_pretrained(self.model_id, torch_dtype=torch.float16)
        pipe = pipe.to(device)
        try:
            pipe.enable_attention_slicing()
        except Exception:
            pass
        try:
            pipe.enable_vae_slicing()
            pipe.enable_vae_tiling()
        except Exception:
            pass
        self._pipe = pipe
        self._device = device
        return pipe

    def generate(self, prompt: str, out_path: Path, width: int = 1024, height: int = 576,
                 seed: int | None = None, ref_image: Path | None = None) -> Path:
        import torch
        pipe = self._load_pipe()
        generator = torch.Generator(device=self._device).manual_seed(
            seed if seed is not None else stable_seed(prompt))
        if "klein" in self.model_id.lower() or "flux" in self.model_id.lower():
            # distilled FLUX.2-klein / FLUX-family: 4 steps, guidance 1.0 (per HF model card)
            steps, guidance = 4, 1.0
            extra: dict = {}
        elif "turbo" in self.model_id.lower() or "schnell" in self.model_id.lower():
            steps, guidance = 4, 1.0
            extra = {}
        else:  # classic SDXL/SD1.5 fine-tunes
            steps, guidance = 16, 7.0
            width, height = 1024, 576
            extra = {"negative_prompt": ("photorealistic, 3d render, cgi, blurry, deformed, "
                                         "extra limbs, watermark, text, letters, logo, low quality")}
        kwargs = dict(prompt=prompt, width=width, height=height, num_inference_steps=steps,
                      guidance_scale=guidance, generator=generator, **extra)
        if ref_image is not None:
            # Flux2KleinPipeline edit mode: conditioning on an approved
            # character sheet is the strongest face-consistency lever.
            try:
                from PIL import Image as _PILImage
                kwargs["image"] = _PILImage.open(ref_image).convert("RGB")
            except Exception:
                pass
        try:
            image = pipe(**kwargs).images[0]
        except TypeError:
            kwargs.pop("guidance_scale", None); kwargs.pop("negative_prompt", None); kwargs.pop("image", None)
            image = pipe(**kwargs).images[0]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(out_path)
        return out_path


# --------------------------------------------------------------------------
# TTS providers
# --------------------------------------------------------------------------
def estimate_duration_sec(text: str, wpm: float = 150.0) -> float:
    words = max(1, len(text.split()))
    return round(words / wpm * 60.0, 2)


class MockTTSProvider:
    """Soft-tone timing track (audible, so silence-QC can distinguish it from
    real narration only via the provider label). For tests/previews — the
    pipeline marks mock-voiced videos not-publish-ready."""
    id = "mock-tone-tts"

    def synthesize(self, text: str, out_path: Path) -> dict:
        import math
        sr = 16000
        dur = estimate_duration_sec(text)
        n = int(sr * dur)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            frames = bytearray()
            for i in range(n):
                env = min(1.0, i / 800) * min(1.0, (n - i) / 800)
                v = int(math.sin(2 * math.pi * 220 * i / sr) * 0.03 * env * 32767)
                frames += v.to_bytes(2, "little", signed=True)
            wf.writeframes(bytes(frames))
        return {"duration_sec": dur, "provider": self.id, "note": "tone timing track — do not publish"}


class MacSayTTSProvider:
    """Real narration with the built-in macOS voice. Zero install."""
    id = "macos-say"

    def __init__(self, voice: str = "Samantha", rate_wpm: int = 175):
        self.voice = voice
        self.rate_wpm = rate_wpm

    def synthesize(self, text: str, out_path: Path) -> dict:
        say = shutil.which("say")
        if not say:
            raise ProviderUnavailable("macOS 'say' not available on this platform.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        aiff = out_path.with_suffix(".aiff")
        subprocess.run([say, "-v", self.voice, "-r", str(self.rate_wpm), "-o", str(aiff), text],
                       check=True, capture_output=True, timeout=180)
        # convert to wav via ffmpeg if present, else leave aiff (ffmpeg/pipeline can read it)
        wav = out_path
        ff = shutil.which("ffmpeg")
        if ff:
            subprocess.run([ff, "-y", "-v", "error", "-i", str(aiff), str(wav)],
                           check=True, capture_output=True, timeout=120)
            aiff.unlink(missing_ok=True)
        else:
            wav = aiff
        dur = _probe_duration(wav) or estimate_duration_sec(text, self.rate_wpm)
        return {"duration_sec": dur, "provider": self.id, "path": str(wav)}


def _probe_duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except Exception:
        return None


def list_kokoro_voices() -> list[dict]:
    """Enumerate the installed Kokoro catalog (voice .pt files in the package),
    falling back to the known catalog. Grouped by language/gender for pickers."""
    names: list[str] = []
    try:
        import kokoro as _k
        pkg = Path(_k.__file__).resolve().parent
        names = sorted(p.stem for p in pkg.rglob("*.pt"))
    except Exception:
        names = []
    if not names:
        names = ["af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole",
                 "af_nova", "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir",
                 "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma",
                 "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
                 "ef_dora", "em_alex", "em_santa", "ff_siwis", "hf_alpha", "hf_beta", "hm_omega", "hm_riley",
                 "if_sara", "im_nicola", "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo",
                 "pf_dora", "pm_alex", "pm_santa", "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi",
                 "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang"]
    lang_names = {"a": "American", "b": "British", "e": "Spanish", "f": "French", "h": "Hindi",
                  "i": "Italian", "j": "Japanese", "p": "Portuguese", "z": "Mandarin"}
    out = []
    for n in names:
        lang = n[0] if n else "a"
        gender = "female" if len(n) > 1 and n[1] == "f" else ("male" if len(n) > 1 and n[1] == "m" else "?")
        out.append({"id": f"kokoro:{n}", "name": n, "provider": "kokoro",
                    "language": lang_names.get(lang, lang), "gender": gender})
    return out


class KokoroTTSProvider:
    """Quality local TTS (Apache-2.0, 82M params). Gated on optional install.
    lang_code derives from the voice prefix when not given explicitly
    (a=US, b=British, e=Spanish, f=French, h=Hindi, i=Italian, j=Japanese,
    p=Portuguese, z=Mandarin) — British voices finally load the right G2P."""
    id = "kokoro-82m"

    def __init__(self, voice: str = "af_heart", lang_code: str | None = None, speed: float = 1.0):
        self.voice = voice
        self.lang_code = lang_code or (voice[0] if voice and voice[0].lower() in "abefhijpz" else "a")
        self.speed = speed
        self._pipe = None

    def unload(self):
        self._pipe = None
        try:
            import gc as _gc
            _gc.collect()
        except Exception:
            pass

    def synthesize(self, text: str, out_path: Path) -> dict:
        try:
            import soundfile as sf
            from kokoro import KPipeline
        except ImportError as e:
            raise ProviderUnavailable(
                "kokoro not installed. Run: uv sync --extra kokoro "
                "and install espeak-ng (brew install espeak-ng)."
            ) from e
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        if self._pipe is None:
            # kokoro defaults to CUDA-else-CPU: force MPS on Apple Silicon
            # (AudioLM device param exists in kokoro>=0.9; fall back gracefully).
            _dev = None
            try:
                import torch as _t
                if getattr(_t.backends, "mps", None) is not None and _t.backends.mps.is_available():
                    _dev = "mps"
            except Exception:
                _dev = None
            try:
                self._pipe = KPipeline(lang_code=self.lang_code, device=_dev) if _dev else KPipeline(lang_code=self.lang_code)
            except TypeError:
                self._pipe = KPipeline(lang_code=self.lang_code)
        pipe = self._pipe
        out_path.parent.mkdir(parents=True, exist_ok=True)
        chunks = []
        try:
            gen = pipe(text, voice=self.voice, speed=self.speed)
        except TypeError:
            gen = pipe(text, voice=self.voice)
        for _, _, audio in gen:
            chunks.append(audio)
        if not chunks:
            raise ProviderUnavailable("Kokoro produced no audio.")
        import numpy as np
        audio = np.concatenate(chunks)
        sf.write(str(out_path), audio, 24000)
        return {"duration_sec": _probe_duration(out_path) or estimate_duration_sec(text), "provider": self.id}


# --------------------------------------------------------------------------
# STT / subtitle alignment
# --------------------------------------------------------------------------
class ScriptAlignedSTT:
    """Known-text alignment: when narration was synthesized from the approved
    script, word timings are proportional. Replace with mlx-whisper to verify
    arbitrary audio (mispronunciation/missing-sentence detection)."""
    id = "script-aligned-stt"

    def align(self, text: str, duration_sec: float) -> list[dict]:
        words = text.split()
        if not words:
            return []
        per = duration_sec / len(words)
        return [{"word": w, "start": round(i * per, 3), "end": round((i + 1) * per, 3)}
                for i, w in enumerate(words)]


class KokoroWorkerProvider:
    """Kokoro TTS in its own killable subprocess (in-process Kokoro could
    hang a stage forever holding both scheduler locks)."""
    id = "kokoro-82m"

    def __init__(self, voice: str = "af_heart", lang_code: str | None = None, speed: float = 1.0):
        self.voice = voice
        self.lang_code = lang_code or (voice[0] if voice and voice[0].lower() in "abefhijpz" else "a")
        self.speed = speed

    def synthesize(self, text: str, out_path: Path) -> dict:
        return _get_worker("tts").request("synthesize", {"text": text, "out_path": str(out_path),
                                                        "voice": self.voice, "speed": self.speed,
                                                        "lang_code": self.lang_code}, timeout=300)

    def unload(self):
        kill_worker("tts")


class MLXWhisperSTT:
    id = "mlx-whisper"
    # mlx-whisper's default repo is whisper-TINY (fast but sloppy — false QC
    # flags on names/numbers). The registered large-v3-turbo is what we mean.
    MODEL_REPO = "mlx-community/whisper-large-v3-turbo"

    def transcribe(self, audio_path: Path) -> str:
        return self.transcribe_full(audio_path).get("text", "")

    def transcribe_full(self, audio_path: Path, **kwargs) -> dict:
        if _workers_enabled():
            # Whisper runs in the llm worker: killable on cancel/watchdog,
            # and its ~2GB never co-resides with anything else heavy.
            return _get_worker("llm").request("transcribe_full",
                                              {"audio_path": str(audio_path), "kwargs": kwargs}, timeout=1200)
        try:
            import mlx_whisper  # noqa
        except ImportError as e:
            raise ProviderUnavailable("mlx-whisper not installed (optional extra).") from e
        kwargs.setdefault("path_or_hf_repo", os.environ.get("STUDIO_WHISPER_MODEL", self.MODEL_REPO))
        return mlx_whisper.transcribe(str(audio_path), **kwargs)


# --------------------------------------------------------------------------
# Prompt-engineer role (WS2): expand storyboard briefs into diffusion prompts
# using the channel style bible. Uses the selected brain when one is live;
# falls back to a deterministic style suffix. Never raises.
# --------------------------------------------------------------------------
def canonical_style_text(style_bible: str) -> str:
    """Positive-only canonical style text. Drops exclusion clauses
    ('Never use anime…', 'Avoid …') — in a positive prompt those tokens
    ATTRACT the forbidden styles. Capped to ~32 words for prompt weight."""
    text = " ".join(str(style_bible or "").split())
    # De-trigger: words that prime text/watermark imitation in diffusion models
    # are rewritten to neutral painterly equivalents (existing channels fixed
    # automatically, no manual re-save needed).
    import re as _re_trig
    for _pat, _sub in ((r"graphic\s+novel", "painterly sequential"), (r"dark\s+comic", "dark painterly"),
                       (r"comic\s+illustration", "painting"), (r"\billustration\b", "painting"),
                       (r"\bcinematic\b", "wide-view"), (r"halftone\s+shading", "soft textured shading")):
        text = _re_trig.sub(_pat, _sub, text, flags=_re_trig.IGNORECASE)
    if not text:
        return ("painterly dark story scene, bold ink outlines, "
                "limited palette of deep blues and teals with warm amber accents, soft textured shading")
    clauses = []
    for part in text.replace(";", ".").split("."):
        kept = []
        excluding = False
        for seg in part.split(","):
            seg = seg.strip()
            low = seg.lower()
            if low.startswith(("never", "avoid", "no ", "not ", "don't", "do not")):
                excluding = True  # drop this and following list items in the clause
                continue
            if seg and not excluding:
                kept.append(seg)
        if kept:
            clauses.append(", ".join(kept))
    out = ", ".join(clauses) if clauses else text
    words = out.split()
    if len(words) > 32:
        out = " ".join(words[:32])
    return out


def extract_character_bible(scenes: list[dict], llm) -> list[dict]:
    """One LLM pass over the script -> [{name, descriptor}] with VERBATIM
    appearance descriptors. These exact strings are injected into every
    relevant image prompt (identity comes from identical text + locked
    seed + reference sheet, not from hoping the model paraphrases kindly).
    Never raises; [] on any failure."""
    if llm is None or isinstance(llm, TemplateLLM) or not scenes:
        return []
    joined = "\n".join(f"{i}: {s.get('narration', '')[:200]} | {s.get('visual_brief', '')[:120]}"
                       for i, s in enumerate(scenes[:60]))
    prompt = ("Extract the recurring characters from this narration. Return ONLY a JSON list: "
              '[{"name": "short name", "descriptor": "exact appearance in <=25 words: age, hair, outfit, distinguishing features"}]. '
              "Only characters appearing in 3+ scenes. If none, return [].\n" + joined)
    try:
        if hasattr(llm, "generate_text"):
            out = llm.generate_text(prompt, max_tokens=1024)
        else:
            if not hasattr(llm, "_picked_model"):
                llm._picked_model = llm.pick_free_text_model()
            m = llm._picked_model
            out = llm.complete(m["id"], [{"role": "user", "content": prompt}], pricing=m["pricing"])
        import json as _json
        s0, e0 = out.find("["), out.rfind("]")
        data = _json.loads(out[s0:e0 + 1])
        bible = []
        _visual = ("hair", "wears", "wearing", "eyes", "skin", "tall", "short", "old", "young",
                   "beard", "uniform", "suit", "jacket", "dress", "armor", "helmet", "glasses",
                   "scar", "build", "face", "silver", "dark", "red", "blond", "bald")
        for item in data[:8]:
            name = " ".join(str(item.get("name", "")).split())[:40]
            desc = " ".join(str(item.get("descriptor", "")).split())[:220]
            if name and len(desc) >= 15 and any(v in desc.lower() for v in _visual):
                bible.append({"name": name, "descriptor": desc})
        return bible
    except Exception as e:
        import logging as _lg
        _lg.getLogger("yovideo.providers").warning(
            "character bible extraction failed (continuing without): %s", e)
        return []


def scene_seed(video_id: str, scene_index: int, matched_character: str | None, variation: int = 0) -> int:
    """Seed lock: same character in the same video shares a base seed
    (faces re-roll far less), varied deterministically per scene/variation.
    Replaces hash-of-full-prompt seeding."""
    base = stable_seed(f"{video_id}|{matched_character or 'scene'}")
    return (base + scene_index * 7919 + variation * 1000003) & 0x7FFFFFFF


_TEXTY_SUBS = [
    (r"\b\w*\s*screens?\s+(showing|displaying|with)\b[^,.;]*", "glowing abstract light patterns, no markings"),
    (r"\b(screens?|monitors?|displays?|terminals?|consoles?|dashboards?|tablets?|laptops?|computers?|televisions?|tvs?|hud|heads-up displays?|interfaces?|holograms?|holographic \w+)\b", "glowing abstract light patterns, no markings"),
    (r"\b(clocks?|watches|watch faces?|dials?|gauges?|meters?|instruments?|timers?|chronometers?)\b", "abstract circular mechanism with glowing rings, no markings"),
    (r"\b(maps?|charts?|graphs?|diagrams?|blueprints?|documents?|papers?|pages?|books?|magazines?|scrolls?|manuscripts?|manuals?|newspapers?|calendars?)\b", "plain unmarked surfaces"),
    (r"\b(signage|signpost|placard|plaque|insignia|badges?|patches|decals?|stickers?|stamps?|seals?|name ?tags?|nameplates?)\b", "plain unmarked surfaces"),
    (r"\b(lettering|inscriptions?|engravings?|graffiti|calligraphy|handwriting|typography|wording|numerals|glyphs?|runes?|barcodes?|licen[cs]e plates?)\b", "abstract patterns"),
    (r"\b(signs?|posters?|billboards?|labels?|logos?|headlines?|banners?)\b", "plain unmarked surface"),
    (r"\b(text|writing|words|letters|numbers|digits)\b", "abstract patterns"),
    (r"\b(labeled|inscribed|printed|written)\b", "plain"),
]


def sanitize_brief(text: str) -> str:
    """Strip text-bearing nouns from image briefs (FLUX renders gibberish
    pseudo-text on screens/signs no matter the suffix): screens and signs
    become abstract glowing patterns / blank unmarked surfaces."""
    import re as _re
    out = str(text or "")
    for pat, sub in _TEXTY_SUBS:
        out = _re.sub(pat, sub, out, flags=_re.IGNORECASE)
    return out


def center_crop_image(image_path, target_w: int = 1024, target_h: int = 576) -> bool:
    """Center-crop an oversize generation to the working size — the cropped
    margins carry most edge/corner glyphs, so they never reach the upscale."""
    try:
        from PIL import Image
        img = Image.open(image_path).convert("RGB")
        w, h = img.size
        if w <= target_w or h <= target_h:
            return False
        x0 = (w - target_w) // 2
        y0 = (h - target_h) // 2
        img.crop((x0, y0, x0 + target_w, y0 + target_h)).save(image_path)
        return True
    except Exception:
        return False


def clean_panel_edges(image_path, strip_frac: float = 0.20) -> bool:
    """Deterministic glyph removal: overwrite the bottom strip (both bottom
    corners included) with a feathered vertical clone-stretch of the band
    above it. Prompts already mandate a clear bottom and burned captions
    cover the center — so no composition is lost, and no corner glyph can
    survive. Runs on the raw generation BEFORE upscale (ESRGAN would
    otherwise sharpen glyphs into crisp fake lettering)."""
    try:
        from PIL import Image, ImageFilter
        img = Image.open(image_path).convert("RGB")
        w, h = img.size
        strip = int(h * strip_frac)
        if strip < 8 or h - strip < 16:
            return False
        band_top = max(0, h - strip - int(h * 0.08))
        band = img.crop((0, band_top, w, h - strip)).resize((w, strip))
        band = band.filter(ImageFilter.GaussianBlur(radius=5))
        # feathered paste: alpha ramps 0->255 across the top 40% of the strip
        feather = int(strip * 0.5)
        alpha = Image.new("L", (w, strip), 255)
        px = alpha.load()
        for y in range(feather):
            a = int(255 * y / max(1, feather))
            for x in range(w):
                px[x, y] = a
        img.paste(band, (0, h - strip), alpha)
        img.save(image_path)
        return True
    except Exception:
        return False


def enhance_image_prompt(brief: str, style_bible: str, llm) -> tuple[str, str]:
    brief = sanitize_brief(brief)
    base_suffix = (", painterly dark story scene, bold ink outlines, "
                   "limited palette of deep blues and teals with warm amber accents, soft textured shading, "
                   "wide view with breathing room, every surface plain and unmarked, clean empty edges")
    if style_bible:
        base_suffix = f", {canonical_style_text(style_bible)}, every surface plain and unmarked, clean empty edges"
    if llm is None or isinstance(llm, TemplateLLM):
        return brief + base_suffix, "template-suffix"
    prompt = (f"You are a prompt engineer for an image model. Rewrite this scene brief as one vivid "
              f"diffusion prompt (<=60 words, concrete visual details, consistent style). "
              f"Style bible: {canonical_style_text(style_bible)}. "
              f"Brief: {brief}\nOutput only the prompt.")
    try:
        if hasattr(llm, "generate_text"):
            out = llm.generate_text(prompt, max_tokens=160)
            used = f"mlx:{llm.model_id}"
        else:  # OpenRouter
            if not hasattr(llm, "_picked_model"):
                llm._picked_model = llm.pick_free_text_model()
            m = llm._picked_model
            out = llm.complete(m["id"], [{"role": "user", "content": prompt}], pricing=m["pricing"])
            used = f"openrouter:{m['id']}"
        out = " ".join(str(out).split()).strip()
        if len(out) >= 20:
            return out[:400], used
    except Exception:
        pass
    return brief + base_suffix, "template-suffix (brain unavailable)"


def _enforce_prompt_identity(prompts: dict, canon_style: str, characters: list) -> dict:
    """Append the canonical style prefix to any prompt missing it, and the
    verbatim character descriptor to any prompt mentioning that character.
    Deterministic — no reliance on the LLM complying."""
    out = {}
    for idx, prompt in prompts.items():
        p = str(prompt)
        added = []
        key_words = [w for w in canon_style.replace(",", " ").split() if len(w) > 4][:4]
        if key_words and sum(1 for w in key_words if w.lower() in p.lower()) < 2:
            added.append(canon_style)
        for c in characters or []:
            name = str(c.get("name", "")).strip()
            desc = str(c.get("descriptor", "")).strip()
            if name and desc and name.split()[0].lower() in p.lower() and desc[:40].lower() not in p.lower():
                added.append(desc)
        p = sanitize_brief(p)
        _tail = ", every surface plain and unmarked, clean empty edges"
        _body = p.rstrip(", ")
        if added:
            _body = _body + ", " + ", ".join(added)
        _body = sanitize_brief(_body)  # descriptors/style may reintroduce texty nouns
        _body = _body[:max(200, 600 - len(_tail))]
        out[idx] = _body + _tail
    return out


_NAME_STOP = {"the", "a", "an", "of", "and", "in", "on", "to"}


def matched_characters(prompt: str, narration: str, characters: list) -> list[dict]:
    """All bible characters actually mentioned in this panel (full-name match;
    first-name match only when the first token is a real name, not a stopword
    like 'The' in 'The Machine' — the old first-token bug matched 'the'
    everywhere and poisoned seeds/refs)."""
    text = f"{prompt} {narration}".lower()
    out = []
    for c in characters or []:
        name = str(c.get("name", "")).strip().lower()
        if not name:
            continue
        if name in text:
            out.append(c)
            continue
        first = name.split()[0]
        if len(first) > 2 and first not in _NAME_STOP and first in text:
            out.append(c)
    return out


def matched_character(prompt: str, narration: str, characters: list) -> str | None:
    m = matched_characters(prompt, narration, characters)
    return str(m[0].get("name")) if m else None


def enhance_image_prompts(briefs: list[str], style_bible: str, llm, context: str = "", characters=None) -> dict[int, str]:
    """Batch prompt-engineering: ONE brain call for all scenes (was: one call
    + reload per scene). Returns {index: prompt}; missing -> template suffix.
    The style text is canonicalized (positive-only, capped) and ENFORCED on
    every output prompt; character descriptors from the bible are injected
    verbatim whenever the character is mentioned — this is what stops
    panel-to-panel face/style drift."""
    _canon = canonical_style_text(style_bible)
    suffix = f", {_canon}, every surface plain and unmarked, clean empty edges"
    briefs = [sanitize_brief(b) for b in briefs]
    fallback = {i: b + suffix for i, b in enumerate(briefs)}
    if llm is None or isinstance(llm, TemplateLLM) or not briefs:
        return fallback
    listing = "\n".join(f"{i}: {b}" for i, b in enumerate(briefs))
    prompt = (f"You are a prompt engineer for an image model. For each numbered scene brief, "
              f"write ONE vivid diffusion prompt (<=60 words, concrete details, consistent style). "
              f"Every surface is plain and unmarked; displays show only abstract glowing patterns. "
              f"Recurring characters/places MUST be described with identical wording in every prompt. "
              f"Wide compositions with breathing room; main subject in the upper two-thirds, ground and atmosphere continuing uninterrupted to the bottom edge. "
              + ("Characters (use these EXACT descriptors verbatim whenever they appear):\n"
                 + "\n".join(f"- {c.get('name')}: {c.get('descriptor')}" for c in (characters or [])) + "\n" if characters else "")
              + f"Style bible: {_canon}."
              + (f"\nVideo context: {context}" if context else "") + f"\n{listing}\n"
              'Return ONLY a JSON object mapping index-as-string to prompt, e.g. {"0": "...", "1": "..."}.')
    try:
        if hasattr(llm, "generate_text"):
            out = llm.generate_text(prompt, max_tokens=min(8192, 220 * len(briefs) + 256))
        else:
            if not hasattr(llm, "_picked_model"):
                llm._picked_model = llm.pick_free_text_model()
            m = llm._picked_model
            out = llm.complete(m["id"], [{"role": "user", "content": prompt}], pricing=m["pricing"])
        import json as _json
        s, e = out.find("{"), out.rfind("}")
        data = _json.loads(out[s:e + 1])
        result = dict(fallback)
        for k, v in data.items():
            try:
                idx = int(k)
                if 0 <= idx < len(briefs) and len(str(v)) >= 20:
                    result[idx] = str(v)[:400]
            except Exception:
                continue
        return _enforce_prompt_identity(result, _canon, characters or [])
    except Exception:
        return _enforce_prompt_identity(fallback, _canon, characters or [])


# --------------------------------------------------------------------------
# Upscalers (small-gen -> target resolution)
# --------------------------------------------------------------------------
class LanczosUpscaler:
    id = "lanczos-sharpened"

    def upscale(self, image_path: Path, target_w: int, target_h: int, out_path: Path) -> Path:
        from PIL import Image, ImageFilter
        img = Image.open(image_path).convert("RGB")
        if img.size != (target_w, target_h):
            img = img.resize((target_w, target_h), Image.LANCZOS)
            # mild unsharp: restores edge bite Lanczos + YouTube re-encode steal,
            # without the waxy face hallucination of photoreal ESRGAN on painterly art
            img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=65, threshold=3))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "PNG")
        return out_path


def _pil_image_size(p: Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(p) as im:
        return im.size


def preflight_esrgan_weights(timeout: float = 120.0) -> bool:
    """Download ESRGAN weights NOW (tmp + atomic rename + timeout), never
    mid-production. Returns True if weights are present afterwards."""
    weights = Path.home() / ".cache" / "studio" / "RealESRGAN_x4plus.pth"
    if weights.exists() and weights.stat().st_size > 10_000_000:
        return True
    try:
        import urllib.request
        weights.parent.mkdir(parents=True, exist_ok=True)
        tmp = weights.with_suffix(".pth.part")
        req = urllib.request.Request(
            "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth")
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        if tmp.stat().st_size > 10_000_000:
            tmp.replace(weights)
            return True
        tmp.unlink(missing_ok=True)
        return False
    except Exception:
        try:
            weights.with_suffix(".pth.part").unlink(missing_ok=True)
        except Exception:
            pass
        return False


class RealESRGANUpscaler:
    """AI 4x upscale. Requires the optional `realesrgan` stack; falls back to
    Lanczos (recorded in last_upscaler) when unavailable — never fails the video."""
    id = "realesrgan-x4plus"

    def __init__(self):
        self._up = None
        self.last_upscaler = self.id

    def upscale(self, image_path: Path, target_w: int, target_h: int, out_path: Path) -> Path:
        try:
            import torch
            # basicsr imports torchvision.transforms.functional_tensor (removed
            # in torchvision>=0.17); shim it to the modern functional module.
            try:
                import sys as _sys
                import torchvision.transforms.functional as _tf
                _sys.modules.setdefault("torchvision.transforms.functional_tensor", _tf)
            except Exception:
                pass
            from basicsr.archs.rrdbnet_arch import RRDBNet
            from realesrgan import RealESRGANer
        except Exception:
            self.last_upscaler = "lanczos-sharpened (ESRGAN unavailable)"
            return LanczosUpscaler().upscale(image_path, target_w, target_h, out_path)
        try:
            weights = Path.home() / ".cache" / "studio" / "RealESRGAN_x4plus.pth"
            if not weights.exists():
                import urllib.request
                weights.parent.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(
                    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth", weights)
            if self._up is None:
                device = "mps" if torch.backends.mps.is_available() else "cpu"
                model = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=4)
                self._up = RealESRGANer(scale=4, model_path=str(weights), model=model, tile=256,
                                        half=True, device=device)
            # RealESRGANer.enhance takes an np array (BGR), not a path
            import numpy as _np
            from PIL import Image as _PI
            _arr = _np.array(_PI.open(image_path).convert("RGB"))[:, :, ::-1]  # RGB->BGR
            _res = self._up.enhance(_arr, outscale=target_w / max(1, _pil_image_size(image_path)[0]))
            _out = _res[0] if isinstance(_res, tuple) else _res  # (BGR ndarray, path-str) per realesrgan API
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if hasattr(_out, "save"):
                _out.save(out_path)
            else:
                _PI.fromarray(_np.asarray(_out)[:, :, ::-1]).save(out_path)
            self.last_upscaler = self.id
            return out_path
        except Exception:
            self.last_upscaler = "lanczos-sharpened (ESRGAN failed)"
            return LanczosUpscaler().upscale(image_path, target_w, target_h, out_path)


class UpscaleWorkerProvider:
    """ESRGAN/Lanczos in its own killable subprocess (separate RAM budget
    from the resident FLUX pipeline)."""
    id = "upscale-worker"

    def upscale(self, in_path, target_w, target_h, out_path):
        _r = _get_worker("upscale").request("upscale", {"in_path": str(in_path), "target_w": target_w,
                                                        "target_h": target_h, "out_path": str(out_path)},
                                            timeout=600)
        if isinstance(_r, dict):
            self.last_upscaler = _r.get("upscaler", "unknown")
            return Path(_r.get("path", out_path))
        return Path(_r)

    def unload(self):
        kill_worker("upscale")


def get_upscaler() -> object:
    if _workers_enabled() and os.environ.get("STUDIO_UPSCALER", "auto") != "lanczos":
        return UpscaleWorkerProvider()
    mode = os.environ.get("STUDIO_UPSCALER", "auto")
    if mode == "realesrgan":
        return RealESRGANUpscaler()
    if mode == "lanczos":
        return LanczosUpscaler()
    # auto: Lanczos unless realesrgan importable (benchmark-gated in practice)
    if importlib.util.find_spec("realesrgan") is not None:
        return RealESRGANUpscaler()
    return LanczosUpscaler()
# store is supplied, else what's installed. Always ends at a working local
# provider; selection is recorded on assets/metadata, never silent.
# --------------------------------------------------------------------------
def _bench_ok(store, model_id: str) -> bool:
    if store is None:
        return False
    try:
        b = store.latest_benchmarks().get(model_id)
        return bool(b and b.get("ok"))
    except Exception:
        return False


def _installed(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


_DIFFUSERS_SINGLETON = None
_KOKORO_SINGLETON = None
_LLM_SINGLETONS: dict = {}


def _llm_cached(key: str, factory):
    if key not in _LLM_SINGLETONS:
        _LLM_SINGLETONS[key] = factory()
    return _LLM_SINGLETONS[key]


_RAM_CACHE: dict = {}


def _total_ram_gb_cached() -> float:
    if "gb" not in _RAM_CACHE:
        gb = 0.0
        try:
            import subprocess as _sp
            out = _sp.run(["/usr/sbin/sysctl" if os.path.exists("/usr/sbin/sysctl") else "sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=10).stdout.strip()
            gb = int(out) / (1024 ** 3)
        except Exception:
            gb = 0.0
        _RAM_CACHE["gb"] = gb
    return _RAM_CACHE["gb"]


def unload_llm_singletons() -> None:
    """Release every cached MLX LLM before the image stage (RAM budget)."""
    for inst in list(_LLM_SINGLETONS.values()):
        try:
            inst.unload()
        except Exception:
            pass


def unload_image_singleton() -> None:
    """Release the diffusion pipeline (FLUX ~16GB) — stage-exclusive loading."""
    global _DIFFUSERS_SINGLETON
    if _DIFFUSERS_SINGLETON is not None:
        try:
            _DIFFUSERS_SINGLETON.unload()
        except Exception:
            pass
        _DIFFUSERS_SINGLETON = None


def unload_tts_singletons() -> None:
    """Release Kokoro pipelines (brand-keyed cache + default singleton)."""
    global _KOKORO_SINGLETON
    for key in [k for k in _LLM_SINGLETONS if str(k).startswith("kokoro:")]:
        try:
            _LLM_SINGLETONS[key].unload()
        except Exception:
            pass
        _LLM_SINGLETONS.pop(key, None)
    if _KOKORO_SINGLETON is not None:
        try:
            _KOKORO_SINGLETON.unload()
        except Exception:
            pass
        _KOKORO_SINGLETON = None


def free_heavy_models(except_kind: str | None = None) -> None:
    """Stage-exclusive RAM budget: at most ONE heavy model resident at a time.
    except_kind: 'llm' | 'image' | 'tts' | None (free everything)."""
    if except_kind != "llm":
        unload_llm_singletons()
        kill_worker("llm")
    if except_kind != "image":
        unload_image_singleton()
        kill_worker("image")
    if except_kind not in ("image", "upscale"):
        kill_worker("upscale")
    if except_kind != "tts":
        unload_tts_singletons()
        kill_worker("tts")
    try:
        import mlx.core as _mx
        _mx.clear_cache()
    except Exception:
        pass


def get_image_provider(store=None) -> object:
    global _DIFFUSERS_SINGLETON
    mode = os.environ.get("STUDIO_IMAGE_PROVIDER", "auto")
    if mode == "diffusers" or (mode == "auto" and (_bench_ok(store, "flux.2-klein-4b") or _bench_ok(store, "dreamlike-photoreal-2.0"))):
        if _workers_enabled():
            if _bench_ok(store, "flux.2-klein-4b"):
                return _llm_cached("imgw:flux", lambda: ImageWorkerProvider("black-forest-labs/FLUX.2-klein-4B"))
            if _bench_ok(store, "dreamlike-photoreal-2.0"):
                return _llm_cached("imgw:dream", lambda: ImageWorkerProvider("dreamlike-art/dreamlike-photoreal-2.0"))
            return _llm_cached("imgw:env", lambda: ImageWorkerProvider())
        if _DIFFUSERS_SINGLETON is None:
            if _bench_ok(store, "flux.2-klein-4b"):
                _DIFFUSERS_SINGLETON = DiffusersImageProvider("black-forest-labs/FLUX.2-klein-4B")
            elif _bench_ok(store, "dreamlike-photoreal-2.0"):
                _DIFFUSERS_SINGLETON = DiffusersImageProvider("dreamlike-art/dreamlike-photoreal-2.0")
            else:
                _DIFFUSERS_SINGLETON = DiffusersImageProvider()
        return _DIFFUSERS_SINGLETON
    if mode == "procedural":
        return ProceduralImageProvider()
    return ProceduralImageProvider()


def get_tts_provider(store=None, brand: dict | None = None) -> object:
    """Brand voice actually wired: 'kokoro:<voice>' / 'say:<voice>' / plain
    kokoro-style code (contains '_') / plain macOS voice name. Rate from
    brand.voice_rate. Falls back to env/benchmark auto-selection."""
    global _KOKORO_SINGLETON
    brand = brand or {}
    voice = str(brand.get("voice") or "").strip()
    rate = int(brand.get("voice_rate") or 175)
    if voice.startswith("kokoro:"):
        v = voice.split(":", 1)[1]
        key = f"kokoro:{v}:{brand.get('voice_speed', 1.0)}"
        if key not in _LLM_SINGLETONS:
            _cls = KokoroWorkerProvider if _workers_enabled() else KokoroTTSProvider
            _LLM_SINGLETONS[key] = _cls(voice=v, speed=float(brand.get("voice_speed") or 1.0))
        return _LLM_SINGLETONS[key]
    if voice.startswith("say:"):
        return MacSayTTSProvider(voice=voice.split(":", 1)[1], rate_wpm=rate)
    if voice and "_" in voice and " " not in voice:
        key = f"kokoro:{voice}:{brand.get('voice_speed', 1.0)}"
        if key not in _LLM_SINGLETONS:
            _cls = KokoroWorkerProvider if _workers_enabled() else KokoroTTSProvider
            _LLM_SINGLETONS[key] = _cls(voice=voice, speed=float(brand.get("voice_speed") or 1.0))
        return _LLM_SINGLETONS[key]
    if voice and " " not in voice and voice[:1].isupper():
        return MacSayTTSProvider(voice=voice, rate_wpm=rate)
    mode = os.environ.get("STUDIO_TTS_PROVIDER", "auto")
    if mode == "kokoro" or (mode == "auto" and _bench_ok(store, "kokoro-82m")):
        if _workers_enabled():
            return _llm_cached("kokorow:auto", lambda: KokoroWorkerProvider())
        if _KOKORO_SINGLETON is None:
            _KOKORO_SINGLETON = KokoroTTSProvider()
        return _KOKORO_SINGLETON
    if mode == "mock":
        return MockTTSProvider()
    if mode == "say":
        return MacSayTTSProvider()
    if shutil.which("say"):
        return MacSayTTSProvider()
    return MockTTSProvider()


def _openrouter(store=None, strict_free: bool = True):
    pref = None
    if store is not None:
        try:
            pref = store.feature("OPENROUTER_MODEL", "") or None
        except Exception:
            pass
    return OpenRouterProvider(strict_free=strict_free, model_preference=pref, store=store)


def _or_connected(store=None) -> bool:
    if os.environ.get("STUDIO_OPENROUTER_KEY"):
        return True
    if store is not None:
        try:
            from .publishing import load_token
            return bool(load_token(store, "openrouter-api-key"))
        except Exception:
            return False
    return False


def clear_llm_cache() -> None:
    _LLM_SINGLETONS.clear()


# ---------------------------------------------------------- worker clients --
def _workers_enabled() -> bool:
    return os.environ.get("STUDIO_WORKERS", "1") != "0"


_WORKERS: dict = {}


class _WorkerClient:
    """One killable subprocess per heavy role (llm/image). Requests are
    serialized (one in-flight call per worker — generation is sequential
    by nature); kill() terminates the process so a blocked call returns
    immediately and the GPU goes idle in <5s."""

    def __init__(self, kind: str):
        self.kind = kind
        self.proc = None
        self._lock = threading.Lock()
        self._next_id = 0

    def _spawn(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        import subprocess as _sp
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        root = Path(__file__).resolve().parent.parent
        self.proc = _sp.Popen([sys.executable, "-m", "studio.workers", self.kind],
                              stdin=_sp.PIPE, stdout=_sp.PIPE, stderr=None,
                              text=True, bufsize=1, cwd=str(root), env=env)

    def request(self, method: str, params: dict, timeout: float | None = None):
        with self._lock:
            self._spawn()
            proc = self.proc  # local ref: kill() may null self.proc mid-request
            self._next_id += 1
            rid = self._next_id
            req = json.dumps({"id": rid, "method": method, "params": params}) + "\n"
            try:
                proc.stdin.write(req)
                proc.stdin.flush()
            except Exception as e:
                if self.proc is proc:
                    self.proc = None
                raise ProviderUnavailable(f"{self.kind} worker write failed (cancelled?): {e}")
            # poll for the response line; death of the process = cancellation
            import select as _sel
            fd = proc.stdout.fileno()
            buf = ""
            deadline = (time.time() + timeout) if timeout else None
            while True:
                if proc.poll() is not None:
                    if self.proc is proc:
                        self.proc = None
                    raise ProviderUnavailable(f"{self.kind} worker terminated (cancelled)")
                if deadline and time.time() > deadline:
                    self.kill()
                    raise ProviderUnavailable(f"{self.kind} worker timeout on {method} (killed)")
                r, _, _ = _sel.select([fd], [], [], 0.5)
                if r:
                    line = proc.stdout.readline()
                    if not line:
                        if self.proc is proc:
                            self.proc = None
                        raise ProviderUnavailable(f"{self.kind} worker closed (cancelled)")
                    buf += line
                    try:
                        resp = json.loads(buf)
                        break
                    except Exception:
                        continue
            if not resp.get("ok"):
                raise ProviderUnavailable(f"{self.kind} worker error: {resp.get('error')}")
            return resp.get("result")

    def kill(self):
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
            except Exception:
                pass


def _get_worker(kind: str) -> _WorkerClient:
    if kind not in _WORKERS:
        _WORKERS[kind] = _WorkerClient(kind)
    return _WORKERS[kind]


def kill_all_workers() -> None:
    """Instant-cancel hook: terminate every generation worker NOW."""
    for w in list(_WORKERS.values()):
        try:
            w.kill()
        except Exception:
            pass


def kill_worker(kind: str) -> None:
    w = _WORKERS.get(kind)
    if w:
        w.kill()


class LLMWorkerProvider:
    """Delegates LLM calls to the killable llm worker subprocess."""
    def __init__(self, provider_kind: str = "mlx", model_id: str | None = None, strict_free: bool = True, api_key: str | None = None):
        self.provider_kind = provider_kind
        self.model_id = model_id or "worker"
        self.id = f"worker-llm:{provider_kind}"
        self._strict_free = strict_free
        self._api_key = api_key
        self._spawn_key = None

    def _params(self):
        key = (self.provider_kind, self.model_id)
        respawn = self._spawn_key != key
        self._spawn_key = key
        return {"provider_kind": self.provider_kind, "model_id": self.model_id,
                "strict_free": self._strict_free, "api_key": self._api_key, "_respawn": respawn}

    def write_script(self, topic, niche, target_minutes, context="", language="English"):
        return _get_worker("llm").request("write_script", {**self._params(), "topic": topic, "niche": niche,
                                                           "target_minutes": target_minutes, "context": context,
                                                           "language": language}, timeout=900)

    def generate_text(self, prompt, max_tokens=2048):
        return _get_worker("llm").request("generate_text", {**self._params(), "prompt": prompt,
                                                           "max_tokens": max_tokens}, timeout=600)

    def unload(self):
        kill_worker("llm")


class ImageWorkerProvider:
    """Delegates FLUX generation + ESRGAN upscale to the image worker."""
    def __init__(self, model_id: str | None = None):
        self.model_id = model_id or os.environ.get("STUDIO_IMAGE_MODEL", "black-forest-labs/FLUX.2-klein-4B")
        self.id = "dreamlike-photoreal-2.0" if "dreamlike" in self.model_id.lower() else "flux.2-klein-4b"

    def generate(self, prompt, out_path, width=1024, height=576, seed=None, ref_image=None):
        _get_worker("image").request("generate", {"prompt": prompt, "model_id": self.model_id, "out_path": str(out_path),
                                                  "width": width, "height": height, "seed": seed,
                                                  "ref_image": str(ref_image) if ref_image else None}, timeout=600)
        return Path(out_path)

    def upscale(self, in_path, target_w, target_h, out_path):
        _r = _get_worker("image").request("upscale", {"in_path": str(in_path), "target_w": target_w,
                                                      "target_h": target_h, "out_path": str(out_path)}, timeout=600)
        if isinstance(_r, dict):
            self.last_upscaler = _r.get("upscaler", "unknown")
            return Path(_r.get("path", out_path))
        return Path(_r)

    def unload(self):
        kill_worker("image")


def get_llm_provider(strict_free: bool = True, store=None):
    """Singleton-cached: an MLX reload per call (the old per-scene bug) cost
    seconds + a catalogue fetch per scene. One instance per mode/model."""
    mode = os.environ.get("STUDIO_LLM_PROVIDER", "auto")
    if mode == "openrouter":
        if _workers_enabled():
            return _llm_cached(f"orw:{strict_free}", lambda: LLMWorkerProvider("openrouter", strict_free=strict_free, api_key=_openrouter(store, strict_free).api_key))
        return _llm_cached(f"or:{strict_free}", lambda: _openrouter(store, strict_free))
    if mode == "mlx":
        if _workers_enabled():
            return _llm_cached("mlx:envw", lambda: LLMWorkerProvider("mlx", os.environ.get("STUDIO_LLM_MODEL_ID")))
        return _llm_cached("mlx:env", lambda: MLXLLMProvider())
    if mode == "template":
        return _llm_cached("template", TemplateLLM)
    boost = "auto"
    if store is not None:
        try:
            boost = store.feature("BRAIN_BOOST", "auto")
        except Exception:
            pass
    have_key = _or_connected(store) and _installed("httpx")
    if boost == "cloud" and have_key:
        if _workers_enabled():
            return _llm_cached(f"orw:{strict_free}", lambda: LLMWorkerProvider("openrouter", strict_free=strict_free, api_key=_openrouter(store, strict_free).api_key))
        return _llm_cached(f"or:{strict_free}", lambda: _openrouter(store, strict_free))
    # Tier-aware local default: best benchmarked model that FITS this Mac's
    # RAM (order: 30B-A3B -> 14B -> 8B -> 4B). Benchmark-gated: a model is
    # only ever selected after it proved itself on THIS machine.
    _ram = _total_ram_gb_cached()
    from .tiers import MODELS_BY_ID as _MBI
    # Your stack: Gemma-4-12B universal default; Qwen3-30B-A3B on Studio (48GB+) only.
    _chain = ("mlx-qwen3-30b-a3b-4bit", "mlx-gemma-4-12b-4bit", "mlx-qwen3-14b-4bit", "mlx-qwen3-8b-4bit", "mlx-qwen3-4b-4bit") \
        if _ram >= 40 else ("mlx-gemma-4-12b-4bit", "mlx-qwen3-14b-4bit", "mlx-qwen3-8b-4bit", "mlx-qwen3-4b-4bit")
    for _mid in _chain:
        _spec = _MBI.get(_mid) or {}
        if _ram and _spec.get("min_ram_gb", 0) > _ram:
            continue
        if _bench_ok(store, _mid):
            if _workers_enabled():
                return _llm_cached(f"mlxw:{_mid}", lambda mid=_mid: LLMWorkerProvider("mlx", _MBI[mid]["hf_repo"]))
            return _llm_cached(f"mlx:{_mid}", lambda mid=_mid: MLXLLMProvider(_MBI[mid]["hf_repo"]))
    if boost != "local" and have_key:
        if _workers_enabled():
            return _llm_cached(f"orw:{strict_free}", lambda: LLMWorkerProvider("openrouter", strict_free=strict_free, api_key=_openrouter(store, strict_free).api_key))
        return _llm_cached(f"or:{strict_free}", lambda: _openrouter(store, strict_free))
    if _installed("mlx_lm"):
        return _llm_cached("mlx:env", lambda: MLXLLMProvider())
    return _llm_cached("template", TemplateLLM)
