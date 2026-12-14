"""Clean one stage-1 CSV and append it to the SQLite warehouse.

Pipeline:
    data/raw/raw_weather_<batch>.csv
        -> clean_weather.py
    data/clean/cleaned_weather_<batch>.csv
        -> clean_md_weather.py
    data/clean/cleaned_weather_v2_<batch>.csv + data/weather.db

Each run appends to the warehouse. Nothing is dropped, and re-loading the
same batch is a no-op because (city_id, captured_at) is unique.

Usage:
    python clean_md_weather.py [cleaned_csv]
"""

import re
import sqlite3
import warnings

import numpy as np
import pandas as pd

import config as cfg

DB_PATH = cfg.DB_PATH
SCHEMA_VERSION = 2

# Timezone abbreviation -> UTC offset in hours.
TZ_OFFSETS = {
    "ACDT": 10.5, "ACST": 9.5, "ACT": -5.0, "ACWST": 8.75, "AEDT": 11.0,
    "AEST": 10.0, "AFT": 4.5, "AKST": -9.0, "ANAT": 12.0, "AQTT": 5.0,
    "ART": -3.0, "AWST": 8.0, "AZOT": -1.0, "AZT": 4.0, "AoE": -12.0,
    "BNT": 8.0, "BOT": -4.0, "BRT": -3.0, "BTT": 6.0, "CAT": 2.0,
    "CET": 1.0, "CHADT": 13.75, "CKT": -10.0, "CLST": -3.0, "COT": -5.0,
    "CST": -6.0, "CVT": -1.0, "ChST": 10.0, "EASST": -5.0, "EAT": 3.0,
    "ECT": -5.0, "EEST": 3.0, "EET": 2.0, "EST": -5.0, "FJT": 12.0,
    "FKST": -3.0, "GALT": -6.0, "GET": 4.0, "GFT": -3.0, "GILT": 12.0,
    "GMT": 0.0, "GST": 4.0, "GYT": -4.0, "HKT": 8.0, "HOVT": 7.0,
    "HST": -10.0, "ICT": 7.0, "IOT": 6.0, "IRKT": 8.0, "JST": 9.0,
    "KGT": 6.0, "KRAT": 7.0, "KST": 9.0, "LINT": 14.0, "MAGT": 12.0,
    "MMT": 6.5, "MSK": 3.0, "MST": -7.0, "MUT": 4.0, "MVT": 5.0,
    "MYT": 8.0, "NCT": 11.0, "NOVT": 7.0, "NPT": 5.75, "NRT": 12.0,
    "NST": -3.5, "NUT": -11.0, "NZDT": 13.0, "OMST": 6.0, "ORAT": 5.0,
    "PET": -5.0, "PETT": 12.0, "PGT": 10.0, "PHST": 8.0, "PKT": 5.0,
    "PONT": 11.0, "PST": -8.0, "PYT": -4.0, "RET": 4.0, "SAKT": 11.0,
    "SAMT": 4.0, "SAST": 2.0, "SBT": 11.0, "SCT": 4.0, "SGT": 8.0,
    "SRET": 11.0, "SRT": -3.0, "SST": -11.0, "TAHT": -10.0, "TFT": 5.0,
    "TJT": 5.0, "TKT": 13.0, "TLT": 9.0, "TMT": 5.0, "TOT": 13.0,
    "TRT": 3.0, "TVT": 12.0, "ULAT": 8.0, "UTC+05": 5.0, "UTC+09": 9.0,
    "UTC+12": 12.0, "UYT": -3.0, "UZT": 5.0, "VET": -4.0, "VLAT": 10.0,
    "VUT": 11.0, "WAKT": 12.0, "WAT": 1.0, "WET": 0.0, "WIB": 7.0,
    "WIT": 9.0, "WITA": 8.0, "YAKT": 9.0, "YEKT": 5.0,
}

