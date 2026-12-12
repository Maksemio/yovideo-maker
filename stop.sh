#!/usr/bin/env bash
# Stop YoVideo Maker — handles normal, background, AND Ctrl-Z-suspended servers.
set -uo pipefail
cd "$(dirname "$0")"

stopped=0
# 0) if running as the launchd background service, unload it first
#    (otherwise KeepAlive would instantly respawn the server)
if launchctl print "gui/$(id -u)/com.yovideo.studio" >/dev/null 2>&1; then
  echo "Unloading background service com.yovideo.studio …"
  launchctl bootout "gui/$(id -u)/com.yovideo.studio" 2>/dev/null || true
  stopped=1
  sleep 1
fi
# 1) wake any suspended (Ctrl-Z / SIGTSTP) instances so signals can land
pkill -CONT -f "studio serve" 2>/dev/null || true
pkill -CONT -f "studio.server" 2>/dev/null || true
# 2) graceful stop by pattern
if pkill -f "uvicorn.*8765" 2>/dev/null; then stopped=1; fi
pkill -TERM -f "studio serve" 2>/dev/null && stopped=1 || true
pkill -TERM -f "studio.server" 2>/dev/null && stopped=1 || true
sleep 1
# 3) anything still LISTENING on 8765 (suspended processes ignore TERM until continued) -> kill by pid
if command -v lsof >/dev/null 2>&1; then
  PIDS=$(lsof -tiTCP:8765 -sTCP:LISTEN 2>/dev/null || true)
  if [ -n "$PIDS" ]; then
    for pid in $PIDS; do kill -CONT "$pid" 2>/dev/null || true; kill -9 "$pid" 2>/dev/null || true; done
    stopped=1
  fi
fi
sleep 1
if curl -s --max-time 2 http://127.0.0.1:8765/api/health >/dev/null 2>&1; then
  echo "Still responding on 8765 — a server may be in another session. Check: lsof -iTCP:8765"
  exit 1
fi
echo "YoVideo Maker stopped."
