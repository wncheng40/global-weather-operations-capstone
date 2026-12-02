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
├── raw_weather.csv       # Raw scraped weather dataset
└── cleaned_weather.csv   # Cleaned and standardized dataset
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

## Future Roadmap
- **Database Storage (SQLite):** Load `cleaned_weather.csv` into a normalized SQLite database (`weather.db`) for persistent storage and historical tracking.
- **CLI Query Tool:** Build a command-line interface to filter cities by region, temperature thresholds, wind speeds, or operational alerts.
- **Interactive Dashboard (Streamlit):** Develop a Streamlit web app with interactive filters and visualizations to explore regional weather patterns and logistics risk hotspots.