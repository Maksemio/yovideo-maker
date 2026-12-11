#!/usr/bin/env bash
# YoVideo Maker — installer (macOS Apple Silicon primary, Linux supported).
#
#   ./install.sh              full install for this Mac's tier, then launch
#   ./install.sh --dry-run    preview the plan, change nothing
#   ./install.sh --no-models  skip model downloads (do them in the wizard)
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

# ---------- pretty output ----------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  B='\033[1m'; DIM='\033[2m'; GRN='\033[0;32m'; CYN='\033[0;36m'; RED='\033[0;31m'; RST='\033[0m'
else B=''; DIM=''; GRN=''; CYN=''; RED=''; RST=''; fi
STEP=0; TOTAL_STEPS=5; [ "$WITH_MODELS" = 1 ] && TOTAL_STEPS=6
T0=$(python3 -c 'import time; print(time.time())' 2>/dev/null || date +%s)
banner() {
  printf "\n${CYN}┌────────────────────────────────────────────────┐${RST}\n"
  printf "${CYN}│${RST}  ${B}🎬 YoVideo Maker — installer${RST}                    ${CYN}│${RST}\n"
  printf "${CYN}│${RST}  ${DIM}Free · local-first · autonomous AI YouTube studio${RST}  ${CYN}│${RST}\n"
  printf "${CYN}└────────────────────────────────────────────────┘${RST}\n"
}
step() { STEP=$((STEP+1)); printf "\n${B}[%d/%d] %s${RST}\n" "$STEP" "$TOTAL_STEPS" "$*"; }
die() { printf "\n${RED}✗ %s${RST}\n" "$*" >&2; echo "Fix the above and re-run ./install.sh — it's safe and resumes." >&2; exit 1; }
elapsed() { python3 -c "import time,sys; print(int(time.time()-float(sys.argv[1])))" "$T0" 2>/dev/null || echo 0; }

# run a long command with spinner + elapsed; log tail shown only on failure
run_spin() {
  local label="$1"; shift
  if [ "$DRY_RUN" = 1 ]; then echo "  ${DIM}[dry-run] $*${RST}"; return 0; fi
  local log; log=$(mktemp)
  ( eval "$*" ) >"$log" 2>&1 &
  local pid=$! start; start=$(python3 -c 'import time; print(time.time())')
  local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏') i=0
  while kill -0 "$pid" 2>/dev/null; do
    local now el=$(( $(python3 -c 'import time; print(int(time.time()))') - $(printf '%.0f' "$start") ))
    printf "\r  ${CYN}%s${RST} %s… %ss   " "${frames[$((i%10))]}" "$label" "$el"
    i=$((i+1)); sleep 0.4
  done
  wait "$pid"; local rc=$?
  local dur=$(( $(python3 -c 'import time; print(int(time.time()))') - $(printf '%.0f' "$start") ))
  printf "\r  ${GRN}✓${RST} %s (%ss)          \n" "$label" "$dur"
  if [ "$rc" != 0 ]; then echo "--- last log output ---"; tail -25 "$log"; rm -f "$log"; die "$label failed (exit $rc)."; fi
  rm -f "$log"
}

banner
OS="$(uname -s)"; ARCH="$(uname -m)"
step "Checking this machine"
echo "  OS=$OS  ARCH=$ARCH"
if [ "$OS" = "Darwin" ] && [ "$ARCH" != "arm64" ]; then
  die "YoVideo Maker needs Apple Silicon (M1 or newer) for its local AI models. This looks like an Intel Mac."
fi
if [ "$OS" = "Darwin" ]; then
  RAM_GB=$(sysctl -n hw.memsize | awk '{printf "%d", $1/1073741824}')
else
  RAM_GB=$(free -g 2>/dev/null | awk '/Mem:/{print $2}' || echo 16)
fi

# Tier plan from tiers.py (single source; works before venv exists)
PLAN_JSON=""
if [ -x .venv/bin/studio ]; then PLAN_JSON="$(.venv/bin/studio tiers-json 2>/dev/null || true)"; fi
if [ -z "$PLAN_JSON" ]; then
  PLAN_JSON="$(PYTHONPATH=. python3 -c 'import json,sys,subprocess; sys.path.insert(0,"."); from studio.tiers import tier_for_ram, tier_plan, TIERS
