#!/usr/bin/env bash
# YoVideo Maker background service (macOS launchd).
#
#   ./service.sh install    # start at login, keep alive, survive terminal close
#   ./service.sh status     # service state + scheduler heartbeat from /api/health
#   ./service.sh restart    # kickstart
#   ./service.sh uninstall  # stop and remove the LaunchAgent
#
# Schedules only fire while the server process is alive. With this service
# installed, the server starts at login and restarts itself if it exits, so
# "set a schedule and forget it" actually works.
set -uo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
LABEL="com.yovideo.studio"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST="$PLIST_DIR/$LABEL.plist"
URL="http://127.0.0.1:8765"
UID_LABEL="gui/$(id -u)/$LABEL"

cmd_status() {
  if launchctl print "$UID_LABEL" >/dev/null 2>&1; then
    echo "Service: INSTALLED and loaded ($LABEL)"
    launchctl print "$UID_LABEL" 2>/dev/null | grep -E "state =|pid =" | head -3 || true
  else
    echo "Service: not installed (run ./service.sh install)"
  fi
  if curl -s --max-time 3 "$URL/api/health" >/dev/null 2>&1; then
    echo "Server: responding at $URL"
    curl -s --max-time 3 "$URL/api/health" | .venv/bin/python -c "
import json, sys, time
h = json.load(sys.stdin); sch = h.get('scheduler') or {}
age = sch.get('tick_age_sec')
print(f\"Scheduler: thread_alive={sch.get('thread_alive')} last_tick={age}s ago ticks={sch.get('ticks')} note={sch.get('note') or '-'} error={sch.get('last_error') or '-'}\")
print(f\"Autopilot master switch: {'ON' if h.get('autopilot_enabled') else 'OFF'}\")"
  else
    echo "Server: not responding at $URL"
  fi
}

case "${1:-}" in
  install)
    [ -x .venv/bin/studio ] || { echo "Not installed yet. Run ./install.sh first."; exit 1; }
    mkdir -p "$PLIST_DIR"
    cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$ROOT/.venv/bin/studio</string>
    <string>serve</string>
  </array>
  <key>WorkingDirectory</key><string>$HOME</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>STUDIO_DATA_DIR</key><string>$ROOT/data</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/yovideo-studio.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/yovideo-studio.err.log</string>
</dict>
</plist>
PLIST
    launchctl bootout "$UID_LABEL" >/dev/null 2>&1 || true
    # free the port from any foreground instance (launchd will own it from now on)
    if lsof -tiTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
      echo "Stopping foreground instance on 8765 (service takes over)…"
      ./stop.sh >/dev/null 2>&1 || true
      sleep 1
    fi
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    launchctl enable "$UID_LABEL" >/dev/null 2>&1 || true
    echo "Installed. Waiting for server…"
    for i in $(seq 1 20); do
      curl -s --max-time 2 "$URL/api/health" >/dev/null 2>&1 && break
      sleep 1
    done
    cmd_status
    echo "Logs: ~/Library/Logs/yovideo-studio.log"
    ;;
  uninstall|remove)
    launchctl bootout "$UID_LABEL" >/dev/null 2>&1 || true
    rm -f "$PLIST"
    echo "Service uninstalled (LaunchAgent removed). Server stopped if it was service-run."
    ;;
  restart)
    launchctl kickstart -k "$UID_LABEL" 2>/dev/null || { echo "Service not loaded — run ./service.sh install"; exit 1; }
    sleep 2; cmd_status
    ;;
  status|"")
    cmd_status
    ;;
  *)
    echo "Usage: ./service.sh install|status|restart|uninstall"; exit 2 ;;
esac
