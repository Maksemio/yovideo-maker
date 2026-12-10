# Contributing

Welcome. This is a local-first, zero-mandatory-cost project — contributions
that add paid dependencies or mandatory cloud services will not be merged.

## Setup

```bash
uv sync --extra dev
uv run pytest -q
```

Python 3.12 (pinned in `.python-version`). Optional model extras:
`--extra mlx`, `--extra kokoro`, `--extra diffusers`, `--extra whisper`.

## Ground rules

1. **Providers are interfaces.** New models/TTS/engines/publishers go behind
   the provider layer (`studio/providers.py`, `studio/publishing.py`) with a
   registry entry incl. licence — never hardcode a model in the pipeline.
2. **Local-first.** Anything you add must degrade gracefully offline and with
   no API keys. Connections are accelerators, never requirements.
3. **Honest metrics.** Label data actual/public/imported/estimate/unknown.
   Never present estimates as facts.
4. **Tests with changes.** Unit tests for logic, contract tests for
   providers (mock servers/fixtures), no live-network tests in CI.
5. **No secrets, no weights, no `data/`** in git. CI scans for secrets.

## Licence

Code contributions are MIT (see `LICENSE`). Model weights/voices keep their
own licences — record them in `docs/MODEL_REGISTRY.md` when adding one.
