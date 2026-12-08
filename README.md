# Weather & Regional Operations Climate Monitor (Capstone)

## Overview
This project scrapes live global city weather data using **Selenium** and cleans/transforms the dataset with **pandas** to support regional operations and logistics climate monitoring (e.g., identifying freezing conditions, extreme heat, high-wind risks, and observation gaps across global hubs).

## Data Source
- **Source:** [Weather Around The World (timeanddate.com)](https://www.timeanddate.com/weather/?low=some)
- **Captured Fields:** City, Country, Weather Condition (including icon tooltips), Temperature (°F), Wind Speed (mph), Wind Direction, Local Time, and Time Zone (enabled via table settings toggle).

## Project Structure
```text
weather-capstone/
├── README.md             # Project documentation, setup, and usage instructions
├── requirements.txt      # Python dependencies
├── scrape_weather.py     # Selenium scraper that outputs raw_weather.csv
├── clean_weather.py      # Pandas cleaning & feature-engineering pipeline
├── clean_md_weather.py   # Second-stage cleaning + SQLite loader
├── raw_weather.csv       # Raw scraped weather dataset
├── cleaned_weather.csv   # Cleaned and standardized dataset
├── cleaned_weather_v2.csv# Cleaned dataset with utc_offset_hours
└── weather.db            # SQLite database (generated, not committed)
```
## Data Cleaning & Feature Engineering Highlights
- **Before/After Auditing:** Logs row counts, missing-value counts, and dropped cities before and after cleaning to verify pipeline integrity.
- **Missing & Malformed Data Handling:**
  - Drops rows where weather observations are completely unavailable (`Weather data unavailable`).
  - Preserves cities with valid temperature/condition records when wind speed is missing (`? Not available`), converting missing wind speeds to `NaN` and tracking availability in `wind_status`.
- **Standardization & Derived Features:**
  - Deduplicates `(city, country)` pairs and trims leading/trailing whitespace.
  - Parses numeric `temp_f` (°F) and `wind_mph` (mph) values and calculates `temp_c` (°C).
  - Standardizes wind direction labels (e.g., `"From Northwest"` → `"Northwest"`) and time zone offsets (e.g., `"+09"` → `"UTC+09"`).
  - Maps countries to operational regions (`region`) and flags logistics climate hazards in `ops_alert` (`Freezing/Cold Risk`, `Extreme Heat Risk`, `High Wind Risk`, or `Normal`).

## Second-Stage Cleaning (`clean_md_weather.py`)

Reads `cleaned_weather.csv`, re-validates it, resolves time zones, and loads `weather.db`:

```bash
python clean_md_weather.py
```

- Re-checks duplicate rows and `(city, country)` pairs.
- Coerces numeric columns and turns malformed values into `NaN`.
- Keeps missing wind speeds as `NaN` and recomputes `wind_status`.
- Normalizes UTC labels (`UTC+5` → `UTC+05`).
- Resolves country-aware time zone abbreviations into `utc_offset_hours`
  (e.g., `CST` = `-6` in the USA, `+8` in China; `IST` = `+5.5` in India, `+2` in Israel).
- Writes `cleaned_weather_v2.csv` and rebuilds `weather.db`.
- Prints BEFORE / AFTER audits and a region-level summary.

## SQLite Database

`clean_md_weather.py` builds `weather.db` with a small star schema:

| Table | Rows | Purpose |
|-------|------|---------|
| `countries` | 219 | One row per country with its operational `region` |
| `cities` | 464 | City attributes plus `country_id`, timezone, and `utc_offset_hours` |
| `weather_observations` | 464 | Weather metrics linked to `cities` by `city_id` |
| `region_summary` | 7 | Aggregated temperatures, wind speed, and alert counts per region |
| `pipeline_runs` | 1 | Audit log of each load (timestamp, row counts, source file) |

Relationships: `countries 1—N cities 1—N weather_observations`.
A `v_city_weather` view joins all three tables for convenient querying.

```sql
SELECT co.region, ci.city, o.temp_c, o.wind_mph, o.ops_alert
FROM weather_observations AS o
JOIN cities AS ci    ON ci.city_id = o.city_id
JOIN countries AS co ON co.country_id = ci.country_id
ORDER BY co.region, ci.city
LIMIT 10;
```

## Future Roadmap
- **CLI Query Tool:** Build a command-line interface to filter cities by region, temperature thresholds, wind speeds, or operational alerts.
- **Interactive Dashboard (Streamlit):** Develop a Streamlit web app with interactive filters and visualizations to explore regional weather patterns and logistics risk hotspots.
- **Historical Tracking:** Store repeated scrapes so `weather_observations` accumulates history per city over time.