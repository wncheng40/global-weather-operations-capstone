#!/usr/bin/env bash
# Install (or reinstall) the hourly launchd agent for this project.
#
#   ./deploy/install.sh                 # hourly until the default cutoff
#   WEATHER_CUTOFF="2026-12-15 09:00" ./deploy/install.sh
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.weilin.weather"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOGS="$PROJECT_ROOT/legacy/logs"
PYTHON_BIN="$(command -v python3)"
CUTOFF="${WEATHER_CUTOFF:-2026-12-14 15:00}"

mkdir -p "$LOGS" "$(dirname "$PLIST")"
chmod +x "$PROJECT_ROOT/run_pipeline.sh"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$PROJECT_ROOT/run_pipeline.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$PROJECT_ROOT</string>
    <key>StartInterval</key>
    <integer>3600</integer>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$LOGS/weather.out.log</string>
    <key>StandardErrorPath</key>
    <string>$LOGS/weather.err.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$(dirname "$PYTHON_BIN"):/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
        <key>PYTHON_BIN</key>
        <string>$PYTHON_BIN</string>
        <key>WEATHER_CUTOFF</key>
        <string>$CUTOFF</string>
    </dict>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID" "$PLIST"
launchctl enable "gui/$UID/$LABEL"
echo "Installed $LABEL -> runs every 3600s, cutoff $CUTOFF"
echo "Python: $PYTHON_BIN"
echo "Logs:   $LOGS/weather.out.log"
