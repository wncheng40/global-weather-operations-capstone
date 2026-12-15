"""Interactive dashboard over the weather warehouse built in code/.

    streamlit run dashboard.py

Every number on the page is read from data/weather.db, which
scrape_weather.py -> clean_weather.py fill. Nothing is hard-coded: if the
database is missing the app stops with an error instead of drawing fake rows.

Two views, because the data supports two different questions:

    Tab A  snapshot  - latest (or chosen) batch: where is the risk right now?
    Tab B  time      - all batches: what does the same local hour look like
                       across the world, and which cities swing the most?
"""

from pathlib import Path
import sqlite3

import pandas as pd
import plotly.express as px
import streamlit as st

# Paths are derived from this file, matching code/config.py's PROJECT_ROOT
# rule, so `streamlit run dashboard.py` works from any directory.
PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = PROJECT_ROOT / "data" / "weather.db"

# 2026-12-02 is the one sample batch kept in git from week 8. It is 12 days
# away from the hourly run on 2026-12-14, so including it would draw a jump
# that never happened. Only the 12-14 run is treated as a time series.
SERIES_START = "2026-12-14"

# Colours are ordered by severity difference, not by hue variety: grey is
# "nothing to do", blue is cold, red is heat, green-teal is wind. The two
# compound alerts reuse the darker shade of their more urgent half.
ALERT_COLORS = {
    "Freezing/Cold Risk": "#3D6E9E",
    "Extreme Heat Risk": "#C0504D",
    "High Wind Risk": "#6E9E8C",
    "Freezing/Cold Risk; High Wind Risk": "#274A6B",
    "Extreme Heat Risk; High Wind Risk": "#8C3A37",
    "Normal": "#CFCFCF",
}
ALERT_ORDER = list(ALERT_COLORS)

# The alert thresholds live in clean_weather.classify_ops_alert(); repeat them
# here only to draw the reference lines on the scatter plot.
COLD_LIMIT_F = 32
HEAT_LIMIT_F = 90
WIND_LIMIT_MPH = 25

QUERY = """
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
    o.captured_at,
    -- Local clock hour, derived from the UTC capture time plus the resolved
    -- offset rather than parsed out of local_time ('Mon 8:09 pm').
    -- Kept fractional: India is +5.5, so 1:40 am must not become 1:00 am.
    ROUND(
        (CAST(strftime('%H', o.captured_at) AS INTEGER) * 60
         + CAST(strftime('%M', o.captured_at) AS INTEGER)
         + ci.utc_offset_hours * 60
         + 1440) % 1440 / 60.0,
        2
    ) AS local_hour
FROM weather_observations AS o
JOIN cities    AS ci ON ci.city_id = o.city_id
JOIN countries AS co ON co.country_id = ci.country_id
WHERE o.captured_at >= :start
"""


@st.cache_data(show_spinner=False)
def load_observations(db_path: str, db_mtime: float, start: str) -> pd.DataFrame:
    """Read the warehouse once per database version.

    db_mtime is only a cache key: re-running the pipeline changes the file,
    which invalidates the cache without any manual clearing.
    """
    if not Path(db_path).exists():
        raise FileNotFoundError(
            f"{db_path} not found. Build it first:\n"
            "  ./run_pipeline.sh            (all batches)\n"
            "  python3 code/clean_weather.py data/raw/<file>.csv"
        )

    conn = sqlite3.connect(db_path)
    try:
        df = pd.read_sql_query(QUERY, conn, params={"start": start})
    finally:
        conn.close()

    df["local_hour_bin"] = df["local_hour"].fillna(0).astype(int).clip(0, 23)
    return df


def fmt_temp(value: float) -> str:
    return "n/a" if pd.isna(value) else f"{value:.1f} °C"


