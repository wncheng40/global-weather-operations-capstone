# Weather & Regional Operations Climate Monitor (Capstone)

## Overview

A small batch pipeline that scrapes live global city weather, cleans it, and
appends every run to a SQLite warehouse so observations build up into a time
series instead of being overwritten.

- **Source:** [Weather Around The World (timeanddate.com)](https://www.timeanddate.com/weather/?low=some)
- **Captured fields:** city, country, condition, temperature (°F), wind speed
  (mph), wind direction, local time, time zone (enabled through the table
  settings toggle), plus `scraped_at` (UTC) and `source_url`.

## Layout

```text
weather-capstone/
├── run_pipeline.sh                 # scrape -> clean (+ load), one batch
├── deploy/
│   ├── install.sh                  # hourly launchd agent, with an end date
│   └── uninstall.sh
├── code/
│   ├── config.py                   # project paths, batch ids (UTC)
│   ├── reference.py                # country -> region, timezone offset tables
│   ├── scrape_weather.py           # Selenium -> data/raw/raw_weather_<batch>.csv
│   └── clean_weather.py            # clean + load -> data/clean + weather.db
├── data/
│   ├── weather.db                  # generated, not committed
│   ├── raw/                        # one immutable CSV per scrape
│   └── clean/                      # exactly one cleaned CSV per scrape
└── legacy/                         # pre-refactor database backup and logs
```

`<batch>` is a UTC timestamp like `2026-12-14_0416`. The same value is reused
for the raw file, the cleaned file, `captured_at` in the database, and the
`pipeline_runs` log row, so any observation can be traced back to its file.

## How the layers work

| Layer | Path | Rule |
|-------|------|------|
| Raw | `data/raw/raw_weather_<batch>.csv` | Written once per scrape, never modified |
| Cleaned | `data/clean/cleaned_weather_<batch>.csv` | Rebuilt from raw at any time |
| Warehouse | `data/weather.db` | Appended to, deduplicated, never dropped |

Two files per scrape, one per layer. The raw layer is immutable on purpose: if
a cleaning bug is found later, every batch can be reprocessed. Appending
scrapes into one CSV was rejected because a single schema change silently
shifts columns, a partial write corrupts the whole history, and the batch
boundary is lost — a short scrape then looks like a small city list.

## Pipeline stages

1. **`scrape_weather.py`** — Selenium/Chrome loads the table, enables the time
   zone column, and writes `data/raw/raw_weather_<batch>.csv`. It raises an
   error instead of writing an empty file, so a failed scrape fails the run.
   `--headless` (or `WEATHER_HEADLESS=1`) keeps scheduled runs windowless.
2. **`clean_weather.py`** — everything else, in one pass:
   - trims whitespace, drops duplicate `(city, country)` pairs and rows with no
     temperature or an unavailable forecast;
   - parses `temp_f` / `temp_c` / `wind_mph`, standardizes wind direction;
   - normalizes timezone labels (`+09` → `UTC+09`, `UTC+5` → `UTC+05`) and
     resolves them to `utc_offset_hours` with country-aware overrides
     (`CST` = `-6` in the USA, `+8` in China; `IST` = `+5.5` in India, `+2` in
     Israel);
   - maps countries to operational regions and flags `ops_alert`
     (`Freezing/Cold Risk`, `Extreme Heat Risk`, `High Wind Risk`, `Normal`);
   - writes `data/clean/cleaned_weather_<batch>.csv` and appends the batch to
     `weather.db` (`--no-load` skips the database step).

## Database

`countries 1—N cities 1—N weather_observations`, plus `region_summary` (one
snapshot per batch) and `pipeline_runs` (one row per load attempt).

Key behaviour:

- `countries` and `cities` are **upserted** — a city whose timezone or URL
  changes is updated in place, not duplicated. Only rows that do not exist yet
  are inserted, so ids stay dense (`city_id` 1–467, `country_id` 1–221) instead
  of jumping whenever a batch is reloaded.
- `weather_observations` is **appended** with `UNIQUE (city_id, captured_at)`,
  so re-loading the same batch adds 0 rows.
- `region_summary` is keyed by `(snapshot_at, region)`, giving one aggregate
  row per region per batch — history you can chart.
- `pipeline_runs` records every attempt, including no-op reloads, with the
  number of rows actually inserted.
- Schema changes bump `PRAGMA user_version` (currently 3); an outdated database
  is rebuilt from the raw files rather than migrated in place.

```sql
-- one row per batch, newest first
SELECT captured_at, COUNT(*) FROM weather_observations GROUP BY 1 ORDER BY 1 DESC;

-- latest snapshot only
SELECT * FROM v_city_weather_latest WHERE region = 'Europe' AND ops_alert <> 'Normal';

-- did my run actually add anything?
SELECT batch_id, loaded_at, output_rows, inserted_rows FROM pipeline_runs ORDER BY run_id DESC;
```

## Running it

```bash
./run_pipeline.sh                                    # scrape -> clean -> load

python3 code/scrape_weather.py --headless            # scrape only
python3 code/clean_weather.py                        # clean + load newest raw
python3 code/clean_weather.py data/raw/raw_weather_2026-12-02_0501.csv --no-load
```

## Scheduling

`deploy/install.sh` writes a per-user launchd agent (`com.weilin.weather`) that
runs `run_pipeline.sh` every hour. launchd cannot express an end date, so the
script checks `WEATHER_CUTOFF` on every run and unloads its own job once that
local time is reached.

```bash
WEATHER_CUTOFF="2026-12-14 15:00" ./deploy/install.sh
./deploy/uninstall.sh                     # stop early
tail -f legacy/logs/weather.out.log
```

## Notes and limits

- The scrape is a single page load, so all rows in one batch share one
  `scraped_at`. The per-row observation time is available as `local_time` plus
  `utc_offset_hours` if you need to derive `observed_at` later.
- Time zone abbreviations are resolved with a fixed offset table plus country
  overrides; a few rare or renamed ones stay unmapped (the run prints the
  count).
- One sample batch (`2026-12-02_0501`: raw + cleaned) is committed so the repo
  shows real data; everything newer is gitignored. Its `2026-12-02 05:01 UTC`
  stamp is the commit time of the original scrape, so treat it as an upper bound
  rather than a measured capture time — it predates the `scraped_at` column.
- Scraping is deliberately limited to one request per hour to stay polite to
  the source.

## Roadmap

- CLI query tool for filtering by region, threshold, or alert.
- Streamlit dashboard over `v_city_weather` and `region_summary` history.
- Derive `observed_at` from `local_time` + `utc_offset_hours`.