ram=16.0
try: ram=int(subprocess.run(["sysctl","-n","hw.memsize"],capture_output=True,text=True).stdout.strip())/2**30
except Exception: pass
print(json.dumps({"ram_gb":ram,"detected_tier":tier_for_ram(ram),"plans":[tier_plan(t) for t in TIERS]}))' 2>/dev/null || true)"
fi
TIER="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["detected_tier"])' 2>/dev/null || true)"
TOTAL_GB="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); print([p["total_gb"] for p in d["plans"] if p["tier"]==d["detected_tier"]][0])' 2>/dev/null || true)"
[ -n "$TIER" ] || die "Could not read the tier plan — make sure you're in the yovideo-maker folder."
echo "  RAM ≈ ${RAM_GB} GB → setup: ${B}${TIER}${RST} (models ≈ ${TOTAL_GB:-?} GB)"
if [ "$OS" = "Darwin" ]; then
  CHIP=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || true); [ -n "$CHIP" ] && echo "  Chip: $CHIP"
fi

step "System tools (uv, ffmpeg)"
command -v uv >/dev/null 2>&1 || run_spin "Installing uv (Python manager)" "curl -LsSf https://astral.sh/uv/install.sh | sh"
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 || [ "$DRY_RUN" = 1 ] || die "uv not found after install — open a new terminal and re-run."
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then run_spin "Installing ffmpeg + espeak-ng (Homebrew)" "brew install ffmpeg espeak-ng"
  else die "ffmpeg not found and Homebrew unavailable. Install Homebrew (https://brew.sh) or ffmpeg (https://ffmpeg.org/download.html), then re-run."; fi
fi
command -v espeak-ng >/dev/null 2>&1 || echo "  ${DIM}note: espeak-ng missing — voice quality reduced until: brew install espeak-ng${RST}"
echo "  ✓ tools ready"

step "Python environment (~2-4 GB, a few minutes)"
run_spin "Installing Python packages" "uv sync --extra dev --extra mlx --extra kokoro --extra diffusers --extra whisper"
[ "$DRY_RUN" = 1 ] || PLAN_JSON="$(.venv/bin/studio tiers-json 2>/dev/null || true)"

step "Frontend (React build)"
if command -v npm >/dev/null 2>&1; then
  run_spin "Building the web app" "npm install --prefix apps/web && npm run build --prefix apps/web"
else
  echo "  ${DIM}npm/Node not found — using the built-in fallback UI. Install Node.js for the full React UI.${RST}"
fi

# Launch the app NOW (if requested): models download afterwards, live in the wizard.
SERVER_UP=0
if [ "$LAUNCH" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  if curl -s --max-time 2 http://127.0.0.1:8765/api/health >/dev/null 2>&1; then
    SERVER_UP=1; echo "  ✓ app already running at http://127.0.0.1:8765"
  else
    nohup .venv/bin/studio serve > .yovideo-server.log 2>&1 < /dev/null &
    for _ in $(seq 1 30); do
      curl -s --max-time 2 http://127.0.0.1:8765/api/health >/dev/null 2>&1 && break
      sleep 1
    done
    if curl -s --max-time 2 http://127.0.0.1:8765/api/health >/dev/null 2>&1; then
      SERVER_UP=1
      echo "  ✓ app running at http://127.0.0.1:8765 — models now download in the background (watch the wizard)"
      command -v open >/dev/null 2>&1 && open http://127.0.0.1:8765 || true
    else
      echo "  ${DIM}server start is taking long — see .yovideo-server.log; models will download in-terminal${RST}"
    fi
  fi
fi

if [ "$WITH_MODELS" = 1 ]; then
  step "AI models for your Mac"
  if [ "$DRY_RUN" = 1 ]; then
    echo "  [dry-run] would download + benchmark the ${TIER} set (≈${TOTAL_GB} GB):"
    printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(f"   • {m[chr(105)+chr(100)]} (~{m[chr(115)+chr(105)+chr(122)+chr(101)+chr(95)+chr(103)+chr(98)]} GB)") for p in d["plans"] if p["tier"]==d["detected_tier"] for m in p["models"]]'
  else
    FREE_GB=$(df -g . | awk 'NR==2{print $4}')
    python3 -c "import sys; sys.exit(0 if float($FREE_GB) >= float(${TOTAL_GB:-0}) + 8 else 1)" 2>/dev/null \
      || die "Not enough free disk: need ~${TOTAL_GB} GB models + 8 GB headroom, have ${FREE_GB} GB. Free space or re-run with --no-models."
    printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(f"   • {m[chr(105)+chr(100)]} (~{m[chr(115)+chr(105)+chr(122)+chr(101)+chr(95)+chr(103)+chr(98)]} GB)") for p in d["plans"] if p["tier"]==d["detected_tier"] for m in p["models"]]'
    MODELS="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(m["id"] for p in d["plans"] if p["tier"]==d["detected_tier"] for m in p["models"]))')"
    if [ "$SERVER_UP" = 1 ]; then
      echo "  Downloading through the app (progress also visible in the wizard)…"
      IDS_JSON="$(printf '%s' "$PLAN_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps([m["id"] for p in d["plans"] if p["tier"]==d["detected_tier"] for m in p["models"]]))')"
      curl -s -X POST http://127.0.0.1:8765/api/downloads -H 'Content-Type: application/json' \
        -d "{\"model_ids\": $IDS_JSON}" > .yovideo-download-jobs.json || true
      python3 - <<'PYEOF'
