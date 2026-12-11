# Publishing & releases (maintenance)

YoVideo Maker is public at https://github.com/Maksemio/yovideo-maker (created 2026-12-11).

## Cutting a release

1. Update `CHANGELOG.md`: move Unreleased items into a new `## [X.Y.Z] — YYYY-MM-DD` section.
2. Bump versions in lockstep: `pyproject.toml`, `apps/web/package.json`, `studio/server.py` (FastAPI version).
3. Run the full suite: `uv run pytest -q` — must be green.
4. Tag and publish:
   ```bash
   git tag -a vX.Y.Z -m "YoVideo Maker vX.Y.Z"
   git push origin master vX.Y.Z
   gh release create vX.Y.Z --title "YoVideo Maker vX.Y.Z" --notes-file CHANGELOG.md
   ```
5. Watch CI (`gh run watch`) — macOS + Ubuntu must pass.

## Never commit

`data/` (videos, DB), model weights, `.env` files, OAuth tokens
(`.dev-tokens.json`), API keys, `node_modules/`, frontend `dist/` builds.
CI runs a strict secret scan over tracked files.

## Repo metadata

- **Description:** YoVideo Maker — free, local-first autonomous AI YouTube studio for Apple Silicon: research, script, dark-comic art, narration, editing & publishing — on your Mac, $0 mandatory cost.
- **Topics:** youtube, ai-video, automation, macos, apple-silicon, mlx, ffmpeg, open-source, content-creation
- **Social preview:** optional — upload a screenshot composite via repo Settings → General (API doesn't support it).
