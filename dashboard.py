"""Interactive dashboard over the weather warehouse built in code/.

    streamlit run dashboard.py

Every number on the page is read from data/weather.db, which
scrape_weather.py -> clean_weather.py fill. Nothing is hard-coded: if the
database is missing the app stops with an error instead of drawing fake rows.

Two views, because the data supports two different questions:

    Tab A  snapshot  - latest (or chosen) batch, compared with the one before:
                       where is the risk right now, and which way is it moving?
    Tab B  time      - the hourly run only: what does the same local hour look
                       like across the world, and which cities swing the most?

Both tabs re-read the warehouse on a timer, so a newly scraped batch shows up
without restarting the app.
"""

from pathlib import Path
import sqlite3

import pandas as pd
import plotly.express as px
import streamlit as st
import plotly.graph_objects as go
# Paths are derived from this file, matching code/config.py's PROJECT_ROOT
# rule, so `streamlit run dashboard.py` works from any directory.
PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = PROJECT_ROOT / "data" / "weather.db"

# 2026-12-02 is the one sample batch kept in git from week 8. It is 12 days
# away from the hourly run, so the time-series view skips it: plotting it would
# draw a jump that never happened. The snapshot view may still pick it, framed
# as its own case rather than as part of the run.
SERIES_START = "2026-12-14"
SAMPLE_DATE = "2026-12-02"

# The 2026-12-02 sample is never a delta base: it sits 12 days before the
# hourly run, so a difference against it is two unrelated days, not a change.
# Every other gap is real and is printed as-is instead of being hidden.


