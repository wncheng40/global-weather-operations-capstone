"""Clean one raw scrape, write one CSV, and append the batch to SQLite.

Pipeline:
    data/raw/raw_weather_<batch>.csv
        -> clean_weather.py
    data/clean/cleaned_weather_<batch>.csv     (one file per batch)
        -> data/weather.db                     (appended, never dropped)

Re-loading the same batch is a no-op: observations are unique on
(city_id, captured_at) and dimensions are upserted.

Usage:
    python clean_weather.py [raw_csv] [--db path] [--no-load]
"""

import argparse
import re
import sqlite3
import warnings

import numpy as np
import pandas as pd

import config as cfg
from reference import COUNTRY_TO_REGION, TZ_COUNTRY_OVERRIDES, TZ_OFFSETS

# 3: entity ids are plain INTEGER PRIMARY KEY (no AUTOINCREMENT), so ids stay
#    dense. AUTOINCREMENT only matters for pipeline_runs, where a reused id
#    after a delete would make the audit log lie.
SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS countries (
    country_id INTEGER PRIMARY KEY,
    country    TEXT NOT NULL UNIQUE,
    region     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cities (
    city_id          INTEGER PRIMARY KEY,
    city             TEXT NOT NULL,
    country_id       INTEGER NOT NULL REFERENCES countries (country_id),
    timezone         TEXT,
    utc_offset_hours REAL,
    city_url         TEXT,
    UNIQUE (city, country_id)
);

CREATE TABLE IF NOT EXISTS weather_observations (
    obs_id         INTEGER PRIMARY KEY,
    city_id        INTEGER NOT NULL REFERENCES cities (city_id),
    condition      TEXT,
    temp_f         REAL,
    temp_c         REAL,
    wind_mph       REAL,
    wind_status    TEXT,
    wind_direction TEXT,
    local_time     TEXT,
    ops_alert      TEXT,
    captured_at    TEXT NOT NULL,
    loaded_at      TEXT NOT NULL,
    source_url     TEXT,
    UNIQUE (city_id, captured_at)
);

CREATE TABLE IF NOT EXISTS region_summary (
    snapshot_at  TEXT NOT NULL,
    region       TEXT NOT NULL,
    city_count   INTEGER NOT NULL,
    avg_temp_c   REAL,
    min_temp_c   REAL,
    max_temp_c   REAL,
    avg_wind_mph REAL,
    cold_risk    INTEGER NOT NULL,
    heat_risk    INTEGER NOT NULL,
    wind_risk    INTEGER NOT NULL,
    normal       INTEGER NOT NULL,
    PRIMARY KEY (snapshot_at, region)
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      TEXT NOT NULL,
    loaded_at     TEXT NOT NULL,
    input_rows    INTEGER NOT NULL,
    output_rows   INTEGER NOT NULL,
    inserted_rows INTEGER NOT NULL,
    source_file   TEXT NOT NULL,
    db_file       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_countries_region ON countries (region);
CREATE INDEX IF NOT EXISTS idx_cities_country_id ON cities (country_id);
CREATE INDEX IF NOT EXISTS idx_obs_city_id ON weather_observations (city_id);
CREATE INDEX IF NOT EXISTS idx_obs_alert ON weather_observations (ops_alert);
CREATE INDEX IF NOT EXISTS idx_obs_captured_at ON weather_observations (captured_at);
CREATE INDEX IF NOT EXISTS idx_summary_snapshot ON region_summary (snapshot_at);

CREATE VIEW IF NOT EXISTS v_city_weather AS
SELECT
    ci.city,
    co.country,
    co.region,
    ci.timezone,
    ci.utc_offset_hours,
    o.condition,
    o.temp_f,
    o.temp_c,
    o.wind_mph,
    o.wind_status,
    o.wind_direction,
    o.local_time,
    o.ops_alert,
    o.captured_at
FROM weather_observations AS o
JOIN cities AS ci ON ci.city_id = o.city_id
JOIN countries AS co ON co.country_id = ci.country_id;

CREATE VIEW IF NOT EXISTS v_city_weather_latest AS
SELECT * FROM v_city_weather
WHERE captured_at = (SELECT MAX(captured_at) FROM weather_observations);
"""

RESET_SQL = """
DROP VIEW IF EXISTS v_city_weather_latest;
DROP VIEW IF EXISTS v_city_weather;
DROP TABLE IF EXISTS weather_observations;
DROP TABLE IF EXISTS cities;
DROP TABLE IF EXISTS countries;
DROP TABLE IF EXISTS region_summary;
DROP TABLE IF EXISTS pipeline_runs;
"""

# Rows are filtered before insertion instead of relying on ON CONFLICT /
# OR IGNORE. With AUTOINCREMENT an attempted insert reserves an id even when
# the conflict branch throws the row away, so an upsert over all 467 cities
# burned 467 ids per run (city_id reached 883 for 467 rows). Filtering first
# means only genuinely new rows consume an id.

INSERT_NEW_COUNTRIES = """
INSERT INTO countries (country, region)
SELECT s.country, s.region FROM _stage_countries AS s
WHERE NOT EXISTS (SELECT 1 FROM countries AS c WHERE c.country = s.country);
"""

UPDATE_COUNTRIES = """
UPDATE countries SET region = s.region
FROM _stage_countries AS s
WHERE countries.country = s.country AND countries.region IS NOT s.region;
"""

INSERT_NEW_CITIES = """
INSERT INTO cities (city, country_id, timezone, utc_offset_hours, city_url)
SELECT s.city, s.country_id, s.timezone, s.utc_offset_hours, s.city_url
FROM _stage_cities AS s
WHERE NOT EXISTS (
    SELECT 1 FROM cities AS c
    WHERE c.city = s.city AND c.country_id = s.country_id
);
"""

# Attribute changes (timezone renames, a new city URL) are rare, so only touch
# rows that actually differ; an unconditional UPDATE would rewrite every city
# on every run for nothing.
UPDATE_CITIES = """
UPDATE cities SET
    timezone         = s.timezone,
    utc_offset_hours = s.utc_offset_hours,
    city_url         = s.city_url
FROM _stage_cities AS s
WHERE cities.city = s.city
  AND cities.country_id = s.country_id
  AND (cities.timezone IS NOT s.timezone
       OR cities.utc_offset_hours IS NOT s.utc_offset_hours
       OR cities.city_url IS NOT s.city_url);
"""

INSERT_OBSERVATIONS = """
INSERT INTO weather_observations
    (city_id, condition, temp_f, temp_c, wind_mph, wind_status,
     wind_direction, local_time, ops_alert, captured_at, loaded_at, source_url)
SELECT s.city_id, s.condition, s.temp_f, s.temp_c, s.wind_mph, s.wind_status,
       s.wind_direction, s.local_time, s.ops_alert, s.captured_at, s.loaded_at,
       s.source_url
FROM _stage_observations AS s
WHERE NOT EXISTS (
    SELECT 1 FROM weather_observations AS o
    WHERE o.city_id = s.city_id AND o.captured_at = s.captured_at
);
"""

INSERT_SUMMARY = """
INSERT OR IGNORE INTO region_summary
    (snapshot_at, region, city_count, avg_temp_c, min_temp_c, max_temp_c,
     avg_wind_mph, cold_risk, heat_risk, wind_risk, normal)
SELECT snapshot_at, region, city_count, avg_temp_c, min_temp_c, max_temp_c,
       avg_wind_mph, cold_risk, heat_risk, wind_risk, normal
FROM _stage_summary;
"""

NUMERIC_COLUMNS = ["temp_f", "temp_c", "wind_mph", "utc_offset_hours"]
TEXT_COLUMNS = [
    "city", "country", "region", "condition_raw", "condition", "wind_status",
    "wind_direction", "local_time", "local_time_raw", "timezone_raw", "timezone",
    "ops_alert", "city_url", "scraped_at", "source_url",
]

ALERT_COLUMNS = {
    "Freezing/Cold Risk": "cold_risk",
    "Extreme Heat Risk": "heat_risk",
    "High Wind Risk": "wind_risk",
    "Normal": "normal",
}

OUTPUT_COLUMNS = [
    "city", "country", "region", "condition", "temp_f", "temp_c", "wind_mph",
    "wind_status", "wind_direction", "local_time", "timezone", "utc_offset_hours",
    "ops_alert", "city_url", "scraped_at", "captured_at", "source_url",
]


# --------------------------------------------------------------------------
# cleaning
# --------------------------------------------------------------------------

def normalize_timezone(tz):
    """'+09' -> 'UTC+09', 'UTC+5' -> 'UTC+05'."""
    if pd.isna(tz) or str(tz).strip() == "":
        return np.nan
    tz = str(tz).strip()
    if tz[0] in "+-":
        tz = f"UTC{tz}"
    match = re.fullmatch(r"UTC([+-])(\d{1,2})", tz)
    if match:
        sign, hours = match.groups()
        return f"UTC{sign}{int(hours):02d}"
    return tz


def timezone_to_offset(country, tz):
    """Resolve a timezone label to a numeric UTC offset, using country context."""
    if pd.isna(tz):
        return np.nan
    override = TZ_COUNTRY_OVERRIDES.get((country, tz))
    if override is not None:
        return override
    return TZ_OFFSETS.get(tz, np.nan)


def classify_ops_alert(row):
    alerts = []
    if pd.notna(row["temp_f"]) and row["temp_f"] <= 32:
        alerts.append("Freezing/Cold Risk")
    if pd.notna(row["temp_f"]) and row["temp_f"] >= 90:
        alerts.append("Extreme Heat Risk")
    if pd.notna(row["wind_mph"]) and row["wind_mph"] >= 25:
        alerts.append("High Wind Risk")
    return "; ".join(alerts) if alerts else "Normal"


def audit(df, label):
    """Print shape, missing values, duplicates, and malformed timezones."""
    print(f"\n=== {label} ===")
    print(f"Shape: {df.shape}")
    print(f"Missing values:\n{df.isna().sum().to_string()}")
    print(f"Duplicate rows: {df.duplicated().sum()}")
    print(f"Duplicate (city, country): {df.duplicated(subset=['city', 'country']).sum()}")

    tz_col = "timezone" if "timezone" in df.columns else "timezone_raw"
    tz = df[tz_col].dropna().astype(str).str.strip()
    tz = tz[tz != ""]
    malformed = tz.loc[~tz.str.fullmatch(r"[A-Za-z]+(?:[+-]\d{2})?")]
    print(f"Malformed timezone labels: {len(malformed)}")
    if len(malformed):
        print(malformed.value_counts().to_string())


def clean_data(df, batch=None):
    """Clean one raw scrape into the final observation shape."""
    df = df.copy()

    # 1. Trim whitespace and turn empty strings into NaN.
    for col in TEXT_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype("string").str.strip()
            df[col] = df[col].replace("", pd.NA)

    # 2. Drop rows without a city or country key.
    df = df.dropna(subset=["city", "country"])

    # 3. Drop exact duplicates and duplicate (city, country) pairs.
    df = df.drop_duplicates()
    df = df.drop_duplicates(subset=["city", "country"], keep="first")

    # 4. Drop rows with no usable weather data, keeping the city list for the log.
    condition = df["condition_raw"].astype(object).fillna("")
    temp_text = df["temp_raw"].astype(object).fillna("")
    unavailable = (
        condition.str.contains("Weather data unavailable", case=False, regex=False)
        | (temp_text == "")
        | temp_text.str.contains("Not available", case=False, regex=False)
    )
    dropped_cities = df.loc[unavailable, "city"].tolist()
    df = df.loc[~unavailable].copy()

    # 5. Resolve captured_at: the per-row scrape time when present, otherwise
    #    the batch id from the file name (legacy files without scraped_at).
    if "scraped_at" not in df.columns:
        df["scraped_at"] = pd.NA
    if "source_url" not in df.columns:
        df["source_url"] = cfg.SOURCE_URL
    fallback = (
        cfg.batch_id_to_iso(batch)
        if batch
        else cfg.utc_now().isoformat(timespec="seconds")
    )
    df["captured_at"] = df["scraped_at"].astype(object).where(
        df["scraped_at"].notna(), fallback
    )

    # 6. Extract numeric temperature (°F) and convert to °C.
    df["temp_f"] = pd.to_numeric(
        df["temp_raw"].astype(object).str.extract(r"(-?\d+\.?\d*)")[0],
        errors="coerce",
    )
    df["temp_c"] = ((df["temp_f"] - 32) * 5.0 / 9.0).round(1)

    # 7. Extract numeric wind speed (mph); '? Not available' becomes NaN.
    wind_text = df["wind_raw"].astype(object).fillna("")
    wind_text = wind_text.where(
        ~wind_text.str.contains("Not available", case=False, regex=False)
    )
    df["wind_mph"] = pd.to_numeric(
        wind_text.str.extract(r"(\d+\.?\d*)")[0], errors="coerce"
    )
    df["wind_status"] = np.where(df["wind_mph"].notna(), "Available", "Missing")

    # 8. Standardize wind direction ("From Northwest" -> "Northwest").
    df["wind_direction"] = (
        df["wind_dir_raw"]
        .astype(object)
        .fillna("")
        .str.replace(r"^From\s+", "", regex=True)
        .replace("", np.nan)
    )

    # 9. Normalize timezone labels and resolve numeric UTC offsets.
    df["timezone"] = df["timezone_raw"].apply(normalize_timezone)
    df["utc_offset_hours"] = df.apply(
        lambda row: timezone_to_offset(row["country"], row["timezone"]), axis=1
    )
    df["local_time"] = df["local_time_raw"].astype(object).replace("", np.nan)

    # 10. Map country to operational region and flag climate risks.
    df["region"] = df["country"].map(COUNTRY_TO_REGION).fillna("Other / Territories")
    df["ops_alert"] = df.apply(classify_ops_alert, axis=1)

    # 11. Keep the final columns and restore readable dtypes.
    df = df.rename(columns={"condition_raw": "condition"})
    for col in NUMERIC_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in OUTPUT_COLUMNS:
        if col not in NUMERIC_COLUMNS:
            df[col] = df[col].astype(object)

    df_clean = df[OUTPUT_COLUMNS]
    df_clean.attrs["dropped_cities"] = dropped_cities
    return df_clean


def build_region_summary(df):
    """Aggregate city counts, temperatures, wind speed, and alert counts per region."""
    summary = df.groupby("region").agg(
        city_count=("city", "count"),
        avg_temp_c=("temp_c", "mean"),
        min_temp_c=("temp_c", "min"),
        max_temp_c=("temp_c", "max"),
        avg_wind_mph=("wind_mph", "mean"),
    )

    alert_counts = (
        df.assign(ops_alert=df["ops_alert"].str.split("; "))
        .explode("ops_alert")
        .groupby(["region", "ops_alert"])
        .size()
        .unstack(fill_value=0)
    )

    for source, target in ALERT_COLUMNS.items():
        summary[target] = (
            alert_counts[source] if source in alert_counts.columns else 0
        )

    for col in ("avg_temp_c", "min_temp_c", "max_temp_c", "avg_wind_mph"):
        summary[col] = summary[col].round(2)

    return summary.reset_index()


# --------------------------------------------------------------------------
# warehouse
# --------------------------------------------------------------------------

def _stage(df, conn, name):
    """Write a DataFrame into a throwaway table so upserts stay set-based."""
    with warnings.catch_warnings():
        # pandas warns when given a raw sqlite3 connection; harmless here.
        warnings.simplefilter("ignore", UserWarning)
        df.to_sql(name, conn, if_exists="replace", index=False)


def ensure_schema(conn):
    """Create the schema, rebuilding it when an older version is on disk."""
    cursor = conn.cursor()
    version = cursor.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        # Idempotent: fills in any table or view added in the same version.
        cursor.executescript(SCHEMA)
        return
    if version > 0:
        print(f"Rebuilding database: schema v{version} -> v{SCHEMA_VERSION}")
    cursor.executescript(RESET_SQL)
    cursor.executescript(SCHEMA)
    cursor.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def save_to_sqlite(df, summary, input_rows, batch, source_file="", db_path=cfg.DB_PATH):
    """Append one batch to the warehouse and report what happened.

    Dimensions are upserted, observations are appended and deduplicated on
    (city_id, captured_at), and every attempt is logged in pipeline_runs.
    """
    loaded_at = cfg.utc_now().isoformat(timespec="seconds")
    cfg.ensure_dirs()
    inserted = 0
    total = 0

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        ensure_schema(conn)

        # One row per country; region is functionally dependent on country.
        region_per_country = df.groupby("country")["region"].nunique()
        if (region_per_country > 1).any():
            bad = region_per_country[region_per_country > 1].index.tolist()
            raise ValueError(f"Countries mapped to multiple regions: {bad}")

        # --- dimensions: insert only what is new, update what changed
        _stage(
            df[["country", "region"]].drop_duplicates(subset=["country"]),
            conn,
            "_stage_countries",
        )
        cursor.execute(INSERT_NEW_COUNTRIES)
        cursor.execute(UPDATE_COUNTRIES)

        country_ids = {
            country: country_id
            for country, country_id in cursor.execute(
                "SELECT country, country_id FROM countries"
            )
        }

        cities = df[["city", "country", "timezone", "utc_offset_hours", "city_url"]].copy()
        cities["country_id"] = cities["country"].map(country_ids)
        cities = cities[
            ["city", "country_id", "timezone", "utc_offset_hours", "city_url"]
        ].drop_duplicates(subset=["city", "country_id"])
        _stage(cities, conn, "_stage_cities")
        cursor.execute(INSERT_NEW_CITIES)
        cursor.execute(UPDATE_CITIES)

        city_ids = {
            (city, country_id): city_id
            for city_id, city, country_id in cursor.execute(
                "SELECT city_id, city, country_id FROM cities"
            )
        }

        # --- facts: append, deduplicated on (city_id, captured_at)
        observations = df.copy()
        observations["country_id"] = observations["country"].map(country_ids)
        observations["city_id"] = [
            city_ids[(row.city, row.country_id)] for row in observations.itertuples()
        ]
        observations["loaded_at"] = loaded_at
        observation_columns = [
            "city_id", "condition", "temp_f", "temp_c", "wind_mph", "wind_status",
            "wind_direction", "local_time", "ops_alert", "captured_at", "loaded_at",
            "source_url",
        ]

        before = cursor.execute("SELECT COUNT(*) FROM weather_observations").fetchone()[0]
        _stage(observations[observation_columns], conn, "_stage_observations")
        cursor.execute(INSERT_OBSERVATIONS)
        total = cursor.execute("SELECT COUNT(*) FROM weather_observations").fetchone()[0]
        inserted = total - before

        # --- per-batch region snapshot, keyed by the batch captured_at
        summary = summary.copy()
        summary["snapshot_at"] = observations["captured_at"].max()
        _stage(summary, conn, "_stage_summary")
        cursor.execute(INSERT_SUMMARY)

        # --- run log: append every attempt, including no-op reloads
        cursor.execute(
            "INSERT INTO pipeline_runs "
            "(batch_id, loaded_at, input_rows, output_rows, inserted_rows, "
            "source_file, db_file) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                batch or "",
                loaded_at,
                input_rows,
                len(df),
                inserted,
                str(source_file),
                str(db_path),
            ),
        )

        for name in (
            "_stage_countries", "_stage_cities", "_stage_observations", "_stage_summary"
        ):
            cursor.execute(f"DROP TABLE IF EXISTS {name}")
        conn.commit()
    finally:
        conn.close()

    return {"loaded_at": loaded_at, "inserted": inserted, "total": total}


def verify_database(db_path=cfg.DB_PATH):
    """Print row counts, batch history, and the latest region summary."""
    conn = sqlite3.connect(db_path)
    try:
        print("\n=== DATABASE VERIFICATION ===")
        for table in (
            "countries", "cities", "weather_observations", "region_summary", "pipeline_runs"
        ):
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {table:<22}{count:>5} rows")

        batches = conn.execute(
            "SELECT captured_at, COUNT(*) FROM weather_observations "
            "GROUP BY captured_at ORDER BY captured_at DESC"
        ).fetchall()
        print(f"\n  batches in weather_observations: {len(batches)}")
        for captured_at, rows in batches[:10]:
            print(f"    {captured_at}  {rows:>4} rows")

        print("\n  region_summary (latest snapshot):")
        rows = conn.execute(
            "SELECT region, city_count, avg_temp_c, min_temp_c, max_temp_c, "
            "avg_wind_mph, cold_risk, heat_risk, wind_risk, normal "
            "FROM region_summary WHERE snapshot_at = "
            "(SELECT MAX(snapshot_at) FROM region_summary) ORDER BY city_count DESC"
        ).fetchall()
        for row in rows:
            print("   ", row)

        print("\n  Sample joined rows (latest batch):")
        for row in conn.execute(
            "SELECT city, country, region, utc_offset_hours, temp_c, wind_mph, ops_alert "
            "FROM v_city_weather_latest ORDER BY city LIMIT 3"
        ):
            print("   ", row)
    finally:
        conn.close()


# --------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input_csv",
        nargs="?",
        help="raw scrape to clean (default: newest data/raw/raw_weather_*.csv)",
    )
    parser.add_argument("--db", default=str(cfg.DB_PATH), help="SQLite file to append to")
    parser.add_argument(
        "--no-load", action="store_true", help="only write the cleaned CSV"
    )
    args = parser.parse_args()

    cfg.ensure_dirs()
    input_csv = cfg.latest_raw_csv() if args.input_csv is None else args.input_csv
    if input_csv is None:
        raise FileNotFoundError(f"No raw_weather_*.csv found in {cfg.RAW_DIR}")

    batch = cfg.batch_id_from_path(input_csv) or cfg.batch_id()
    output_csv = cfg.CLEAN_DIR / f"cleaned_weather_{batch}.csv"

    df_raw = pd.read_csv(input_csv)
    audit(df_raw, "BEFORE CLEANING")

    df_clean = clean_data(df_raw, batch=batch)
    dropped = df_clean.attrs.get("dropped_cities", [])
    audit(df_clean, "AFTER CLEANING")

    df_clean.to_csv(output_csv, index=False, encoding="utf-8-sig")
    print(f"\nSaved {output_csv}")
    print(f"Rows: {len(df_raw)} -> {len(df_clean)}")
    print(f"Dropped {len(dropped)} cities without weather data: {dropped}")
    print(f"Unmapped timezone offsets: {df_clean['utc_offset_hours'].isna().sum()}")

    summary = build_region_summary(df_clean)
    print("\n=== REGION SUMMARY ===")
    print(summary.to_string(index=False))

    if args.no_load:
        return

    report = save_to_sqlite(
        df_clean,
        summary,
        input_rows=len(df_raw),
        batch=batch,
        source_file=input_csv,
        db_path=args.db,
    )
    print(
        f"\nLoaded batch {batch} into {args.db} at {report['loaded_at']}: "
        f"{report['inserted']} new rows ({report['total']} total)."
    )

    verify_database(args.db)


if __name__ == "__main__":
    main()
