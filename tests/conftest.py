import os
import tempfile

# Must be set before studio.server is imported (it opens its store at import).
os.environ.setdefault("STUDIO_DATA_DIR", tempfile.mkdtemp(prefix="studio-test-"))
os.environ.setdefault("STUDIO_TTS_PROVIDER", "mock")
os.environ.setdefault("STUDIO_LLM_PROVIDER", "template")  # hermetic: never auto-load MLX in unit tests
os.environ.setdefault("STUDIO_IMAGE_PROVIDER", "procedural")
os.environ.setdefault("STUDIO_VERIFY_STT", "off")
os.environ.setdefault("STUDIO_AUTO_INSTALL_MODELS", "0")
os.environ.setdefault("STUDIO_WORKERS", "0")  # hermetic: no subprocess workers in unit tests
