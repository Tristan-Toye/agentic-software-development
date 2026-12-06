#!/bin/bash
# Install, or remove, the service that keeps shared/questions/server.ts
# running (references/owner-questions.md): on macOS the LaunchAgent
# dev.tristan.asd-questions, on Linux the systemd user unit
# asd-questions.service.
#
# Usage:
#   install_questions_agent.sh [--slack-user U0123ABCD] [--dry-run]
#   install_questions_agent.sh --uninstall
#
# --slack-user is optional: without it the dashboard runs with Slack off.
set -euo pipefail

LABEL=dev.tristan.asd-questions
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/asd-questions.log"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOMAIN="gui/$(id -u)"
UNIT=asd-questions.service
UNIT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$UNIT"
OS="${ASD_SETUP_OS:-$(uname -s)}"
SLACK_USER=""
DRY=0
UNINSTALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --slack-user) SLACK_USER="${2:-}"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "$UNINSTALL" = 1 ] && [ "$OS" = Linux ]; then
  systemctl --user disable --now "$UNIT" 2>/dev/null || true
  rm -f "$UNIT_FILE"
  systemctl --user daemon-reload 2>/dev/null || true
  echo "removed $UNIT"
  exit 0
fi
if [ "$UNINSTALL" = 1 ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "removed $LABEL"
  exit 0
fi

case "$SLACK_USER" in *[!A-Za-z0-9]*) echo "--slack-user takes a Slack member ID (letters and digits)" >&2; exit 2 ;; esac
BUN="$(command -v bun || true)"
# The server shells out to git, gh and python3: put the directory of each, as found
# on this shell's PATH, ahead of the defaults (gh often lives in ~/.local/bin).
AGENT_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
for tool in python3 gh git bun; do
  d="$(dirname "$(command -v "$tool" 2>/dev/null || echo /usr/bin/x)")"
  case ":$AGENT_PATH:" in *":$d:"*) ;; *) AGENT_PATH="$d:$AGENT_PATH" ;; esac
done
if [ -z "$BUN" ]; then
  echo "bun not found on PATH" >&2
  exit 1
fi

render_unit() {
cat <<EOF
[Unit]
Description=agentic-software-development dashboard (shared/questions/server.ts)

[Service]
ExecStart=$BUN run $REPO/shared/questions/server.ts
WorkingDirectory=$REPO
Environment=PATH=$AGENT_PATH
Environment=ASD_SLACK_USER=$SLACK_USER
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF
}

if [ "$OS" = Linux ]; then
  if [ "$DRY" = 1 ]; then render_unit; exit 0; fi
  mkdir -p "$(dirname "$UNIT_FILE")"
  render_unit > "$UNIT_FILE"
  systemctl --user daemon-reload
  systemctl --user enable "$UNIT"
  systemctl --user restart "$UNIT"
  cat <<EOF
installed $UNIT
check:  systemctl --user status $UNIT
log:    journalctl --user -u $UNIT
page:   http://127.0.0.1:7317
EOF
  exit 0
fi

render() {
cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$BUN</string>
    <string>run</string>
    <string>$REPO/shared/questions/server.ts</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ASD_SLACK_USER</key>
    <string>$SLACK_USER</string>
    <key>PATH</key>
    <string>$AGENT_PATH</string>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
  <key>WorkingDirectory</key>
  <string>$REPO</string>
</dict>
</plist>
EOF
}

if [ "$DRY" = 1 ]; then
  render
  exit 0
fi

mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
render > "$PLIST"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
cat <<EOF
installed $LABEL
check:  launchctl print $DOMAIN/$LABEL | head
log:    $LOG
page:   http://127.0.0.1:7317
EOF
