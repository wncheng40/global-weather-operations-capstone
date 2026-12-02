import time
import pandas as pd
from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager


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
    url="https://www.timeanddate.com/weather/?low=some",
    output_csv="raw_weather.csv",
):
    driver = webdriver.Chrome(service=ChromeService(ChromeDriverManager().install()))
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
            })

        df_raw = pd.DataFrame(raw_records)
        df_raw.to_csv(output_csv, index=False, encoding="utf-8-sig")
        print(f"Scraped {len(df_raw)} rows into {output_csv}")
        print(df_raw[["city", "temp_raw", "wind_raw", "wind_dir_raw", "local_time_raw", "timezone_raw"]].head(5))
        return df_raw

    finally:
        driver.quit()


if __name__ == "__main__":
    scrape_world_weather()
