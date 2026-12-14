#!/usr/bin/env bash
# One run of the weather pipeline: scrape -> clean -> load.
#
#   ./run_pipeline.sh              # run once now
#   ./run_pipeline.sh --check      # only report whether the cutoff passed
#
# launchd cannot express "run hourly until <date>", so every run checks the
# cutoff and unloads its own job once it is reached.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

PLIST_LABEL="com.weilin.weather"
CUTOFF="${WEATHER_CUTOFF:-2026-12-14 15:00}"   # local time, America/Chicago
PYTHON_BIN="${PYTHON_BIN:-python3}"

log() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$*"; }

cutoff_epoch=$("$PYTHON_BIN" -c "
from datetime import datetime
print(int(datetime.fromisoformat('$CUTOFF').timestamp()))
")
now_epoch=$(date +%s)

if (( now_epoch >= cutoff_epoch )); then
    log "Cutoff '$CUTOFF' reached; nothing to do."
    if [[ "${1:-}" == "--check" ]]; then
        exit 0
    fi
    # Stop future runs without needing a manual uninstall.
    launchctl bootout "gui/$UID/$PLIST_LABEL" 2>/dev/null || true
    log "Unloaded $PLIST_LABEL."
    exit 0
fi

if [[ "${1:-}" == "--check" ]]; then
    log "Cutoff '$CUTOFF' not reached yet."
    exit 0
fi

batch=$("$PYTHON_BIN" -c "
import sys; sys.path.insert(0, 'code')
import config
print(config.batch_id())
")
raw_csv="data/raw/raw_weather_${batch}.csv"
clean_csv="data/clean/cleaned_weather_${batch}.csv"

log "Batch $batch: scraping"
"$PYTHON_BIN" code/scrape_weather.py --batch "$batch" --headless

log "Batch $batch: cleaning"
"$PYTHON_BIN" code/clean_weather.py "$raw_csv"

log "Batch $batch: loading"
"$PYTHON_BIN" code/clean_md_weather.py "$clean_csv"

log "Batch $batch: done"
