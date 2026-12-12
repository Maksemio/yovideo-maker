#!/usr/bin/env bash
# Start YoVideo Maker. Friendly when it's already running (incl. Ctrl-Z suspended).
set -uo pipefail
cd "$(dirname "$0")"
URL="http://127.0.0.1:8765"

if curl -s --max-time 2 "$URL/api/health" >/dev/null 2>&1 || launchctl list 2>/dev/null | grep -q "com.yovideo.studio"; then
  echo "YoVideo Maker is already running at $URL (background service keeps schedules alive)"
  command -v open >/dev/null 2>&1 && open "$URL"
  echo "Service status: ./service.sh status · Restart: ./service.sh restart · Stop the service: ./stop.sh"
  exit 0
fi

# port bound but not responding (e.g. suspended with Ctrl-Z): offer to clear it
if (command -v lsof >/dev/null 2>&1 && lsof -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1) || (command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 8765 >/dev/null 2>&1); then
  echo "Port 8765 is busy but the app isn't responding (often a suspended Ctrl-Z server)."
  if command -v lsof >/dev/null 2>&1; then lsof -iTCP:8765 -sTCP:LISTEN || true; fi
  if [ -t 0 ] && [ -t 1 ]; then
    printf "Clear it and start fresh? [y/N] "
    read -r ans || ans=""
    case "$ans" in
      y|Y|yes|YES)
        echo "Clearing…"
        ./stop.sh || true
        ;;
      *) echo "Run ./stop.sh first, then ./start.sh again."; exit 1 ;;
    esac
  else
    echo "Fix: run ./stop.sh first, then ./start.sh again."
    exit 1
  fi
fi

if [ ! -x .venv/bin/studio ]; then
  echo "Not installed yet. Run: ./install.sh"
  exit 1
fi

echo "YoVideo Maker starting at $URL"
echo "Stop with Ctrl-C here, or ./stop.sh from another terminal."
(command -v open >/dev/null 2>&1 && (sleep 2; open "$URL") >/dev/null 2>&1 &)
exec .venv/bin/studio serve
