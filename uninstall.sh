#!/usr/bin/env bash
# YoVideo Maker — uninstaller. Removes what the installer created.
#
#   ./uninstall.sh                 interactive menu (1 app only · 2 +my data · 3 everything)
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
human() { python3 -c "import sys; b=float(sys.argv[1]); print(f'{b/1e9:.1f} GB' if b>=1e9 else f'{b/1e6:.0f} MB')" "$1" 2>/dev/null || echo "$1 bytes"; }
dir_size() { du -sk "$1" 2>/dev/null | awk '{print $1*1024}'; }

printf "\n${BOLD}YoVideo Maker — uninstall${RESET}\n"
echo "This removes the installed environment. Your source code stays untouched."

# --- One clear choice (flags preset it; interactive menu otherwise) ---
MODEL_REPOS="mlx-community/Qwen3-4B-4bit mlx-community/Qwen3-8B-4bit hexgrad/Kokoro-82M mlx-community/whisper-large-v3-turbo dreamlike-art/dreamlike-photoreal-2.0 black-forest-labs/FLUX.2-klein-4B"
# HF cache uses a SHARED blob store: `du` on a repo dir only sees symlinks.
# Measure/delete via huggingface_hub scan_cache_dir (venv python if present).
hf_python() { if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3; fi; }
models_total_bytes() {
  "$(hf_python)" - "$MODEL_REPOS" <<'PYEOF' 2>/dev/null || echo 0
import sys
try:
    from huggingface_hub import scan_cache_dir
    want = set(sys.argv[1].split())
    total = sum(r.size_on_disk for r in scan_cache_dir().repos if r.repo_id in want)
    print(total)
except Exception:
    print(-1)
PYEOF
}
if [ "$ASSUME_YES" = 0 ] && [ "$WITH_DATA" = 0 ] && [ "$WITH_MODELS" = 0 ]; then
  DATA_SZ=0; [ -d data ] && DATA_SZ=$(dir_size data)
  MODELS_SZ=$(models_total_bytes)
  echo ""
  echo "What should be removed?"
  echo "  1) Just the app installs (.venv + frontend) — keep my videos/channel + AI models   [Enter]"
  echo "  2) App + my data ($(human ${DATA_SZ:-0})) — also delete channel/videos/settings, keep AI models"
  echo "  3) Everything ($( [ "$MODELS_SZ" -ge 0 ] 2>/dev/null && human $(( ${DATA_SZ:-0} + MODELS_SZ )) || echo 'size unknown, shared cache')) — app + my data + this project's AI models"
  while true; do
    printf "Choose 1 / 2 / 3 [1]: "
    read -r choice || choice=""
    case "$choice" in
      ""|1) break ;;
      2) WITH_DATA=1; break ;;
      3) WITH_DATA=1; WITH_MODELS=1; break ;;
      *) echo "Please type 1, 2 or 3 (or just press Enter for 1)." ;;
    esac
  done
fi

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

if [ "$WITH_DATA" = 1 ]; then
  say "Removing your data"
  remove_path "data" "your videos/channel/settings (data/)"
  mkdir -p data/music 2>/dev/null || true
  echo "  (an empty data/ was recreated so a future install starts cleanly)"
else
  echo "  kept your data (data/) — videos, channel, settings"
fi

if [ "$WITH_MODELS" = 1 ]; then
  say "Removing downloaded models"
  "$(hf_python)" - "$MODEL_REPOS" <<'PYEOF' 2>/dev/null || echo "  (could not use HF cache API — removing repo folders only; shared blobs may remain)"
from huggingface_hub import scan_cache_dir
import sys
want = [r for r in sys.argv[1].split()]
repos = [r.repo_id for r in scan_cache_dir().repos if r.repo_id in want]
if repos:
    strategy = scan_cache_dir().delete_repositories(repos)
    print(f"  removed {len(repos)} cached model(s), freed ≈ {strategy.expected_freed_size/1e9:.1f} GB")
else:
    print("  no cached models found for this project")
PYEOF
  REMOVED=$((REMOVED + ${MODELS_SZ:-0}))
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
