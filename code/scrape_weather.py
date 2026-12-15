"""Scrape live world weather from timeanddate.com into data/raw/.

One call = one immutable CSV named with a UTC batch id, so earlier scrapes
are never overwritten.

Usage:
    python scrape_weather.py [--batch 2026-12-14_0416] [--headless]
"""

import os
import time
from pathlib import Path

import pandas as pd
from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

import config as cfg


def get_first_text(row, selector, attr=None):
    matches = row.find_elements(By.CSS_SELECTOR, selector)
    if not matches:
        return ""
    el = matches[0]
    if attr:
        return (el.get_attribute(attr) or "").strip()
    return (el.text or el.get_attribute("textContent") or "").strip()


def get_condition(row):
    cond_text = get_first_text(row, "td.tad-weather-table__condition-cell")
    if cond_text:
        return cond_text

    tooltips = row.find_elements(By.CSS_SELECTOR, "[data-tooltip]")
    for tip in tooltips:
        val = (tip.get_attribute("data-tooltip") or "").strip()
        if val:
            return val

    if "Weather data unavailable" in (row.get_attribute("textContent") or ""):
        return "Weather data unavailable"

    return ""


def enable_timezone_column(driver):
    """Open the table settings menu and check the 4th option (Time zone)."""
    try:
        # 1. click settings button
        settings_btn = WebDriverWait(driver, 5).until(
            EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "div.tad-weather-table-settings > button")
            )
        )
        driver.execute_script("arguments[0].click();", settings_btn)
        time.sleep(0.5)

        # 2. click the 4th option (Time zone)
        tz_label = WebDriverWait(driver, 5).until(
            EC.presence_of_element_located(
                (
                    By.CSS_SELECTOR,
                    "div.tad-weather-table-settings > section div.tad-weather-table-settings__checkbox-list > label:nth-child(4)",
                )
            )
        )
        driver.execute_script("arguments[0].click();", tz_label)

        # 3. wait for the timezone span to render
        WebDriverWait(driver, 5).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "span.tad-weather-table__row-time-zone")
            )
        )
        time.sleep(0.5)
    except Exception as e:
        print(f"Note: Could not enable time zone column ({e})")


def scrape_world_weather(
    url=cfg.SOURCE_URL,
    output_csv=None,
    headless=None,
):
    """Scrape the live table and drop one immutable CSV into data/raw/.

    Each call writes a new file named with a UTC batch id, so previous scrapes
    are never overwritten. Set WEATHER_HEADLESS=1 (or headless=True) to run
    without opening a visible browser window, which scheduled runs need.
    """
    cfg.ensure_dirs()
    if headless is None:
        headless = os.environ.get("WEATHER_HEADLESS", "0") == "1"
    scraped_at = cfg.utc_now()
    if output_csv is None:
        output_csv = cfg.RAW_DIR / f"raw_weather_{cfg.batch_id(scraped_at)}.csv"
    output_csv = Path(output_csv)

    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1600,2400")
        options.add_argument("--disable-gpu")

    driver = webdriver.Chrome(
        service=ChromeService(ChromeDriverManager().install()), options=options
    )
    raw_records = []

    try:
        driver.get(url)
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "tbody tr"))
        )
        time.sleep(1)

        # auto-tick Time zone column to render span.tad-weather-table__row-time-zone
        enable_timezone_column(driver)

        rows = driver.find_elements(By.CSS_SELECTOR, "tbody tr")

        for row in rows:
            city = get_first_text(row, "td.tad-weather-table__city-cell")
            if not city:
                continue

            city_url = get_first_text(row, "td.tad-weather-table__city-cell a", attr="href")
            country = get_first_text(row, "td.tad-weather-table__country-cell")
            condition = get_condition(row)
            temp_raw = get_first_text(row, "td.tad-weather-table__temperature-cell")
            wind_raw = get_first_text(row, "td.tad-weather-table__wind-cell")
            wind_dir_raw = get_first_text(
                row, "td.tad-weather-table__wind-cell svg title", attr="textContent"
            )
            local_time_raw = get_first_text(
                row, "span.tad-weather-table__row-time-value", attr="textContent"
            )
            timezone_raw = get_first_text(
                row, "span.tad-weather-table__row-time-zone", attr="textContent"
            )
            # fallback: if span structure is adjusted, still retain the whole time cell text
            time_cell_raw = get_first_text(row, "td.tad-weather-table__time-cell")

            raw_records.append({
                "city": city,
                "country": country,
                "condition_raw": condition,
                "temp_raw": temp_raw,
                "wind_raw": wind_raw,
                "wind_dir_raw": wind_dir_raw,
                "local_time_raw": local_time_raw or time_cell_raw,
                "timezone_raw": timezone_raw,
                "city_url": city_url,
                "scraped_at": scraped_at.isoformat(timespec="seconds"),
                "source_url": url,
            })

        df_raw = pd.DataFrame(raw_records)
        if df_raw.empty:
            raise RuntimeError(
                f"No rows scraped from {url}. Leaving no file behind so the "
                "pipeline fails loudly instead of loading an empty batch."
            )
        df_raw.to_csv(output_csv, index=False, encoding="utf-8-sig")
        print(f"Scraped {len(df_raw)} rows into {output_csv}")
        print(df_raw[["city", "temp_raw", "wind_raw", "wind_dir_raw", "local_time_raw", "timezone_raw"]].head(5))
        return output_csv

    finally:
        driver.quit()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--batch",
        help="UTC batch id for the output name, e.g. 2026-12-14_0416 (default: now)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="run Chrome without a window (also via WEATHER_HEADLESS=1)",
    )
    args = parser.parse_args()

    output = cfg.RAW_DIR / f"raw_weather_{args.batch or cfg.batch_id()}.csv"
    scrape_world_weather(output_csv=output, headless=args.headless or None)
