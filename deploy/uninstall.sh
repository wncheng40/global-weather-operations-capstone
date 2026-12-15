#!/usr/bin/env bash
# Stop and remove the hourly launchd agent.
set -euo pipefail

LABEL="com.weilin.weather"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
rm -f "$PLIST"
echo "Removed $LABEL."
