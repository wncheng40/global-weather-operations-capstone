import numpy as np
import pandas as pd

import config as cfg

# (Countries not listed are automatically categorized as "Other / Island Territories")
COUNTRY_TO_REGION = {
    # North America
    "USA": "North America",
    "Canada": "North America",
    "Mexico": "North America",
    "Greenland": "North America",
    "Puerto Rico": "North America",
    "Cuba": "North America",
    "Jamaica": "North America",
    "Haiti": "North America",
    "Dominican Republic": "North America",
    "Bahamas": "North America",
    "Costa Rica": "North America",
    "Panama": "North America",
    "Guatemala": "North America",
    "Honduras": "North America",
    "El Salvador": "North America",
    "Nicaragua": "North America",
    "Belize": "North America",
    # South America
    "Brazil": "South America",
    "Argentina": "South America",
    "Chile": "South America",
    "Colombia": "South America",
    "Peru": "South America",
    "Venezuela": "South America",
    "Ecuador": "South America",
    "Bolivia": "South America",
    "Paraguay": "South America",
    "Uruguay": "South America",
    "Guyana": "South America",
    "Suriname": "South America",
    "French Guiana": "South America",
    # Europe
    "United Kingdom": "Europe",
    "Ireland": "Europe",
    "France": "Europe",
    "Germany": "Europe",
    "Italy": "Europe",
    "Spain": "Europe",
    "Portugal": "Europe",
    "Netherlands": "Europe",
    "Belgium": "Europe",
    "Switzerland": "Europe",
    "Austria": "Europe",
    "Sweden": "Europe",
    "Norway": "Europe",
    "Finland": "Europe",
    "Denmark": "Europe",
    "Poland": "Europe",
    "Czechia": "Europe",
    "Hungary": "Europe",
    "Romania": "Europe",
    "Bulgaria": "Europe",
    "Greece": "Europe",
    "Ukraine": "Europe",
    "Russia": "Europe",
    "Iceland": "Europe",
    "Estonia": "Europe",
    "Latvia": "Europe",
    "Lithuania": "Europe",
    "Croatia": "Europe",
    "Serbia": "Europe",
    "Slovenia": "Europe",
    "Slovakia": "Europe",
    "Belarus": "Europe",
    "Moldova": "Europe",
    "Albania": "Europe",
    "North Macedonia": "Europe",
    "Bosnia-Herzegovina": "Europe",
    "Montenegro": "Europe",
    "Kosovo": "Europe",
    "Luxembourg": "Europe",
    "Monaco": "Europe",
    "Malta": "Europe",
    "Cyprus": "Europe",
    "Andorra": "Europe",
    "Liechtenstein": "Europe",
    "San Marino": "Europe",
    "Vatican City State": "Europe",
    # Asia & Middle East
    "China": "Asia",
    "Hong Kong": "Asia",
    "Taiwan": "Asia",
    "Japan": "Asia",
    "South Korea": "Asia",
    "North Korea": "Asia",
    "India": "Asia",
    "Pakistan": "Asia",
    "Bangladesh": "Asia",
    "Sri Lanka": "Asia",
    "Nepal": "Asia",
    "Bhutan": "Asia",
    "Vietnam": "Asia",
    "Thailand": "Asia",
    "Malaysia": "Asia",
    "Singapore": "Asia",
    "Indonesia": "Asia",
    "Philippines": "Asia",
    "Myanmar": "Asia",
    "Cambodia": "Asia",
    "Laos": "Asia",
    "Brunei": "Asia",
    "Timor-Leste": "Asia",
    "Mongolia": "Asia",
    "Kazakhstan": "Asia",
    "Uzbekistan": "Asia",
    "Turkmenistan": "Asia",
    "Kyrgyzstan": "Asia",
    "Tajikistan": "Asia",
    "Afghanistan": "Asia",
    "Georgia": "Asia",
    "Armenia": "Asia",
    "Azerbaijan": "Asia",
    "Turkey": "Asia",
    "United Arab Emirates": "Asia",
    "Saudi Arabia": "Asia",
    "Qatar": "Asia",
    "Bahrain": "Asia",
    "Kuwait": "Asia",
    "Oman": "Asia",
    "Israel": "Asia",
    "Jordan": "Asia",
    "Lebanon": "Asia",
    "Syria": "Asia",
    "Iraq": "Asia",
    "Iran": "Asia",
    "Yemen": "Asia",
    # Oceania
    "Australia": "Oceania",
    "New Zealand": "Oceania",
    "Papua New Guinea": "Oceania",
    "Fiji": "Oceania",
    "Samoa": "Oceania",
    "Tonga": "Oceania",
    "Vanuatu": "Oceania",
    "Solomon Islands": "Oceania",
    "Micronesia": "Oceania",
    "Palau": "Oceania",
    "Kiribati": "Oceania",
    "Marshall Islands": "Oceania",
    "Nauru": "Oceania",
    "Tuvalu": "Oceania",
    # Africa
    "South Africa": "Africa",
    "Egypt": "Africa",
    "Nigeria": "Africa",
    "Kenya": "Africa",
    "Ethiopia": "Africa",
    "Ghana": "Africa",
    "Cote d'Ivoire (Ivory Coast)": "Africa",
    "Morocco": "Africa",
    "Algeria": "Africa",
    "Tunisia": "Africa",
    "Libya": "Africa",
    "Sudan": "Africa",
    "South Sudan": "Africa",
    "Tanzania": "Africa",
    "Uganda": "Africa",
    "Rwanda": "Africa",
    "Burundi": "Africa",
    "Congo Dem. Rep.": "Africa",
    "Congo": "Africa",
    "Cameroon": "Africa",
    "Gabon": "Africa",
    "Equatorial Guinea": "Africa",
    "Central African Republic": "Africa",
    "Chad": "Africa",
    "Niger": "Africa",
    "Mali": "Africa",
    "Burkina Faso": "Africa",
    "Senegal": "Africa",
    "Gambia": "Africa",
    "Guinea": "Africa",
    "Guinea-Bissau": "Africa",
    "Sierra Leone": "Africa",
    "Liberia": "Africa",
    "Togo": "Africa",
    "Benin": "Africa",
    "Mauritania": "Africa",
    "Angola": "Africa",
    "Zambia": "Africa",
    "Zimbabwe": "Africa",
    "Malawi": "Africa",
    "Mozambique": "Africa",
    "Namibia": "Africa",
    "Botswana": "Africa",
    "Eswatini": "Africa",
    "Lesotho": "Africa",
    "Madagascar": "Africa",
    "Mauritius": "Africa",
    "Seychelles": "Africa",
    "Comoros": "Africa",
    "Cabo Verde": "Africa",
    "Sao Tome and Principe": "Africa",
    "Djibouti": "Africa",
    "Eritrea": "Africa",
    "Somalia": "Africa",
}


