#!/bin/bash
# Sets up the dashboard as a background service (macOS LaunchAgent): starts at login without
# a terminal window, listens on 127.0.0.1:8765 only. After that a bookmark is enough:
# http://127.0.0.1:8765/Jobs.html
#
#   bash tools/install_dashboard_service.sh            set up / reload
#   bash tools/install_dashboard_service.sh --remove   remove the service

set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
LABEL="jobsearch.dashboard"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ "$(uname)" != "Darwin" ]; then
  echo "This needs macOS. Elsewhere start it yourself: python3 tools/serve_dashboard.py" >&2
  exit 1
fi
DOMAIN="gui/$(id -u)"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
if [ "${1:-}" = "--remove" ]; then
  rm -f "$PLIST"
  echo "Service removed."
  exit 0
fi

PY="$(command -v python3)"
mkdir -p "$HOME/Library/LaunchAgents" logs
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>$ROOT/tools/serve_dashboard.py</string><string>--no-open</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>StandardOutPath</key><string>$ROOT/logs/dashboard-server.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/dashboard-server.log</string>
</dict></plist>
PL
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "Service is running. Bookmark: http://127.0.0.1:8765/Jobs.html"