# Abbreviations reused by different countries with different offsets.
TZ_COUNTRY_OVERRIDES = {
    ("Armenia", "AMT"): 4.0,
    ("Brazil", "AMT"): -4.0,
    ("Bangladesh", "BST"): 6.0,
    ("Cuba", "CDT"): -4.0,
    ("China", "CST"): 8.0,
    ("Taiwan", "CST"): 8.0,
    ("South Georgia/Sandwich Is.", "GST"): -2.0,
    ("India", "IST"): 5.5,
    ("Sri Lanka", "IST"): 5.5,
    ("Israel", "IST"): 2.0,
    ("Bahrain", "AST"): 3.0,
    ("Kuwait", "AST"): 3.0,
    ("Qatar", "AST"): 3.0,
    ("Saudi Arabia", "AST"): 3.0,
    ("Yemen", "AST"): 3.0,
    ("Canada", "AST"): -4.0,
    ("Bermuda", "AST"): -4.0,
    ("Greenland", "AST"): -4.0,
    ("Puerto Rico", "AST"): -4.0,
    ("Dominican Republic", "AST"): -4.0,
    ("Antigua and Barbuda", "AST"): -4.0,
    ("Barbados", "AST"): -4.0,
    ("Dominica", "AST"): -4.0,
    ("Grenada", "AST"): -4.0,
    ("Guadeloupe", "AST"): -4.0,
    ("Martinique", "AST"): -4.0,
    ("Saint Kitts and Nevis", "AST"): -4.0,
    ("Saint Lucia", "AST"): -4.0,
    ("Saint Vincent and Grenadines", "AST"): -4.0,
    ("Trinidad and Tobago", "AST"): -4.0,
    ("Samoa", "WST"): 13.0,
    ("Greenland", "WGT"): -2.0,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS countries (
    country_id INTEGER PRIMARY KEY AUTOINCREMENT,
    country    TEXT NOT NULL UNIQUE,
    region     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cities (
    city_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    city             TEXT NOT NULL,
    country_id       INTEGER NOT NULL REFERENCES countries (country_id),
    timezone         TEXT,
    utc_offset_hours REAL,
    city_url         TEXT,
    UNIQUE (city, country_id)
);

CREATE TABLE IF NOT EXISTS weather_observations (
    obs_id         INTEGER PRIMARY KEY AUTOINCREMENT,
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

UPSERT_COUNTRIES = """
INSERT INTO countries (country, region)
SELECT country, region FROM _stage_countries WHERE 1
ON CONFLICT (country) DO UPDATE SET region = excluded.region;
"""

UPSERT_CITIES = """
INSERT INTO cities (city, country_id, timezone, utc_offset_hours, city_url)
SELECT city, country_id, timezone, utc_offset_hours, city_url
FROM _stage_cities WHERE 1
ON CONFLICT (city, country_id) DO UPDATE SET
    timezone         = excluded.timezone,
    utc_offset_hours = excluded.utc_offset_hours,
    city_url         = excluded.city_url;
"""

INSERT_OBSERVATIONS = """
INSERT OR IGNORE INTO weather_observations
    (city_id, condition, temp_f, temp_c, wind_mph, wind_status,
     wind_direction, local_time, ops_alert, captured_at, loaded_at, source_url)
SELECT city_id, condition, temp_f, temp_c, wind_mph, wind_status,
       wind_direction, local_time, ops_alert, captured_at, loaded_at, source_url
FROM _stage_observations;
"""

INSERT_SUMMARY = """
INSERT OR IGNORE INTO region_summary
    (snapshot_at, region, city_count, avg_temp_c, min_temp_c, max_temp_c,
     avg_wind_mph, cold_risk, heat_risk, wind_risk, normal)
SELECT snapshot_at, region, city_count, avg_temp_c, min_temp_c, max_temp_c,
       avg_wind_mph, cold_risk, heat_risk, wind_risk, normal
FROM _stage_summary;
"""

NUMERIC_COLUMNS = ["temp_f", "temp_c", "wind_mph"]
TEXT_COLUMNS = [
    "city", "country", "region", "condition", "wind_status",
    "wind_direction", "local_time", "timezone", "ops_alert", "city_url",
    "scraped_at", "source_url",
]

ALERT_COLUMNS = {
    "Freezing/Cold Risk": "cold_risk",
    "Extreme Heat Risk": "heat_risk",
    "High Wind Risk": "wind_risk",
    "Normal": "normal",
}


def normalize_timezone(tz):
    """Zero-pad UTC offsets: 'UTC+5' -> 'UTC+05'."""
    if pd.isna(tz) or str(tz).strip() == "":
        return np.nan
    tz = str(tz).strip()
    match = re.fullmatch(r"UTC([+-])(\d{1,2})", tz)
    if match:
        sign, hours = match.groups()
        return f"UTC{sign}{int(hours):02d}"
    return tz


def timezone_to_offset(country, tz):
    """Resolve a timezone label to a numeric UTC offset, using country context."""
    if pd.isna(tz) or str(tz).strip() == "":
        return np.nan
    override = TZ_COUNTRY_OVERRIDES.get((country, tz))
    if override is not None:
        return override
    return TZ_OFFSETS.get(tz, np.nan)


def audit(df, label):
    """Print shape, missing values, duplicates, and malformed timezones."""
    print(f"\n=== {label} ===")
    print(f"Shape: {df.shape}")
    print(f"Missing values:\n{df.isna().sum().to_string()}")
    print(f"Duplicate rows: {df.duplicated().sum()}")
    print(f"Duplicate (city, country): {df.duplicated(subset=['city', 'country']).sum()}")
    malformed_tz = df["timezone"].dropna().loc[
        ~df["timezone"].dropna().str.fullmatch(r"[A-Za-z]+(?:[+-]\d{2})?")
    ]
    print(f"Malformed timezone labels: {len(malformed_tz)}")
    if len(malformed_tz):
        print(malformed_tz.value_counts().to_string())


def clean_data(df, batch=None):
    """Clean missing, duplicate, and malformed entries."""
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

    # 4. Resolve captured_at: the per-row scrape time when present, otherwise
    #    the batch id from the file name (legacy files without scraped_at).
    if "scraped_at" not in df.columns:
        df["scraped_at"] = pd.NA
    fallback = (
        cfg.batch_id_to_iso(batch)
        if batch
        else cfg.utc_now().isoformat(timespec="seconds")
    )
    df["captured_at"] = df["scraped_at"].astype(object).where(
        df["scraped_at"].notna(), fallback
    )

    # 5. Coerce numeric columns; malformed values become NaN.
    for col in NUMERIC_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # 6. Keep missing wind as NaN but make wind_status consistent.
    df["wind_status"] = np.where(df["wind_mph"].notna(), "Available", "Missing")

    # 7. Normalize timezone labels and resolve numeric UTC offsets.
    df["timezone"] = df["timezone"].apply(normalize_timezone)
    df["utc_offset_hours"] = df.apply(
        lambda row: timezone_to_offset(row["country"], row["timezone"]), axis=1
    )

    # 8. Fill missing categorical labels with sensible defaults.
    df["region"] = df["region"].fillna("Other / Territories")
    df["ops_alert"] = df["ops_alert"].fillna("Normal")

    # 9. Restore readable text dtypes.
    for col in TEXT_COLUMNS + ["captured_at"]:
        if col in df.columns:
            df[col] = df[col].astype(object)

    return df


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
        if source in alert_counts.columns:
            summary[target] = alert_counts[source]
        else:
            summary[target] = 0

    for col in ("avg_temp_c", "min_temp_c", "max_temp_c", "avg_wind_mph"):
        summary[col] = summary[col].round(2)

    return summary.reset_index()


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


def save_to_sqlite(df, summary, input_rows, batch, source_file="", db_path=DB_PATH):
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

        # --- dimensions: upsert so re-runs update attributes without duplicating
        _stage(
            df[["country", "region"]].drop_duplicates(subset=["country"]),
            conn,
            "_stage_countries",
        )
        cursor.execute(UPSERT_COUNTRIES)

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
        cursor.execute(UPSERT_CITIES)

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
        if "source_url" not in observations.columns:
            observations["source_url"] = cfg.SOURCE_URL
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


def verify_database(db_path=DB_PATH):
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
            "SELECT captured_at, COUNT(*) AS rows "
            "FROM weather_observations GROUP BY captured_at "
            "ORDER BY captured_at DESC"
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


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input_csv",
        nargs="?",
        help="stage-1 file to load (default: newest data/clean/cleaned_weather_*.csv)",
    )
    parser.add_argument("--db", default=str(DB_PATH), help="SQLite file to write")
    args = parser.parse_args()

    cfg.ensure_dirs()
    input_csv = cfg.latest_clean_csv() if args.input_csv is None else args.input_csv
    if input_csv is None:
        raise FileNotFoundError(f"No cleaned_weather_*.csv found in {cfg.CLEAN_DIR}")

    batch = cfg.batch_id_from_path(input_csv) or cfg.batch_id()
    output_csv = cfg.CLEAN_DIR / f"cleaned_weather_v2_{batch}.csv"

    df_raw = pd.read_csv(input_csv)
    audit(df_raw, "BEFORE CLEANING")

    df_clean = clean_data(df_raw, batch=batch)
    audit(df_clean, "AFTER CLEANING")

    df_clean.to_csv(output_csv, index=False, encoding="utf-8-sig")
    print(f"\nSaved cleaned data to {output_csv}")
    print(f"Rows: {len(df_raw)} -> {len(df_clean)}")
    print(f"Unmapped timezone offsets: {df_clean['utc_offset_hours'].isna().sum()}")

    summary = build_region_summary(df_clean)
    print("\n=== REGION SUMMARY ===")
    print(summary.to_string(index=False))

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