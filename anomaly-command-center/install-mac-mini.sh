#!/bin/bash
# Run once on the Mac mini: starts the command center at login and restarts it if it ever crashes.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PLIST="$HOME/Library/LaunchAgents/com.anomaly.commandcenter.plist"
chmod +x "$DIR/start.sh"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.anomaly.commandcenter</string>
  <key>ProgramArguments</key><array><string>$DIR/start.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$DIR/data/server.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/server.log</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Running. On this Mac: http://localhost:8000"
echo "From your laptop:     http://$(scutil --get LocalHostName).local:8000"
echo "Tip: System Settings > Energy > 'Prevent automatic sleeping' so it runs 24/7."