import json, time, urllib.request
try:
    started = {j["id"]: j["model_id"] for j in json.load(open(".yovideo-download-jobs.json"))}
except Exception:
    started = {}
if not started:
    print("  (download request failed — falling back to terminal downloads)")
    raise SystemExit(2)
while True:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/api/downloads", timeout=10) as r:
            jobs = {j["id"]: j for j in json.load(r)}
    except Exception:
        time.sleep(5); continue
    lines, done = [], True
    for jid, mid in started.items():
        j = jobs.get(jid, {})
        st = j.get("status", "?")
        got = min(float(j.get('downloaded_gb', 0) or 0), float(j.get('size_gb', 0) or 0)) if j.get('size_gb') else float(j.get('downloaded_gb', 0) or 0)
        lines.append(f"{mid.split('-')[-1]}:{st} {got:.1f}/{j.get('size_gb', '?')}GB" + (f" ⚠" if j.get("error") else ""))
        if st not in ("done", "failed", "cancelled"):
            done = False
    # single updating line (was: full block every 5s = terminal spam)
    print("\r  ↓ " + " · ".join(lines) + "   ", end="", flush=True)
    if done:
        print()
        break
    time.sleep(5)
PYEOF
      DL_RC=$?
      [ "$DL_RC" = 2 ] && SERVER_UP=0
    fi
    if [ "$SERVER_UP" = 0 ]; then
      for m in $MODELS; do
        echo "  ↓ $m (resumable — safe to Ctrl-C and re-run)"
        .venv/bin/studio download-model "$m" || echo "  ${RED}⚠ $m incomplete — re-run installer or finish in the wizard.${RST}"
      done
    fi
  fi
fi

TOTAL_ELAPSED=$(elapsed)
printf "\n${GRN}┌────────────────────────────────────────────────┐${RST}\n"
printf "${GRN}│${RST}  ${B}✓ YoVideo Maker is installed${RST}                        ${GRN}│${RST}\n"
printf "${GRN}│${RST}  Setup: ${TIER} · Models: ${TOTAL_GB:-?} GB · Took ${TOTAL_ELAPSED}s        ${GRN}│${RST}\n"
printf "${GRN}└────────────────────────────────────────────────┘${RST}\n"
printf "  Start:  ${B}./start.sh${RST}   Stop: ./stop.sh   →   http://127.0.0.1:8765\n"
printf "  First run opens the Setup Wizard. Uninstall anytime: ./uninstall.sh\n"
if [ "$DRY_RUN" = 1 ]; then echo "  (dry-run: nothing was installed)"; fi
if [ "$LAUNCH" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  if [ "$SERVER_UP" = 1 ]; then
    echo "  App is running at http://127.0.0.1:8765 — installer done, server stays up."
    echo "  (Stop anytime with ./stop.sh · models keep downloading in the background if interrupted)"
  else
    echo "  Launching…"
    (sleep 2; command -v open >/dev/null 2>&1 && open http://127.0.0.1:8765 || true) &
    exec .venv/bin/studio serve
  fi
fi
