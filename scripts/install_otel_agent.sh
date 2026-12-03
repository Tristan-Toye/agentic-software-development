#!/bin/bash
# Install, or remove, the LaunchAgent dev.tristan.asd-otel that keeps
# scripts/otel_receiver.py running (references/runner.md, "Telemetry").
# While it runs, the runner's sessions export their events to it; removing it
# turns the export off again.
#
# Usage:
#   install_otel_agent.sh [--port 4318] [--dry-run]
#   install_otel_agent.sh --uninstall
set -euo pipefail

LABEL=dev.tristan.asd-otel
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/asd-otel.log"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOMAIN="gui/$(id -u)"
PORT=4318
DRY=0
UNINSTALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:-}"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "$UNINSTALL" = 1 ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "removed $LABEL"
  exit 0
fi

case "$PORT" in ''|*[!0-9]*) echo "--port needs a number" >&2; exit 2 ;; esac
PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
  echo "python3 not found on PATH" >&2
  exit 1
fi

render() {
cat <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$REPO/scripts/otel_receiver.py</string>
    <string>serve</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ASD_OTEL_PORT</key>
    <string>$PORT</string>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
  <key>WorkingDirectory</key>
  <string>$REPO</string>
</dict>
</plist>
PLIST_EOF
}

if [ "$DRY" = 1 ]; then
  render
  exit 0
fi

mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
render > "$PLIST"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
cat <<DONE_EOF
installed $LABEL
check:  curl -s http://127.0.0.1:$PORT/health
log:    $LOG
files:  ~/.agentic/telemetry/<run key>.jsonl
DONE_EOF
if [ "$PORT" != 4318 ]; then
  echo "note:   the runner looks on port 4318 unless ASD_OTEL_PORT=$PORT is in its environment"
fi
