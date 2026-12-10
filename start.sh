#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/studio ]; then
  echo "Run first: uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper"
  exit 1
fi
exec .venv/bin/studio serve
