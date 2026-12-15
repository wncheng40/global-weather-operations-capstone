"""Shared paths and constants for the weather pipeline.

All scripts live in code/ but read and write paths under the project root,
so it does not matter which directory you run them from.
"""

import re
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
CLEAN_DIR = DATA_DIR / "clean"
DB_PATH = DATA_DIR / "weather.db"

SOURCE_URL = "https://www.timeanddate.com/weather/?low=some"

# Batch id embedded in every filename. Always UTC so batches never collide
# across a local midnight.
TS_FORMAT = "%Y-%m-%d_%H%M"
_BATCH_RE = re.compile(r"(\d{4}-\d{2}-\d{2}_\d{4})")


def utc_now():
    """Current time as an aware UTC datetime."""
    return datetime.now(timezone.utc)


def batch_id(moment=None):
    """Batch id for a moment (default: now), e.g. '2026-12-14_0416'."""
    return (moment or utc_now()).strftime(TS_FORMAT)


def batch_id_from_path(path):
    """Extract the batch id from a file name, or None if it has none."""
    match = _BATCH_RE.search(Path(path).name)
    return match.group(1) if match else None


def batch_id_to_iso(batch):
    """'2026-12-14_0416' -> '2026-12-14T04:16:00+00:00'."""
    return datetime.strptime(batch, TS_FORMAT).replace(
        tzinfo=timezone.utc
    ).isoformat(timespec="seconds")


def ensure_dirs():
    """Create the data folders if they are missing."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)


def latest_raw_csv(directory=RAW_DIR):
    """Newest raw scrape with a batch id in its name.

    Files without a batch id (e.g. a manually copied raw_weather.csv) are
    ignored rather than guessed at, because their capture time is unknown.
    """
    files = [path for path in directory.glob("raw_weather_*.csv") if _BATCH_RE.search(path.name)]
    return sorted(files)[-1] if files else None