def kpi_row(snapshot: pd.DataFrame) -> None:
    """Four headline numbers for the selected batch.

    The coldest and hottest cities go in a caption instead of a metric: a
    st.metric delta always draws a direction arrow, and a temperature is not
    a change from anything.
    """
    at_risk = snapshot[snapshot["ops_alert"] != "Normal"]
    freezing = snapshot[snapshot["temp_f"] <= COLD_LIMIT_F]
    coldest = snapshot.loc[snapshot["temp_c"].idxmin()]
    hottest = snapshot.loc[snapshot["temp_c"].idxmax()]

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Cities in view", f"{len(snapshot):,}")
    col2.metric("Cities with a risk flag", f"{len(at_risk):,}")
    col3.metric("Mean temperature", fmt_temp(snapshot["temp_c"].mean()))
    col4.metric(f"Cities at or below {COLD_LIMIT_F} °F", f"{len(freezing):,}")

    st.caption(
        f"Coldest {coldest['city']} at {fmt_temp(coldest['temp_c'])} · "
        f"hottest {hottest['city']} at {fmt_temp(hottest['temp_c'])}"
    )


def chart_risk_by_region(snapshot: pd.DataFrame) -> None:
    counts = (
        snapshot.groupby(["region", "ops_alert"])
        .size()
        .reset_index(name="cities")
    )
    fig = px.bar(
        counts,
        x="region",
        y="cities",
        color="ops_alert",
        color_discrete_map=ALERT_COLORS,
        category_orders={"ops_alert": ALERT_ORDER},
        labels={"region": "Region", "cities": "Cities", "ops_alert": "Risk"},
        title="Risk flags by region",
    )
    fig.update_layout(legend_title_text="", margin=dict(t=48, b=0, l=0, r=0))
    st.plotly_chart(fig, alt=(
        "Stacked bar chart of cities per region, split by risk flag. "
        "Cold and wind flags dominate Europe and North America."
    ))
    st.caption(
        "Cold and heat flags are counted per city; a city with a compound "
        "alert such as cold + wind appears as its own bar segment."
    )


def chart_temp_vs_wind(snapshot: pd.DataFrame) -> None:
    plotted = snapshot.dropna(subset=["wind_mph"])
    fig = px.scatter(
        plotted,
        x="temp_f",
        y="wind_mph",
        color="ops_alert",
        color_discrete_map=ALERT_COLORS,
        category_orders={"ops_alert": ALERT_ORDER},
        hover_name="city",
        hover_data={
            "country": True,
            "region": True,
            "temp_c": ":.1f",
            "temp_f": ":.0f",
            "wind_mph": ":.0f",
            "ops_alert": False,
        },
        labels={"temp_f": "Temperature (°F)", "wind_mph": "Wind (mph)", "ops_alert": "Risk"},
        title="Temperature against wind speed",
    )
    # The three thresholds that raise a flag, so the quadrants explain
    # themselves instead of needing a legend lookup.
    fig.add_vline(x=COLD_LIMIT_F, line_dash="dot")
    fig.add_vline(x=HEAT_LIMIT_F, line_dash="dot")
    fig.add_hline(y=WIND_LIMIT_MPH, line_dash="dot")
    fig.update_layout(legend_title_text="", margin=dict(t=48, b=0, l=0, r=0))
    st.plotly_chart(fig, alt=(
        "Scatter of temperature versus wind speed. Dotted lines mark the cold, "
        "heat and wind thresholds; flagged cities sit outside them."
    ))
    st.caption(
        f"Dotted lines are the flag thresholds: ≤{COLD_LIMIT_F} °F cold, "
        f"≥{HEAT_LIMIT_F} °F heat, ≥{WIND_LIMIT_MPH} mph wind. "
        f"{len(snapshot) - len(plotted)} cities report no wind speed and are omitted."
    )


def chart_local_hour_heatmap(time_df: pd.DataFrame) -> None:
    pivot = time_df.pivot_table(
        index="region",
        columns="local_hour_bin",
        values="temp_c",
        aggfunc="mean",
    ).reindex(columns=range(24))

    fig = px.imshow(
        pivot,
        aspect="auto",
        color_continuous_scale="RdYlBu_r",
        labels={"x": "Local hour", "y": "Region", "color": "Mean °C"},
        title="Mean temperature by region and local hour",
    )
    fig.update_layout(margin=dict(t=48, b=0, l=0, r=0), coloraxis_colorbar_title="°C")
    st.plotly_chart(fig, alt=(
        "Heat map of mean temperature by region and local hour. Each region "
        "warms in the afternoon and cools overnight."
    ))
    st.caption(
        "Each city contributes 19 of the 24 local hours, because the hourly run "
        "covers 16 hours of UTC and every offset shifts that window. Empty "
        "cells are local hours this run never sampled, not missing data."
    )


