# Weather & Regional Operations Climate Monitor (Capstone)

## Overview

A small batch pipeline that scrapes live global city weather, cleans it, and
appends every run to a SQLite warehouse so observations build up into a time
series instead of being overwritten.

- **Source:** [Weather Around The World (timeanddate.com)](https://www.timeanddate.com/weather/?low=some)
- **Captured fields:** city, country, condition, temperature (°F), wind speed
  (mph), wind direction, local time, time zone (enabled through the table
  settings toggle), plus `scraped_at` (UTC) and `source_url`.
- **Dashboard:** `dashboard.py`, a Streamlit app that reads the same SQLite
  warehouse. See [Dashboard](#dashboard).

## Layout

```text
weather-capstone/
├── run_pipeline.sh                 # scrape -> clean (+ load), one batch
├── dashboard.py                    # Streamlit dashboard over weather.db
├── .streamlit/config.toml          # neutral theme for the dashboard
├── docs/                           # dashboard screenshots used by this README
├── deploy/
│   ├── install.sh                  # hourly launchd agent, with an end date
│   └── uninstall.sh
├── code/
│   ├── config.py                   # project paths, batch ids (UTC)
│   ├── reference.py                # country -> region, timezone offset tables
│   ├── scrape_weather.py           # Selenium -> data/raw/raw_weather_<batch>.csv
│   └── clean_weather.py            # clean + load -> data/clean + weather.db
├── data/
│   ├── weather.db                  # committed so the dashboard runs on a clone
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
  are inserted, so ids stay dense instead of jumping whenever a batch is
  reloaded.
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

One-time setup:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The dashboard, from the project root (it reads `data/weather.db` and needs
nothing else):

```bash
streamlit run dashboard.py
```

The pipeline:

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
# activate the project venv first: install.sh resolves `python3` from PATH, and
# a system interpreter without pandas would fail silently every hour.
source .venv/bin/activate
WEATHER_CUTOFF="2026-12-20 18:00" ./deploy/install.sh
./deploy/uninstall.sh                     # stop early
tail -f legacy/logs/weather.out.log
```

## Dashboard

`dashboard.py` turns the warehouse into two views, because the data supports
two different questions. Both read `data/weather.db` through
`pandas.read_sql_query`; no rows are hard-coded. Both re-read the warehouse on a
five-minute timer, so a batch that lands while the page is open appears without
a restart.

**Risk snapshot** — one batch, compared with the one before it: where is the
operational risk right now, and which way is it moving?

![Risk snapshot tab](docs/dashboard-risk-snapshot.png)

Four headline numbers (cities in view, cities with a risk flag, mean
temperature, cities at or below freezing), each with a delta against the
previous batch. The colour encodes direction only — red is up, green is down,
grey is unchanged — not whether up is good, so the caption names the batch being
compared with and how many hours earlier it was. The 2026-12-02 week-8 sample is
selectable from the batch picker but is never a delta base: it sits 12 days
earlier, so a difference against it would be two unrelated days.

Below the metrics: risk flags by region, a temperature-versus-wind scatter with
the flag thresholds drawn in, and a downloadable table of every flagged city.

**Local-time profile** — the hourly run only: what does the same local hour look
like around the world?

![Local-time profile tab](docs/dashboard-local-time.png)

Aligning every city to its own clock is the one question this dataset answers
that a single-city weather feed cannot. `local_hour` is derived from the UTC
capture time plus the resolved offset (`strftime('%H', captured_at)` +
`utc_offset_hours`), not parsed out of `local_time`, and stays fractional so
India's +5.5 offset does not round 1:40 am down to 1:00 am. Regions keep one
fixed order on the box plot, coldest first by mean temperature for the whole
run, so dragging the slider moves boxes up and down instead of rearranging them.

Filters sit in the sidebar and every chart reacts to them: region and risk flag
(live, applied to both tabs), the batch picker (risk snapshot only), and the
local-hour slider (local-time profile only). A filter left empty means "no
restriction".

### What the data can and cannot support

Stated plainly, because the charts would otherwise imply more than they know:

- **About one day of data.** The hourly run covers roughly 24 hours of UTC in
  about 24 batches; `SELECT COUNT(DISTINCT captured_at) FROM
  weather_observations` gives the number actually loaded. No seasonality, no
  trend, no forecast, and nothing here predicts anything.
- **A partial local clock per city.** A UTC window shifts by a different amount
  per offset, so each city covers only part of the 24 local hours, and the
  missing ones differ by city. The median coverage is printed under the heat
  map and rises as the run grows. Empty heat-map cells are unsampled hours, not
  missing data.
- **Region is mapped per country**, and a country cannot span two regions.
  Russia's cities, Siberian ones included, therefore count as Europe and pull
  its mean down.
- **The 2026-12-02 sample batch is excluded from every time-series chart.** It
  is 12 days away from the hourly run; plotting it would draw a jump that never
  happened. Its `captured_at` is the commit time of the original scrape, not a
  measured capture, so even as a snapshot its clock is approximate — the app
  labels it as such.
- **`ops_alert` thresholds are chosen, not derived**: ≤32 °F cold, ≥90 °F heat,
  ≥25 mph wind (`clean_weather.classify_ops_alert`). They approximate common
  cold-chain and outdoor-work limits, not a statistical cut.
- **"Live" here means hourly, and on your own machine.** The source updates
  once an hour and the app reads a local SQLite file. A deployed copy reads
  whatever database was pushed with it, so it is a frozen snapshot until you
  push again. Calling that a real-time stream would be a lie.

## Notes and limits

- The scrape is a single page load, so all rows in one batch share one
  `scraped_at`. The per-row observation time is available as `local_time` plus
  `utc_offset_hours` if you need to derive `observed_at` later.
- Time zone abbreviations are resolved with a fixed offset table plus country
  overrides; a few rare or renamed ones stay unmapped (the run prints the
  count).
- Data files are committed on purpose. `data/weather.db` and the raw CSVs behind
  it are tracked, so a clone is enough to run both the dashboard and a rebuild;
  `.gitignore` still excludes any newer batch. The 2026-12-02 sample's `05:01
  UTC` stamp is the commit time of the original scrape, so treat it as an upper
  bound rather than a measured capture time — it predates the `scraped_at`
  column, which is also why no time-series chart uses it.
- Scraping is deliberately limited to one request per hour to stay polite to
  the source.

## Roadmap

- CLI query tool for filtering by region, threshold, or alert.
- Derive `observed_at` from `local_time` + `utc_offset_hours`.
- Collect across several days, which is the only thing that would make a trend,
  a seasonality claim, or an anomaly detector honest.
