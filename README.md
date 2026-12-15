# Weather & Regional Operations Climate Monitor (Capstone)

## Abstract

A complete hourly data pipeline that scrapes 466+ global cities from timeanddate.com, cleans and enriches each observation (timezone resolution, country→region mapping, operational risk flags), stores them in an immutable raw → cleaned → SQLite warehouse, and surfaces the result in a two-tab Streamlit dashboard. The pipeline runs on a local launchd schedule; the dashboard answers three questions a single-city weather feed cannot:

1. **How large is the intra-day temperature swing per city?** — Canberra 21.1 °C, Santiago 22.2 °C over 17 observed hours.
2. **How different is the world at the same local hour?** — At 15:00 local time, Europe averages −3 °C while South America averages 27 °C, a 30 °C spread across 466 cities.
3. **Where do compound operational risks appear?** — 127 observations flagged *Freezing/Cold Risk + High Wind Risk* simultaneously, concentrated in North America and Europe.

**Positioning:** a portfolio piece demonstrating an end-to-end data chain — source → immutable raw layer → reproducible cleaning → idempotent warehouse → interactive visualisation — with every number traceable back to its raw CSV batch.

---

## Questions This Dashboard Answers

### 1. What is the daily temperature swing per city?
The hourly run captures each city at a different local hour (UTC window + resolved offset). Over ~19 observed hours per city, swings reach **20+ °C** (Anadyr 24.5 °C, Santiago 22.2 °C). A single-snapshot feed would never reveal this.

### 2. How does temperature vary across the world at the *same local hour*?
Aligning all cities to their own clock (derived from `captured_at + utc_offset_hours`, not parsed from `local_time`) shows that at any given local hour, regional means span **30 °C**. The heatmap and box plots make this visible; a single-city app cannot.