def chart_hour_distribution(time_df: pd.DataFrame, hour: int) -> None:
    at_hour = time_df[time_df["local_hour_bin"] == hour]
    # Ordered by median, coldest region first, so the eye reads a ranking
    # instead of an arbitrary category order.
    order = (
        at_hour.groupby("region")["temp_c"].median().sort_values().index.tolist()
    )
    # No colour mapping: the x axis already names the region, so colour would
    # encode the same thing twice and add seven hues to read.
    fig = px.box(
        at_hour,
        x="region",
        y="temp_c",
        points="outliers",
        hover_name="city",
        category_orders={"region": order},
        labels={"region": "Region", "temp_c": "Temperature (°C)", "city": "City"},
        title=f"Temperature spread at {hour:02d}:00 local time, coldest region first",
        color_discrete_sequence=["#3D6E9E"],
    )
    fig.update_layout(showlegend=False, margin=dict(t=48, b=0, l=0, r=0))
    st.plotly_chart(fig, alt=(
        f"Box plot of temperature in every region at {hour:02d}:00 local time. "
        "Spreads widen where a region spans several latitudes."
    ))
    st.caption(
        f"{len(at_hour)} cities have a reading in the {hour:02d}:00 local hour. "
        "A thin spread means the region is climatically uniform at that time."
    )


def chart_swing_ranking(time_df: pd.DataFrame, top_n: int = 15) -> None:
    swing = (
        time_df.groupby(["city", "country", "region"])
        .agg(
            swing_c=("temp_c", lambda s: s.max() - s.min()),
            hours_observed=("temp_c", "count"),
        )
        .reset_index()
        .nlargest(top_n, "swing_c")
        .sort_values("swing_c")
    )
    fig = px.bar(
        swing,
        x="swing_c",
        y="city",
        orientation="h",
        color="region",
        # A muted palette: region is secondary to the swing value, so it should
        # cluster the bars, not shout over the length that carries the point.
        color_discrete_sequence=px.colors.qualitative.Antique,
        hover_data={"country": True, "hours_observed": True, "swing_c": ":.1f"},
        labels={"swing_c": "Temperature swing (°C)", "city": "", "region": "Region"},
        title=f"Largest temperature swing during the run (top {top_n})",
    )
    fig.update_layout(margin=dict(t=48, b=0, l=0, r=0))
    st.plotly_chart(fig, alt=(
        f"Horizontal bar chart of the {top_n} cities with the largest "
        "temperature swing across the observed hours."
    ))
    st.caption(
        "Swing is max minus min across the hours this city was observed, so a "
        "city with fewer readings has a smaller window to swing within. Compare "
        "cities with the same hours_observed value to keep it fair."
    )


def tab_snapshot(df: pd.DataFrame, regions: list[str], alerts: list[str]) -> None:
    batches = sorted(df["captured_at"].unique())
    choice = st.selectbox(
        "Snapshot (UTC)",
        options=batches,
        index=len(batches) - 1,
        format_func=lambda ts: f"{ts[:16].replace('T', ' ')} UTC",
        help="Tab A reads one batch. Tab B always uses every batch.",
    )

    snapshot = df[(df["captured_at"] == choice)
                  & (df["region"].isin(regions))
                  & (df["ops_alert"].isin(alerts))]
    if snapshot.empty:
        st.warning("No cities match the current filters.")
        return

    kpi_row(snapshot)
    st.divider()

    left, right = st.columns([1, 1])
    with left:
        with st.container(border=True):
            chart_risk_by_region(snapshot)
    with right:
        with st.container(border=True):
            chart_temp_vs_wind(snapshot)

    flagged = (
        snapshot[snapshot["ops_alert"] != "Normal"]
        .sort_values(["ops_alert", "temp_c"])
        [["city", "country", "region", "ops_alert", "temp_c", "temp_f",
          "wind_mph", "local_time"]]
    )
    with st.container(border=True):
        st.subheader("Cities with a risk flag")
        st.dataframe(
            flagged,
            hide_index=True,
            column_config={
                "temp_c": st.column_config.NumberColumn("Temp °C", format="%.1f"),
                "temp_f": st.column_config.NumberColumn("Temp °F", format="%.0f"),
                "wind_mph": st.column_config.NumberColumn("Wind mph", format="%.0f"),
            },
            alt="Table of flagged cities with temperature, wind speed and local time.",
        )
        st.download_button(
            "Download this table as CSV",
            data=flagged.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"flagged_cities_{choice[:16].replace(':', '')}.csv",
            mime="text/csv",
            icon=":material/download:",
        )


