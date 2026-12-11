#!/usr/bin/env bash
# YoVideo Maker — one-command installer (macOS Apple Silicon primary, Linux supported).
# Idempotent and resumable: safe to re-run. Tier plan comes from studio/tiers.py
# (single source of truth) — never hardcoded here.
#
#   ./install.sh              full install for this Mac's tier, then launch
#   ./install.sh --dry-run    print the plan, change nothing
#   ./install.sh --no-models  install code+deps only (download models in wizard)
#   ./install.sh --no-launch  install, but don't start the server
set -uo pipefail
cd "$(dirname "$0")"

DRY_RUN=0; WITH_MODELS=1; LAUNCH=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY_RUN=1 ;;
    --no-models) WITH_MODELS=0 ;;
    --no-launch) LAUNCH=0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
run() { if [ "$DRY_RUN" = 1 ]; then echo "  [dry-run] $*"; else eval "$*"; fi; }
die() { echo "ERROR: $*" >&2; echo "Fix the above and re-run ./install.sh (it's safe and resumes)." >&2; exit 1; }

say "YoVideo Maker — installer"
OS="$(uname -s)"; ARCH="$(uname -m)"
echo "OS=$OS ARCH=$ARCH"
if [ "$OS" = "Darwin" ] && [ "$ARCH" != "arm64" ]; then
  echo "This system needs Apple Silicon (M1 or newer) for its local AI models. Intel Macs are not supported."
  exit 1
fi

say "System tools"
command -v uv >/dev/null 2>&1 || run "curl -LsSf https://astral.sh/uv/install.sh | sh"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 || [ "$DRY_RUN" = 1 ] || die "uv installer missing — install from https://docs.astral.sh/uv/"
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then run "brew install ffmpeg espeak-ng"
  else die "ffmpeg not found and Homebrew unavailable. Install Homebrew (https://brew.sh) or ffmpeg (https://ffmpeg.org/download.html), then re-run."
  fi
fi
command -v espeak-ng >/dev/null 2>&1 || echo "NOTE: espeak-ng missing — voice quality reduced. brew install espeak-ng"

say "Python environment"
# Tier comes from studio/tiers.py via the CLI (no hardcoded lists here)
PLAN_JSON=""
if [ -x .venv/bin/studio ]; then PLAN_JSON="$(.venv/bin/studio tiers-json 2>/dev/null || true)"; fi
# Fresh machines have no venv yet: read tiers.py directly with system python3
if [ -z "$PLAN_JSON" ] && command -v python3 >/dev/null 2>&1; then
  PLAN_JSON="$(PYTHONPATH=. python3 -c 'import json,sys; sys.path.insert(0,"."); from studio.tiers import tier_for_ram, tier_plan, TIERS; import platform; ram=16.0
try:
 import subprocess; ram=int(subprocess.run(["sysctl","-n","hw.memsize"],capture_output=True,text=True).stdout.strip())/2**30
except Exception: pass
print(json.dumps({"ram_gb":ram,"detected_tier":tier_for_ram(ram),"plans":[tier_plan(t) for t in TIERS]}))' 2>/dev/null || true)"
fi
EXTRA_FLAGS="--extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper"
echo "Extras: $EXTRA_FLAGS (tier-specific extras are a subset; installing all keeps later upgrades download-free)"
run "uv sync $EXTRA_FLAGS" || die "uv sync failed (see output above)."
[ "$DRY_RUN" = 1 ] || PLAN_JSON="$(.venv/bin/studio tiers-json 2>/dev/null || true)"
TIER="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["detected_tier"])' 2>/dev/null || true)"
[ -n "$TIER" ] || die "Could not read the tier plan from the app — run ./install.sh again after uv sync completes."
TOTAL_GB="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; print([p["total_gb"] for p in json.load(sys.stdin)["plans"] if p["tier"]=="'"$TIER"'"][0])' 2>/dev/null || echo '?')"
echo "Detected tier: $TIER (recommended models ≈ ${TOTAL_GB} GB)"

if [ "$WITH_MODELS" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  FREE_GB=$(df -g . | awk 'NR==2{print $4}')
  python3 -c "import sys; sys.exit(0 if float($FREE_GB) >= float(${TOTAL_GB:-0}) + 8 else 1)" 2>/dev/null || die "Not enough free disk: need ~${TOTAL_GB}GB models + 8GB headroom, have ${FREE_GB}GB. Free space or re-run with --no-models."
fi

say "Frontend (React build)"
if command -v npm >/dev/null 2>&1; then
  run "npm install --prefix apps/web && npm run build --prefix apps/web" || echo "WARNING: frontend build failed — vanilla fallback UI will be served."
else
  echo "NOTE: npm/Node not found — serving the built-in fallback UI. Install Node.js for the full React UI."
fi

if [ "$WITH_MODELS" = 1 ]; then
  say "Models for tier=$TIER (resumable, benchmarked after download)"
  if [ "$DRY_RUN" = 1 ]; then
    echo "  [dry-run] .venv/bin/studio tiers"
  else
    .venv/bin/studio tiers || true
    # model list straight from the tier plan JSON (single source of truth)
    MODELS="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys
p=json.load(sys.stdin); t=p["detected_tier"]
print(" ".join(m["id"] for pl in p["plans"] if pl["tier"]==t for m in pl["models"]))' 2>/dev/null)"
    for m in $MODELS; do
      echo "Downloading + benchmarking $m (Ctrl-C safe; re-running resumes)…"
      .venv/bin/studio download-model "$m" || echo "WARNING: $m incomplete — re-run installer or finish it in the wizard later."
    done
  fi
fi

say "Done"
echo "Start: ./start.sh   Stop: ./stop.sh   (http://127.0.0.1:8765 — then complete the Setup Wizard)"
if [ "$LAUNCH" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  echo "Launching…"
  (sleep 2; command -v open >/dev/null 2>&1 && open http://127.0.0.1:8765 || true) &
  exec .venv/bin/studio serve
fi
[ "$DRY_RUN" = 1 ] && echo "(dry-run: nothing was installed)"