# The warehouse is written once an hour, so re-reading it more often than that
# would be theatre. Five minutes keeps the "last updated" line moving without
# pretending the source is a stream.
REFRESH_INTERVAL = "5m"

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
"""


@st.cache_data(show_spinner=False)
def load_observations(db_path: str, db_mtime: float) -> pd.DataFrame:
    """Read the whole warehouse once per database version.

    db_mtime is only a cache key: re-running the pipeline changes the file,
    which invalidates the cache without any manual clearing.
    """
    if not Path(db_path).exists():
        raise FileNotFoundError(
            f"{db_path} not found. Build it first:\n"
            "  ./run_pipeline.sh            (all batches)\n"
            "  python3 code/clean_weather.py data/raw/<file>.csv"
        )

    conn = sqlite3.connect(db_path, timeout=10)
    try:
        df = pd.read_sql_query(QUERY, conn)
    finally:
        conn.close()

    df["local_hour_bin"] = df["local_hour"].fillna(0).astype(int).clip(0, 23)
    return df


def read_db() -> pd.DataFrame:
    """Re-read the warehouse. Cheap when nothing changed: the cache is on mtime."""
    return load_observations(str(DB_PATH), DB_PATH.stat().st_mtime)


def series_only(df: pd.DataFrame) -> pd.DataFrame:
    """Drop the week-8 sample, leaving the hourly run.

    captured_at is ISO-8601 text, so comparing strings compares time.
    """
    return df[df["captured_at"] >= SERIES_START]


def fmt_temp(value: float) -> str:
    return "n/a" if pd.isna(value) else f"{value:.1f} °C"


def batch_label(ts: str) -> str:
    """Readable batch stamp, flagging the one batch whose time is approximate."""
    stamp = f"{ts[:16].replace('T', ' ')} UTC"
    if ts.startswith(SAMPLE_DATE):
        return f"{stamp} · week-8 sample, time approximate"
    return stamp


def previous_batch(df: pd.DataFrame, current: str) -> str | None:
    """The batch these numbers should be compared with, if there is one.

    The week-8 sample is skipped: it sits 12 days earlier, so a delta against it
    would be two unrelated days rather than a change. Any other gap is real, so
    it is reported in the caption rather than hidden behind a threshold.
    """
    batches = sorted(df["captured_at"].unique())
    i = batches.index(current)
    if i == 0:
        return None
    earlier = batches[i - 1]
    return None if earlier.startswith(SAMPLE_DATE) else earlier


def fmt_gap(hours: float) -> str:
    return f"{hours:.1f} h" if hours < 24 else f"{hours / 24:.1f} days"


def freshness(df: pd.DataFrame) -> None:
    """Say how old the newest batch is, in both absolute and relative terms."""
    latest = pd.Timestamp(df["captured_at"].max())
    lag_h = (pd.Timestamp.now(tz="UTC") - latest) / pd.Timedelta(hours=1)
    st.caption(
        f"Newest batch in the warehouse: {latest.strftime('%Y-%m-%d %H:%M')} UTC "
        f"({lag_h:.1f} h ago) · {df['captured_at'].nunique()} batches · "
        f"{len(df):,} observations. This page re-reads the warehouse every five "
        "minutes, so a new batch appears without a restart."
    )


def kpi_row(
    snapshot: pd.DataFrame,
    previous: pd.DataFrame | None,
    compared_to: str | None,
) -> None:
    """Four headline numbers, each compared with the previous batch.

    Colour encodes direction only: red is up, green is down, grey is unchanged
    (Streamlit's neutral state; it has no black delta). That convention is easy
    to scan but says nothing about whether a rise is bad, so the caption states
    what is being compared instead of implying a verdict.
    """
    at_risk = snapshot[snapshot["ops_alert"] != "Normal"]
    freezing = snapshot[snapshot["temp_f"] <= COLD_LIMIT_F]
    coldest = snapshot.loc[snapshot["temp_c"].idxmin()]
    hottest = snapshot.loc[snapshot["temp_c"].idxmax()]
    mean_c = snapshot["temp_c"].mean()

    def diff(current: float, before: float | None) -> float | None:
        return None if before is None else current - before

    if previous is None:
        prev_cities = prev_risk = prev_freeze = prev_mean = None
    else:
        prev_cities = len(previous)
        prev_risk = int((previous["ops_alert"] != "Normal").sum())
        prev_freeze = int((previous["temp_f"] <= COLD_LIMIT_F).sum())
        prev_mean = float(previous["temp_c"].mean())

    
    col1, col2, col3, col4 = st.columns(4)
    col1.metric(
        "Cities in view",
        f"{len(snapshot):,}",
        delta=diff(len(snapshot), prev_cities),
        delta_color="inverse",
    )
    col2.metric(
        "Cities with a risk flag",
        f"{len(at_risk):,}",
        delta=diff(len(at_risk), prev_risk),
        delta_color="inverse",
    )
    
    if prev_mean is None:
        mean_delta = None
    else:
        diff_c = round(mean_c - prev_mean, 1)
        mean_delta = f"{diff_c:.1f} °C" if diff_c == 0 else f"{diff_c:+.1f} °C"

    col3.metric(
        "Mean temperature",
        fmt_temp(mean_c),
        delta=mean_delta,
        delta_color="inverse",
    )
    col4.metric(
        f"Cities at or below {COLD_LIMIT_F} °F",
        f"{len(freezing):,}",
        delta=diff(len(freezing), prev_freeze),
        delta_color="inverse",
    )

    extremes = (
        f"Coldest {coldest['city']} at {fmt_temp(coldest['temp_c'])} · "
        f"hottest {hottest['city']} at {fmt_temp(hottest['temp_c'])}"
    )
    if compared_to is None or previous is None:
        st.caption(
            f"{extremes}. No delta: this is the first batch in the warehouse, or "
            "the batch before it is the week-8 sample, which is not part of the run."
        )
    else:
        gap_h = (
            pd.Timestamp(snapshot["captured_at"].iloc[0]) - pd.Timestamp(compared_to)
        ) / pd.Timedelta(hours=1)
        st.caption(
            f"{extremes}. Deltas compare with {batch_label(compared_to)}, "
            f"{fmt_gap(gap_h)} earlier, under the same filters. Red means up, "
            "green down, grey unchanged — direction only, not whether up is good."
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
        title="Risk Flags by Region",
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
        title="Temperature vs Wind Speed",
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
        title="Mean Temperature by Region and Local Hour",
    )
    fig.update_layout(margin=dict(t=48, b=0, l=0, r=0), coloraxis_colorbar_title="°C")
    st.plotly_chart(fig, alt=(
        "Heat map of mean temperature by region and local hour. Each region "
        "warms in the afternoon and cools overnight."
    ))
    # Both numbers are read off the data, because both change as the run grows:
    # early on each city covers 19 of 24 hours, and after a full day it covers
    # all 24.
    hours_seen = time_df.groupby("city")["local_hour_bin"].nunique()
    empty_cells = int(pivot.isna().sum().sum())
    st.caption(
        f"Each city has readings in a median of {int(hours_seen.median())} of the "
        "24 local hours, since the UTC window shifts by a different amount per "
        + (
            f"offset, so {empty_cells} region-hour cells are unsampled — those are "
            "hours this run never reached, not missing data."
            if empty_cells
            else "offset. Every region-hour cell is covered, and cells average "
            "the batches that fall in that local hour."
        )
    )

def chart_hour_distribution(time_df: pd.DataFrame, hour: int) -> None:
    at_hour = time_df[time_df["local_hour_bin"] == hour]
    # One fixed ordering for every slider position: mean temperature across the
    # whole run, coldest first. Ordering by the median at the selected hour
    # would reshuffle the axis on every drag, which hides the change instead of
    # showing it.
    order = time_df.groupby("region")["temp_c"].mean().sort_values().index.tolist()
    # No colour mapping: the x axis already names the region, so colour would
    # encode the same thing twice and add seven hues to read.
    fig = go.Figure()
    # 1. Render pure box visuals while disabling native box hover (hoverinfo="skip")
    # so hovering over a box does not trigger 5 overlapping statistical fence labels.
    for region in order:
        sub = at_hour[at_hour["region"] == region]
        if sub.empty:
            continue
        fig.add_trace(
            go.Box(
                y=sub["temp_c"],
                name=region,
                x=[region] * len(sub),
                boxpoints="outliers",
                marker=dict(color="#3D6E9E", size=6),
                line=dict(color="#3D6E9E", width=1.5),
                fillcolor="rgba(61, 110, 158, 0.5)",
                hoverinfo="skip",
                showlegend=False,
            )
        )

    # 2. Precompute summary stats per region and place an invisible hit-target
    # at each median so hovering anywhere near a box yields a single unified card.
    summary_rows = []
    for region in order:
        sub = at_hour[at_hour["region"] == region]
        if sub.empty:
            continue
        q1 = sub["temp_c"].quantile(0.25)
        med = sub["temp_c"].median()
        q3 = sub["temp_c"].quantile(0.75)
        iqr = q3 - q1
        lower_fence = sub[sub["temp_c"] >= q1 - 1.5 * iqr]["temp_c"].min()
        upper_fence = sub[sub["temp_c"] <= q3 + 1.5 * iqr]["temp_c"].max()
        count = len(sub)
        summary_rows.append({
            "region": region,
            "med": med,
            "q1": q1,
            "q3": q3,
            "min": lower_fence,
            "max": upper_fence,
            "count": count
        })

    if summary_rows:
        sum_df = pd.DataFrame(summary_rows)
        fig.add_trace(
            go.Scatter(
                x=sum_df["region"],
                y=sum_df["med"],
                mode="markers",
                marker=dict(size=28, color="rgba(0,0,0,0)"),
                customdata=sum_df[["region", "count", "max", "q3", "med", "q1", "min"]].values,
                hovertemplate=(
                    "<b>%{customdata[0]}</b> (n=%{customdata[1]})<br>"
                    "Max: %{customdata[2]:.1f} °C<br>"
                    "Q3: %{customdata[3]:.1f} °C<br>"
                    "Median: %{customdata[4]:.1f} °C<br>"
                    "Q1: %{customdata[5]:.1f} °C<br>"
                    "Min: %{customdata[6]:.1f} °C"
                    "<extra></extra>"
                ),
                showlegend=False,
            )
        )

    # 3. Overlay invisible hover targets on outlier points to show city-specific tooltips.
    outliers_list = []
    for region, grp in at_hour.groupby("region"):
        q1 = grp["temp_c"].quantile(0.25)
        q3 = grp["temp_c"].quantile(0.75)
        iqr = q3 - q1
        out = grp[(grp["temp_c"] < q1 - 1.5 * iqr) | (grp["temp_c"] > q3 + 1.5 * iqr)]
        if not out.empty:
            outliers_list.append(out)

    if outliers_list:
        out_df = pd.concat(outliers_list)
        fig.add_trace(
            go.Scatter(
                x=out_df["region"],
                y=out_df["temp_c"],
                mode="markers",
                marker=dict(size=10, color="rgba(0,0,0,0)"),
                customdata=out_df[["city", "region"]].values,
                hovertemplate="<b>%{customdata[0]}</b> (%{customdata[1]})<br>Temp: %{y:.1f} °C<extra></extra>",
                showlegend=False,
            )
        )

    fig.update_layout(
        title=f"Temperature Spread at {hour:02d}:00 Local Time",
        xaxis=dict(title="Region", categoryorder="array", categoryarray=order),
        yaxis=dict(title="Temperature (°C)"),
        hovermode="closest",
        hoverdistance=30,
        showlegend=False,
        margin=dict(t=48, b=0, l=0, r=0),
        hoverlabel=dict(
            bgcolor="white",
            font_size=12,
            font_family="Inter, sans-serif",
            bordercolor="#dddddd",
            font_color="#222222",
            align="left"
        )
    )

    st.plotly_chart(fig, alt=(
        f"Box plot of temperature in every region at {hour:02d}:00 local time. "
        "Spreads widen where a region spans several latitudes."
    ))
    st.caption(
        f"{len(at_hour)} cities have a reading in the {hour:02d}:00 local hour. "
        "Regions keep the same order at every hour — coldest on the left by mean "
        "temperature for the whole run — so dragging the slider moves boxes up "
        "and down instead of rearranging them."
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
        title=f"Largest Temperature Swing during the run (top {top_n})",
    )
    fig.update_traces(
        hovertemplate=(
            "<b>%{y}</b><br>"
            "Country: %{customdata[0]}<br>"
            "Temperature swing: <b>%{x:.1f} °C</b><br>"
            "Hours observed: %{customdata[1]}"
            "<extra></extra>" 
        )
    )
    fig.update_layout(margin=dict(t=48, b=0, l=0, r=0),
                      yaxis={'categoryorder': 'array', 'categoryarray': swing['city'].tolist()}
    )
    st.plotly_chart(fig, alt=(
        f"Horizontal bar chart of the {top_n} cities with the largest "
        "temperature swing across the observed hours."
    ))
    st.caption(
        "Swing is max minus min across the hours this city was observed, so a "
        "city with fewer readings has a smaller window to swing within. Compare "
        "cities with the same hours_observed value to keep it fair."
    )


@st.fragment(run_every=REFRESH_INTERVAL)
def tab_snapshot(regions: list[str], alerts: list[str]) -> None:
    df = read_db()
    freshness(df)

    batches = sorted(df["captured_at"].unique())
    choice = st.selectbox(
        "Snapshot (UTC)",
        options=batches,
        index=len(batches) - 1,
        format_func=batch_label,
        help="Tab A reads one batch and compares it with the batch before it. "
             "Tab B always uses the whole hourly run.",
    )

    def matching(batch: str) -> pd.DataFrame:
        return df[
            (df["captured_at"] == batch)
            & df["region"].isin(regions)
            & df["ops_alert"].isin(alerts)
        ]

    snapshot = matching(choice)
    if snapshot.empty:
        st.warning("No cities match the current filters.")
        return

    compared_to = previous_batch(df, choice)
    previous = matching(compared_to) if compared_to else None
    if previous is not None and previous.empty:
        previous = None

    kpi_row(snapshot, previous, compared_to)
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
        st.subheader("Cities with a Risk Flag")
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


@st.fragment(run_every=REFRESH_INTERVAL)
def tab_time(regions: list[str], alerts: list[str]) -> None:
    run = series_only(read_db())
    time_df = run[run["region"].isin(regions) & run["ops_alert"].isin(alerts)]
    if time_df.empty:
        st.warning("No cities match the current filters.")
        return

    st.caption(
        f"{run['captured_at'].nunique()} hourly batches, {len(time_df):,} "
        "observations, every city aligned to its own clock. Ignores the snapshot "
        "picker and leaves out the 2026-12-02 sample: it sits 12 days earlier, so "
        "including it would stretch each city's swing from a day into a fortnight."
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
        page_title="Global Weather Risk Monitor",
        page_icon=":material/thermostat:",
        layout="wide",
    )

    st.title("Global Weather Risk Monitor")

    if not DB_PATH.exists():
        st.error(f"Database not found: {DB_PATH}. Run the pipeline first (see README).")
        st.stop()

    df = read_db()
    run = series_only(df)
    if run.empty:
        st.error("The warehouse has no observations after " + SERIES_START + ".")
        st.stop()

    st.caption(
        f"{run['city'].nunique()} cities in {run['country'].nunique()} countries, "
        f"observed across {run['captured_at'].nunique()} hourly batches from "
        "timeanddate.com, cleaned and loaded into SQLite. Every figure below is a "
        "query against data/weather.db."
    )

    with st.sidebar:
        st.header("Filters")
        all_regions = sorted(run["region"].unique())
        all_alerts = [a for a in ALERT_ORDER if a in set(run["ops_alert"])]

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
            f"{run['city'].nunique()} cities · {run['country'].nunique()} countries · "
            f"{run['captured_at'].nunique()} hourly batches"
        )
        st.caption(
            "The 2026-12-02 week-8 sample can be picked in Risk snapshot, but no "
            "time-series chart uses it: it is 12 days away from the hourly run, so "
            "it would draw a jump that never happened."
        )
        st.caption(
            "Region is mapped per country (code/reference.py), and a country "
            "cannot span two regions. Russia's 31 cities, including Siberian "
            "ones, therefore count as Europe and pull its mean down."
        )
        st.divider()
        st.caption(
            "**Operational risk thresholds** (from clean_weather.classify_ops_alert):\n"
            "- **Freezing/Cold Risk**: ≤ 32 °F (0 °C) — water freezing point; road ice, pipe freeze, cold-chain integrity.\n"
            "- **Extreme Heat Risk**: ≥ 90 °F (≈ 32.2 °C) — outdoor heat stress; cold-chain load spike.\n"
            "- **High Wind Risk**: ≥ 25 mph (≈ 40 km/h, Beaufort 6) — high-sided vehicle stability, port crane limits, aviation ground ops.\n"
            "These are common industry rule-of-thumb values, not statistical cuts."
        )

    tab_a, tab_b = st.tabs(["Risk snapshot", "Local-time profile"])
    with tab_a:
        tab_snapshot(regions, alerts)
    with tab_b:
        tab_time(regions, alerts)


main()
