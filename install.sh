#!/usr/bin/env bash
# Autonomous YouTube Studio — one-command installer (macOS Apple Silicon primary,
# Linux supported). Idempotent: safe to re-run; downloads resume from cache.
#
#   ./install.sh              full install for this Mac's tier, then launch
#   ./install.sh --dry-run    print the plan, change nothing
#   ./install.sh --no-models  install code+deps only (download models in wizard)
set -uo pipefail
cd "$(dirname "$0")"

DRY_RUN=0; WITH_MODELS=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY_RUN=1 ;;
    --no-models) WITH_MODELS=0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
run() {
  if [ "$DRY_RUN" = 1 ]; then echo "  [dry-run] $*"; else eval "$*"; fi
}

say "Autonomous YouTube Studio — installer"
OS="$(uname -s)"; ARCH="$(uname -m)"
echo "OS=$OS ARCH=$ARCH"
if [ "$OS" = "Darwin" ]; then
  RAM_GB=$(sysctl -n hw.memsize | awk '{printf "%d", $1/1000000000}')
else
  RAM_GB=$(free -g 2>/dev/null | awk '/Mem:/{print $2}' || echo 16)
fi
if [ "$RAM_GB" -ge 32 ]; then TIER=studio; EXTRAS="dev mlx kokoro diffusers whisper"
elif [ "$RAM_GB" -ge 16 ]; then TIER=balanced; EXTRAS="dev mlx kokoro diffusers whisper"
else TIER=entry; EXTRAS="dev mlx kokoro diffusers"; fi
echo "RAM=${RAM_GB}GB -> tier=$TIER"

say "System tools"
command -v uv >/dev/null 2>&1 || run "curl -LsSf https://astral.sh/uv/install.sh | sh"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then run "brew install ffmpeg espeak-ng"
  else echo "WARNING: ffmpeg not found and Homebrew unavailable. Install ffmpeg (https://ffmpeg.org/download.html) then re-run."; fi
fi
command -v espeak-ng >/dev/null 2>&1 || echo "NOTE: espeak-ng missing (Kokoro voice) — brew install espeak-ng"

say "Python environment (extras: $EXTRAS)"
EXTRA_FLAGS=""; for e in $EXTRAS; do EXTRA_FLAGS="$EXTRA_FLAGS --extra $e"; done
run "uv sync $EXTRA_FLAGS"

say "Frontend (React build)"
if command -v npm >/dev/null 2>&1; then
  run "npm install --prefix apps/web && npm run build --prefix apps/web"
else
  echo "NOTE: npm not found — falling back to the built-in vanilla UI. Install Node.js for the React UI."
fi

if [ "$WITH_MODELS" = 1 ]; then
  say "Models for tier=$TIER (resumable; FLUX only on studio tier)"
  if [ "$DRY_RUN" = 1 ]; then
    echo "  [dry-run] .venv/bin/studio tiers"
  else
    .venv/bin/studio tiers || true
    case "$TIER" in
      entry)    MODELS="mlx-qwen3-4b-4bit kokoro-82m dreamlike-photoreal-2.0" ;;
      balanced) MODELS="mlx-qwen3-8b-4bit kokoro-82m mlx-whisper dreamlike-photoreal-2.0" ;;
      studio)   MODELS="mlx-qwen3-8b-4bit kokoro-82m mlx-whisper dreamlike-photoreal-2.0 flux.2-klein-4b" ;;
    esac
    for m in $MODELS; do
      echo "Downloading + benchmarking $m (safe to Ctrl-C; resume by re-running)…"
      .venv/bin/studio download-model "$m" || echo "WARNING: $m incomplete — re-run installer or use the wizard later."
    done
  fi
fi

say "Done"
echo "Start:  ./start.sh     (http://127.0.0.1:8765 — then complete the Setup Wizard)"
echo "Stop:   ./stop.sh"
if [ "$DRY_RUN" = 1 ]; then echo "(dry-run: nothing was installed)"; fi
