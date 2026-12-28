#!/bin/bash
# Double-click starter (macOS): opens the dashboard. If the background service is set up
# (tools/install_dashboard_service.sh), the server is already running; otherwise it starts
# here. Needs only python3, no extra packages.

cd "$(dirname "$0")/.." || exit 1

python3 tools/serve_dashboard.py || {
  echo
  echo "The dashboard could not be built. Read the message above."
  read -r -p "Press Enter to close."
  exit 1
}