def normalize_timezone(tz):
    if not tz:
        return np.nan
    tz = tz.strip()
    # 把純數字偏移如 "+09" 或 "+12" 統一補成 "UTC+09" / "UTC+12"，與 "UTC+5" 一致
    if tz.startswith(("+", "-")):
        return f"UTC{tz}"
    return tz


def classify_ops_alert(row):
    alerts = []
    if pd.notna(row["temp_f"]) and row["temp_f"] <= 32:
        alerts.append("Freezing/Cold Risk")
    if pd.notna(row["temp_f"]) and row["temp_f"] >= 90:
        alerts.append("Extreme Heat Risk")
    if pd.notna(row["wind_mph"]) and row["wind_mph"] >= 25:
        alerts.append("High Wind Risk")
    return "; ".join(alerts) if alerts else "Normal"


def clean_weather_data(input_csv=None, output_csv=None):
    """Clean one raw scrape and write data/clean/cleaned_weather_<batch>.csv.

    Defaults to the newest file in data/raw/ and reuses that file's batch id,
    so the raw and cleaned files of one scrape always share the same name.
    """
    cfg.ensure_dirs()
    input_csv = cfg.latest_raw_csv() if input_csv is None else input_csv
    if input_csv is None:
        raise FileNotFoundError(f"No raw_weather_*.csv found in {cfg.RAW_DIR}")

    batch = cfg.batch_id_from_path(input_csv) or cfg.batch_id()
    if output_csv is None:
        output_csv = cfg.CLEAN_DIR / f"cleaned_weather_{batch}.csv"

    df_raw = pd.read_csv(input_csv)

    print("=== BEFORE CLEANING ===")
    print(f"Raw shape: {df_raw.shape}")
    print("Missing values per column:\n", df_raw.isna().sum())

    df = df_raw.copy()

    # Older scrapes (before scraped_at existed) fall back to the batch id in
    # the file name, which is UTC to the minute.
    if "scraped_at" not in df.columns:
        df["scraped_at"] = cfg.batch_id_to_iso(batch)
    if "source_url" not in df.columns:
        df["source_url"] = cfg.SOURCE_URL

    # 1. Strip whitespace across string columns
    str_cols = [
        "city",
        "country",
        "condition_raw",
        "temp_raw",
        "wind_raw",
        "wind_dir_raw",
        "local_time_raw",
        "timezone_raw",
        "city_url",
        "scraped_at",
        "source_url",
    ]
    for col in str_cols:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str).str.strip()

    # 2. Remove duplicate city-country entries
    df = df.drop_duplicates(subset=["city", "country"], keep="first")

    # 3. Drop rows with completely unavailable weather data (no temperature/condition)
    unavailable_mask = (
        df["condition_raw"].str.contains("Weather data unavailable", case=False, na=False)
        | (df["temp_raw"] == "")
        | df["temp_raw"].str.contains("Not available", case=False, na=False)
    )
    dropped_cities = df.loc[unavailable_mask, "city"].tolist()
    df = df.loc[~unavailable_mask].copy()

    # 4. Extract numeric temperature (°F) and convert to °C
    df["temp_f"] = (
        df["temp_raw"]
        .str.extract(r"(-?\d+\.?\d*)")[0]
        .astype(float)
    )
    df["temp_c"] = ((df["temp_f"] - 32) * 5.0 / 9.0).round(1)

    # 5. Extract numeric wind speed (mph); keep row as NaN if missing or "? Not available"
    df["wind_mph"] = (
        df["wind_raw"]
        .replace(r".*Not available.*", np.nan, regex=True)
        .str.extract(r"(\d+\.?\d*)")[0]
        .astype(float)
    )
    df["wind_status"] = np.where(df["wind_mph"].notna(), "Available", "Missing")

    # 6. Standardize wind direction (e.g., "From Northwest" -> "Northwest", empty -> NaN)
    df["wind_direction"] = (
        df["wind_dir_raw"]
        .str.replace(r"^From\s+", "", regex=True)
        .replace("", np.nan)
    )

    # 7. Normalize timezone (e.g., "+09" -> "UTC+09") and map country to operational region
    df["timezone"] = df["timezone_raw"].apply(normalize_timezone)
    df["local_time"] = df["local_time_raw"].replace("", np.nan)
    df["region"] = df["country"].map(COUNTRY_TO_REGION).fillna("Other / Territories")

    # 8. Add operational & logistics climate risk flag
    df["ops_alert"] = df.apply(classify_ops_alert, axis=1)

    # 9. Select and reorder final columns
    df_clean = df[
        [
            "city",
            "country",
            "region",
            "condition_raw",
            "temp_f",
            "temp_c",
            "wind_mph",
            "wind_status",
            "wind_direction",
            "local_time",
            "timezone",
            "ops_alert",
            "city_url",
            "scraped_at",
            "source_url",
        ]
    ].rename(columns={"condition_raw": "condition"})

    df_clean.to_csv(output_csv, index=False, encoding="utf-8-sig")
    print(f"\nSaved cleaned data to {output_csv}")

    print("\n=== AFTER CLEANING ===")
    print(f"Cleaned shape: {df_clean.shape}")
    print(f"Dropped {len(dropped_cities)} cities without weather data: {dropped_cities}")
    print("Remaining missing values:\n", df_clean.isna().sum())
    print("\nRegional Breakdown:\n", df_clean["region"].value_counts())
    print("\nOperational Alert Summary:\n", df_clean["ops_alert"].value_counts())
    print("\nSample cleaned rows:\n", df_clean.head(5))

    return df_clean


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input_csv",
        nargs="?",
        help="raw scrape to clean (default: newest data/raw/raw_weather_*.csv)",
    )
    args = parser.parse_args()
    clean_weather_data(input_csv=args.input_csv)