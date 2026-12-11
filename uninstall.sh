#!/usr/bin/env bash
# YoVideo Maker — uninstaller. Removes what the installer created.
#
#   ./uninstall.sh                 interactive (asks about your data + models)
#   ./uninstall.sh --yes           remove installs, KEEP your videos/channel + models
#   ./uninstall.sh --with-data     also delete your channel, videos and settings (data/)
#   ./uninstall.sh --with-models   also delete this project's downloaded AI models (~/.cache/huggingface)
#   ./uninstall.sh --yes --with-data --with-models   remove absolutely everything
#
# Safe defaults: your creations (data/) and other projects' model caches are
# KEPT unless you explicitly ask. Source code itself is never deleted —
# `rm -rf` this folder (or `git clone` again) whenever you want it gone.
set -uo pipefail
cd "$(dirname "$0")"

ASSUME_YES=0; WITH_DATA=0; WITH_MODELS=0
for a in "$@"; do
  case "$a" in
    --yes|-y) ASSUME_YES=1 ;;
    --with-data) WITH_DATA=1 ;;
    --with-models) WITH_MODELS=1 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

if [ -t 1 ]; then
  GREEN='\033[0;32m'; RED='\033[0;31m'; DIM='\033[2m'; BOLD='\033[1m'; RESET='\033[0m'
else GREEN=''; RED=''; DIM=''; BOLD=''; RESET=''; fi
say() { printf "\n${BOLD}==> %s${RESET}\n" "$*"; }
ask() { # ask "question" default(y/n)
  local q="$1" def="${2:-n}" ans=""
  if [ "$ASSUME_YES" = 1 ]; then [ "$def" = "y" ]; return; fi
  printf "%s [%s] " "$q" "$def"
  read -r ans || ans=""
  [ -z "$ans" ] && ans="$def"
  case "$ans" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}
human() { python3 -c "import sys; b=float(sys.argv[1]); print(f'{b/1e9:.1f} GB' if b>=1e9 else f'{b/1e6:.0f} MB')" "$1" 2>/dev/null || echo "$1 bytes"; }
dir_size() { du -sk "$1" 2>/dev/null | awk '{print $1*1024}'; }

printf "\n${BOLD}YoVideo Maker — uninstall${RESET}\n"
echo "This removes the installed environment. Your source code stays untouched."

say "Stopping the server"
./stop.sh >/dev/null 2>&1 || true
echo "  server stopped"

REMOVED=0
remove_path() {
  local p="$1" label="$2"
  if [ -e "$p" ]; then
    local sz; sz=$(dir_size "$p")
    rm -rf "$p" && echo "  removed $label ($(human ${sz:-0}))" && REMOVED=$((REMOVED + ${sz:-0}))
  fi
}

say "Removing installed environment"
remove_path ".venv" "Python environment (.venv)"
remove_path "apps/web/node_modules" "frontend dependencies"
remove_path "apps/web/dist" "frontend build"
remove_path "apps/web/tsconfig.tsbuildinfo" "build cache"
find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf .pytest_cache autonomous_youtube_studio.egg-info yovideo_maker.egg-info 2>/dev/null || true
echo "  caches cleaned"

if [ "$WITH_DATA" = 0 ]; then
  if [ -d data ] && ask "Also delete your videos, channel and settings (data/)? This cannot be undone." n; then WITH_DATA=1; fi
fi
if [ "$WITH_DATA" = 1 ]; then
  say "Removing your data"
  remove_path "data" "your videos/channel/settings (data/)"
  mkdir -p data/music 2>/dev/null || true
  echo "  (an empty data/ was recreated so a future install starts cleanly)"
else
  echo "  kept your data (data/) — videos, channel, settings"
fi

MODEL_REPOS="models--mlx-community--Qwen3-4B-4bit models--mlx-community--Qwen3-8B-4bit models--hexgrad--Kokoro-82M models--mlx-community--whisper-large-v3-turbo models--dreamlike-art--dreamlike-photoreal-2.0 models--black-forest-labs--FLUX.2-klein-4B"
if [ "$WITH_MODELS" = 0 ]; then
  HAVE_MODELS=0
  for r in $MODEL_REPOS; do [ -e "$HOME/.cache/huggingface/hub/$r" ] && HAVE_MODELS=1; done
  if [ "$HAVE_MODELS" = 1 ] && ask "Also delete this project's downloaded AI models from ~/.cache/huggingface? (Other projects' models are kept.)" n; then WITH_MODELS=1; fi
fi
if [ "$WITH_MODELS" = 1 ]; then
  say "Removing downloaded models"
  for r in $MODEL_REPOS; do remove_path "$HOME/.cache/huggingface/hub/$r" "$r"; done
else
  echo "  kept downloaded AI models in ~/.cache/huggingface (reinstall will reuse them)"
fi

printf "\n${GREEN}${BOLD}Done.${RESET} Freed ≈ $(human $REMOVED).\n"
echo "Source code remains in $(pwd) — delete the folder itself whenever you're ready."
echo "Reinstall anytime: ./install.sh"
if [ "$WITH_DATA" = 0 ]; then
  echo "Note: your data was kept, so the app will go straight to your Dashboard (setup already done)."
  echo "      To see the Setup Wizard again: Settings → Setup → Run setup wizard again — or reinstall with ./uninstall.sh --with-data for a fully fresh start."
fi
