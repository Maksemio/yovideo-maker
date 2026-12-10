#!/usr/bin/env bash
# Start YoVideo Maker. Friendly when it's already running (incl. Ctrl-Z suspended).
set -uo pipefail
cd "$(dirname "$0")"
URL="http://127.0.0.1:8765"

if curl -s --max-time 2 "$URL/api/health" >/dev/null 2>&1; then
  echo "YoVideo Maker is already running at $URL"
  command -v open >/dev/null 2>&1 && open "$URL"
  echo "To restart it:  ./stop.sh && ./start.sh"
  exit 0
fi

# port bound but not responding (e.g. suspended with Ctrl-Z): tell the user how to clear it
if (command -v lsof >/dev/null 2>&1 && lsof -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1) || (command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 8765 >/dev/null 2>&1); then
  echo "Port 8765 is busy but the app isn't responding (often a suspended Ctrl-Z server)."
  echo "Fix: run ./stop.sh first, then ./start.sh again."
  if command -v lsof >/dev/null 2>&1; then lsof -iTCP:8765 -sTCP:LISTEN || true; fi
  exit 1
fi

if [ ! -x .venv/bin/studio ]; then
  echo "Not installed yet. Run: ./install.sh"
  exit 1
fi

echo "YoVideo Maker starting at $URL"
echo "Stop with Ctrl-C here, or ./stop.sh from another terminal."
(command -v open >/dev/null 2>&1 && (sleep 2; open "$URL") >/dev/null 2>&1 &)
exec .venv/bin/studio serve