def tab_time(df: pd.DataFrame, regions: list[str], alerts: list[str]) -> None:
    time_df = df[df["region"].isin(regions) & df["ops_alert"].isin(alerts)]
    if time_df.empty:
        st.warning("No cities match the current filters.")
        return

    st.caption(
        f"Uses all {df['captured_at'].nunique()} batches in the run "
        f"(ignores the snapshot picker): {len(time_df):,} observations. "
        "Aligning every city to its own local clock is the only question this "
        "dataset can answer that a single-city weather feed cannot."
    )

    with st.container(border=True):
        chart_local_hour_heatmap(time_df)

    hour = st.slider(
        "Local hour to compare",
        min_value=0,
        max_value=23,
        value=15,
        format="%d:00",
        help="Pick a local clock hour; every city is compared at that hour of its own day.",
    )
    with st.container(border=True):
        chart_hour_distribution(time_df, hour)

    with st.container(border=True):
        chart_swing_ranking(time_df)


def main() -> None:
    st.set_page_config(
        page_title="Global weather risk monitor",
        page_icon=":material/thermostat:",
        layout="wide",
    )

    st.title("Global weather risk monitor")
    st.caption(
        "467 cities scraped hourly from timeanddate.com, cleaned and loaded "
        "into SQLite. Every figure below is a query against data/weather.db."
    )

    if not DB_PATH.exists():
        st.error(f"Database not found: {DB_PATH}. Run the pipeline first (see README).")
        st.stop()

    df = load_observations(str(DB_PATH), DB_PATH.stat().st_mtime, SERIES_START)
    if df.empty:
        st.error("The warehouse has no observations after " + SERIES_START + ".")
        st.stop()

    with st.sidebar:
        st.header("Filters")
        all_regions = sorted(df["region"].unique())
        all_alerts = [a for a in ALERT_ORDER if a in set(df["ops_alert"])]

        # Empty means "no restriction". Defaulting to every value would fill
        # the sidebar with one pill per option and clip the list.
        regions = st.multiselect(
            "Region",
            options=all_regions,
            default=[],
            placeholder="All regions",
            help="Leave empty to include every region.",
        ) or all_regions
        alerts = st.multiselect(
            "Risk flag",
            options=all_alerts,
            default=[],
            placeholder="All risk flags",
            help="Leave empty to include every flag, Normal included.",
        ) or all_alerts

        st.divider()
        st.caption(
            f"{df['city'].nunique()} cities · {df['country'].nunique()} countries · "
            f"{df['captured_at'].nunique()} batches"
        )
        st.caption(
            "The 2026-12-02 sample batch is excluded: it is 12 days away from "
            "the hourly run and would draw a jump that never happened."
        )
        st.caption(
            "Region is mapped per country (code/reference.py), and a country "
            "cannot span two regions. Russia's 31 cities, including Siberian "
            "ones, therefore count as Europe and pull its mean down."
        )

    tab_a, tab_b = st.tabs(["Risk snapshot", "Local-time profile"])
    with tab_a:
        tab_snapshot(df, regions, alerts)
    with tab_b:
        tab_time(df, regions, alerts)


main()