### 3. Which cities face compound operational risks?
The pipeline classifies `ops_alert` using fixed thresholds (see [Operational Risk Thresholds](#operational-risk-thresholds)). Compound alerts like **Freezing/Cold Risk + High Wind Risk** (127 cases) identify cities where cold-chain logistics or outdoor work face simultaneous hazards — a signal only a multi-city, multi-risk view can surface.

---

## Key Insights (from the current 34-batch run)

| Metric | Value |
|--------|-------|
| Batches (hourly run) | 33 (2026-12-14 → 2026-12-15) + 1 week-8 sample |
| Cities / Countries / Regions | 466+ / 221 / 7 |
| Observations (hourly run) | ~15,400 |
| Risk distribution | Normal 11,488 · Freezing/Cold 3,608 · Extreme Heat 608 · High Wind 502 · Freezing+Wind 127 · Heat+Wind 11 |
| Largest intra-city swing | Anadyr 24.5 °C (17 hrs observed) |
| Regional mean spread at 15:00 local | Europe −3.3 °C → South America 27.6 °C |

> The 2026-12-02 sample batch is **excluded from all time-series charts** — it sits 12 days before the hourly run and would draw a false jump. It remains selectable in the Risk Snapshot tab, labelled as "week-8 sample, time approximate".

---

## Dashboard

🔗 **Live Demo:** https://global-weather-risk-monitor.streamlit.app

`dashboard.py` provides two tabs, both reading `data/weather.db` live (re-read every 5 minutes):

### Tab A — Risk Snapshot
Pick one batch (latest by default) and compare it with the previous batch.

- **4 KPI cards**: cities in view, cities with risk flag, mean temperature, cities ≤ 32 °F — each with a delta vs. previous batch.
- **Risk Flags by Region** — stacked bar (Plotly).
- **Temperature vs Wind scatter** — dotted reference lines at 32 °F, 90 °F, 25 mph.
- **Flagged cities table** — filterable, downloadable CSV.

### Tab B — Local-Time Profile
Uses the full hourly run (excludes 2026-12-02). Every city aligned to its own clock via `local_hour = (UTC hour + utc_offset_hours) mod 24`, kept fractional so India's +5.5 offset preserves 1:40 am.

- **Mean Temperature Heatmap** — Region × Local Hour (0–23).
- **Temperature Spread at Selected Local Hour** — box plots per region, fixed order (coldest region left), slider 0–23.
- **Largest Temperature Swing** — top 15 cities by max−min °C, with hours-observed for fairness.

Sidebar filters (Region, Risk flag, Local hour) apply to both tabs.

![Risk snapshot tab](docs/dashboard-risk-snapshot.png)

![Local-time profile tab](docs/dashboard-local-time.png)

---

## Operational Risk Thresholds

The three thresholds are **operational guardrails**, not statistical cuts. They live in `code/clean_weather.py::classify_ops_alert` and are mirrored in the dashboard for reference lines and captions.

| Alert | Threshold | Rationale |
|-------|-----------|-----------|
| **Freezing/Cold Risk** | ≤ 32 °F (0 °C) | Water freezing point. Critical for road ice, pipe freeze, cold-chain cargo integrity, outdoor work stoppage. |
| **Extreme Heat Risk** | ≥ 90 °F (≈ 32.2 °C) | Heat-stress threshold for outdoor labour; cold-chain refrigeration load spikes sharply above this. |
| **High Wind Risk** | ≥ 25 mph (≈ 40 km/h, Beaufort 6) | High-sided vehicle instability, port crane limits, aviation ground ops restrictions. |

> These are common industry rule-of-thumb values (cold-chain logistics, OSHA heat guidance, maritime/aviation wind limits). They are **not** derived from this dataset.

---

## How It Works

### Pipeline Stages

| Stage | Script | Input → Output | Key Guarantees |
|-------|--------|----------------|----------------|
| Scrape | `code/scrape_weather.py` | Selenium/Chrome → `data/raw/raw_weather_<batch>.csv` | Fails fast on empty page; `--headless` for cron |
| Clean & Load | `code/clean_weather.py` | Raw CSV → `data/clean/cleaned_weather_<batch>.csv` + `weather.db` | Idempotent (re-run = 0 new rows); `--no-load` skips DB |

**Batch ID** = UTC timestamp (`2026-12-14_0416`). Same value used for raw file, cleaned file, `captured_at` in DB, and `pipeline_runs.log` row — full traceability.

### Cleaning & Enrichment (single pass)

- Trim, dedupe on `(city, country)`, drop rows without temperature or with unavailable forecast.
- Parse `temp_f`/`temp_c`/`wind_mph`; standardise wind direction.
- **Timezone resolution**: abbreviation → offset via country-aware overrides (`CST` = −6 US / +8 China; `IST` = +5.5 India / +2 Israel). Unmapped abbreviations are counted and logged.
- **Country → Region mapping** (7 regions, fixed in `code/reference.py`). A country cannot span two regions; Russia's 31 cities (Siberia included) count as Europe.
- **Operational risk flags**: `ops_alert` ∈ {`Normal`, `Freezing/Cold Risk`, `Extreme Heat Risk`, `High Wind Risk`, compounds}.

### Database Schema

```
countries 1—N cities 1—N weather_observations
region_summary (snapshot_at, region) — one aggregate row per region per batch
pipeline_runs (run_id, batch_id, loaded_at, output_rows, inserted_rows)
```

- `countries` / `cities` **upserted** (timezone/URL changes update in place; IDs stay dense).
- `weather_observations` **appended** with `UNIQUE (city_id, captured_at)` — reloading a batch inserts 0 rows.
- `region_summary` keyed by `(snapshot_at, region)` — history you can chart.
- `pipeline_runs` logs every attempt, including no-op reloads.
- Schema version in `PRAGMA user_version` (currently 3); outdated DB rebuilt from raw files.

```sql
-- batches with observation counts
SELECT captured_at, COUNT(*) FROM weather_observations GROUP BY 1 ORDER BY 1 DESC;

-- latest snapshot, flagged cities in Europe
SELECT * FROM v_city_weather_latest WHERE region = 'Europe' AND ops_alert <> 'Normal';

-- did my run actually add anything?
SELECT batch_id, loaded_at, output_rows, inserted_rows FROM pipeline_runs ORDER BY run_id DESC;
```

---

## Layout

```
weather-capstone/
├── run_pipeline.sh                 # scrape -> clean (+ load), one batch
├── dashboard.py                    # Streamlit dashboard over weather.db
├── .streamlit/config.toml          # neutral theme for the dashboard
├── docs/                           # dashboard screenshots used by this README
├── deploy/
│   ├── install.sh                  # hourly launchd agent, with end date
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

---

## Running It

### One-time Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Dashboard (reads `data/weather.db`, needs nothing else)

```bash
streamlit run dashboard.py
```

### Pipeline

```bash
./run_pipeline.sh                                    # scrape -> clean -> load

python3 code/scrape_weather.py --headless            # scrape only
python3 code/clean_weather.py                        # clean + load newest raw
python3 code/clean_weather.py data/raw/raw_weather_2026-12-02_0501.csv --no-load
```

---

## Scheduling

`deploy/install.sh` writes a per-user launchd agent (`com.weilin.weather`) that runs `run_pipeline.sh` every hour. launchd cannot express an end date, so the script checks `WEATHER_CUTOFF` on every run and unloads its own job once that local time is reached.

```bash
# activate the project venv first: install.sh resolves `python3` from PATH,
# and a system interpreter without pandas would fail silently every hour.
source .venv/bin/activate
WEATHER_CUTOFF="2026-12-20 18:00" ./deploy/install.sh
./deploy/uninstall.sh                     # stop early
tail -f legacy/logs/weather.out.log
```

---

## What the Data Can and Cannot Support

Stated plainly, because the charts would otherwise imply more than they know:

- **About one day of data.** The hourly run covers roughly 24 hours of UTC in about 33 batches; `SELECT COUNT(DISTINCT captured_at) FROM weather_observations` gives the number actually loaded. **No seasonality, no trend, no forecast**, and nothing here predicts anything.
- **A partial local clock per city.** A UTC window shifts by a different amount per offset, so each city covers only part of the 24 local hours, and the missing ones differ by city. The median coverage is printed under the heat map and rises as the run grows. Empty heat-map cells are **unsampled hours**, not missing data.
- **Region is mapped per country**, and a country cannot span two regions. Russia's cities, Siberian ones included, therefore count as Europe and pull its mean down.
- **The 2026-12-02 sample batch is excluded from every time-series chart.** It is 12 days away from the hourly run; plotting it would draw a jump that never happened. Its `captured_at` is the commit time of the original scrape, not a measured capture, so even as a snapshot its clock is approximate — the app labels it as such.
- **`ops_alert` thresholds are chosen, not derived**: ≤32 °F cold, ≥90 °F heat, ≥25 mph wind (`clean_weather.classify_ops_alert`). They approximate common cold-chain and outdoor-work limits, not a statistical cut.
- **"Live" here means hourly, and on your own machine.** The source updates once an hour and the app reads a local SQLite file. A deployed copy reads whatever database was pushed with it, so it is a frozen snapshot until you push again. Calling that a real-time stream would be a lie.

---

## Notes and Limits

- The scrape is a single page load, so all rows in one batch share one `scraped_at`. The per-row observation time is available as `local_time` plus `utc_offset_hours` if you need to derive `observed_at` later.
- Time zone abbreviations are resolved with a fixed offset table plus country overrides; a few rare or renamed ones stay unmapped (the run prints the count).
- Data files are committed on purpose. `data/weather.db` and the raw CSVs behind it are tracked, so a clone is enough to run both the dashboard and a rebuild; `.gitignore` still excludes any newer batch. The 2026-12-02 sample's `05:01 UTC` stamp is the commit time of the original scrape, so treat it as an upper bound rather than a measured capture time — it predates the `scraped_at` column, which is also why no time-series chart uses it.
- Scraping is deliberately limited to one request per hour to stay polite to the source.

---

## Roadmap

- CLI query tool for filtering by region, threshold, or alert.
- Derive `observed_at` from `local_time` + `utc_offset_hours`.
- Collect across several days, which is the only thing that would make a trend, a seasonality claim, or an anomaly detector honest.