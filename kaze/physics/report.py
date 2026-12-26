"""`data/weather/CLEARSKY.md`: the clear sky next to the observed weather on disk (day 19).

Two questions, both answered from the committed ERA5 files only:

1. **How does ERA5's sunshine compare with a cloudless sky?** Per area, the
   clear-sky index kt* of every daylight hour (clear-sky GHI ≥ 20 W/m²): its
   median, how often it is above 1 and 1.2, and whether GHI ever exceeds the top
   of the atmosphere (it can't).
2. **Is the label really the end of the hour?** Open-Meteo documents radiation
   as the mean over the hour *before* the label (`kaze/weather/parse.py`), and
   day 21 builds on that. If it's true, the middle of each day's sunshine (its
   centroid in time) lines up with the clear sky computed for the hour ending at
   the label; for the hour *starting* at the label it should come out an hour
   late, for the instant at the label half an hour late. Days with a daily kt*
   of at least 0.7 only, so clouds move the centroid little.

The text depends only on the data (no date of its own), so a rebuild with
nothing new changes nothing.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from kaze.physics import clearsky as cs
from kaze.weather import parse as wpp

CLEAR_DAY_KT = 0.7
HIGH_SUN_WM2 = 200.0  # "> 1.2, sun up": only hours whose clear sky is at least this
SEASONS = {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM",
           6: "JJA", 7: "JJA", 8: "JJA", 9: "SON", 10: "SON", 11: "SON"}
AREA_NAMES = {"01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
              "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa"}


def with_conventions(obs: pd.DataFrame, where: dict | None = None, *, step=cs.STEP) -> pd.DataFrame:
    """`add_clearsky()` (hour ending at the label) plus the clear-sky GHI under the two other
    readings of the label: `cs_start` (the hour starting at it, i.e. the next row's hour-ending
    value, NaN where the next hour isn't on disk) and `cs_instant` (the instant itself)."""
    out = cs.add_clearsky(obs, where, step=step)
    where = cs.cells() if where is None else where
    out["cs_start"] = np.nan
    out["cs_instant"] = np.nan
    for (area, point), g in out.groupby(["area", "point"], sort=False):
        g = g.sort_values("time")
        nxt = g["cs_ghi_wm2"].shift(-1)
        follows = g["time"].shift(-1) - g["time"] == cs.HOUR
        out.loc[g.index, "cs_start"] = nxt.where(follows).to_numpy()
        lat, lon, alt = cs._cell(where, str(area), str(point))
        out.loc[g.index, "cs_instant"] = cs.instant(pd.DatetimeIndex(g["time"]), lat, lon, alt)["ghi"].to_numpy()
    return out


def _centroid(hours: pd.Series, w: pd.Series) -> float:
    total = w.sum()
    return float((hours * w).sum() / total) if total > 0 else np.nan


def label_offsets(df: pd.DataFrame, clear_day_kt: float = CLEAR_DAY_KT) -> pd.DataFrame:
    """One row per point-day with a daily kt* ≥ clear_day_kt: the minutes by which the
    centroid of observed GHI comes after the centroid of each clear-sky reading."""
    d = df.dropna(subset=["ghi_wm2", "cs_ghi_wm2", "cs_start", "cs_instant"]).copy()
    d["date"] = d["time"].dt.date
    d["h"] = d["time"].dt.hour + d["time"].dt.minute / 60
    rows = []
    for (area, point, date), g in d.groupby(["area", "point", "date"], sort=True):
        cs_sum = g["cs_ghi_wm2"].sum()
        if cs_sum <= 0 or g["ghi_wm2"].sum() / cs_sum < clear_day_kt:
            continue
        obs_c = _centroid(g["h"], g["ghi_wm2"])
        rows.append({"area": area, "point": point, "date": date,
                     "end": 60 * (obs_c - _centroid(g["h"], g["cs_ghi_wm2"])),
                     "start": 60 * (obs_c - _centroid(g["h"], g["cs_start"])),
                     "instant": 60 * (obs_c - _centroid(g["h"], g["cs_instant"]))})
    return pd.DataFrame(rows, columns=["area", "point", "date", "end", "start", "instant"])


def kt_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per area: daylight hours, kt* median and 90th percentile, share above 1 and 1.2, the
    largest kt* (point and hour), and hours with GHI above the top of the atmosphere."""
    rows = []
    for area, g in df.groupby("area", sort=True):
        day = g[g["kt"].notna()]
        if day.empty:
            continue
        top = day.loc[day["kt"].idxmax()]
        high = day[day["cs_ghi_wm2"] >= HIGH_SUN_WM2]
        rows.append({"area": area, "points": g["point"].nunique(), "hours": len(day),
                     "first": g["time"].min(), "last": g["time"].max(),
                     "median": day["kt"].median(), "p90": day["kt"].quantile(0.9),
                     "above_1": (day["kt"] > 1.0).mean(), "above_1_2": (day["kt"] > 1.2).mean(),
                     "above_1_2_high": (high["kt"] > 1.2).mean() if len(high) else np.nan,
                     "max": top["kt"], "max_point": top["point"], "max_time": top["time"],
                     "max_ghi": top["ghi_wm2"], "max_cs": top["cs_ghi_wm2"],
                     "over_toa": int((g["ghi_wm2"] > g["toa_wm2"] + 1.0).sum())})
    return pd.DataFrame(rows)


def season_medians(df: pd.DataFrame) -> pd.DataFrame:
    d = df[df["kt"].notna()].copy()
    d["season"] = d["time"].dt.month.map(SEASONS)
    return d.pivot_table(index="area", columns="season", values="kt", aggfunc="median")


def build_report(df: pd.DataFrame) -> str:
    lines = [
        "# weather: the clear sky next to ERA5",
        "",
        ("_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: "
         "the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._"),
        "",
        ("Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. "
         "Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), "
         "Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA."),
        "",
    ]
    if df.empty:
        return "\n".join(lines + ["no observed weather on disk yet.", ""])
    k = kt_summary(df)
    lines += [
        "## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours",
        "",
        (f"every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's "
         f"grid cell) is at least {cs.MIN_CLEARSKY_WM2:.0f} W/m². kt* above 1 isn't clipped: the Linke turbidity "
         f"is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky "
         f"is at least {HIGH_SUN_WM2:.0f} W/m²; the largest values sit at sunrise and sunset, where both "
         "numbers are small."),
        "",
        "| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |",
        "|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|",
    ]
    for _, r in k.iterrows():
        lines.append(f"| {r['area']} {AREA_NAMES.get(r['area'], '')} | {r['points']} | {r['hours']:,} | "
                     f"{r['first']:%Y-%m-%d} | {r['last']:%Y-%m-%d} | {r['median']:.2f} | {r['p90']:.2f} | "
                     f"{r['above_1']:.1%} | {r['above_1_2']:.2%} | {r['above_1_2_high']:.2%} | {r['max']:.2f} ({r['max_point']}, "
                     f"{r['max_time']:%Y-%m-%d %H:%M}, {r['max_ghi']:.0f} / {r['max_cs']:.0f} W/m²) | "
                     f"{r['over_toa']} |")
    allday = df[df["kt"].notna()]
    hi = allday[allday["cs_ghi_wm2"] >= HIGH_SUN_WM2]
    lines += ["", (f"all areas: {len(allday):,} daylight point-hours, median kt* {allday['kt'].median():.2f}, "
                   f"{(allday['kt'] > 1).mean():.1%} above 1, {(allday['kt'] > 1.2).mean():.2%} above 1.2; "
                   f"with the sun up ({len(hi):,} hours) {(hi['kt'] > 1.2).mean():.2%} above 1.2 and the largest "
                   f"{hi['kt'].max():.2f}."), ""]
    s = season_medians(df)
    cols = [c for c in ("DJF", "MAM", "JJA", "SON") if c in s.columns]
    lines += ["### median kt* by season", "",
              "| area | " + " | ".join(cols) + " |", "|---|" + "---:|" * len(cols)]
    for area, r in s.iterrows():
        lines.append(f"| {area} {AREA_NAMES.get(area, '')} | " + " | ".join(
            "" if pd.isna(r[c]) else f"{r[c]:.2f}" for c in cols) + " |")
    lines.append("")

    off = label_offsets(df)
    lines += [
        "## is the label the end of the hour?",
        "",
        (f"point-days with a daily kt* of at least {CLEAR_DAY_KT}: minutes by which the centroid of ERA5's GHI "
         "comes after the centroid of the clear sky, for three readings of the label. The right reading is "
         "near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30."),
        "",
    ]
    if off.empty:
        lines += ["no point-day qualifies yet.", ""]
        return "\n".join(lines)
    lines += ["| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |",
              "|---|---:|---|---|---|"]

    def cell(x: pd.Series) -> str:
        return f"{x.median():+.1f} ({x.quantile(0.25):+.1f} to {x.quantile(0.75):+.1f})"

    for area, g in off.groupby("area", sort=True):
        lines.append(f"| {area} {AREA_NAMES.get(area, '')} | {len(g):,} | {cell(g['end'])} | {cell(g['start'])} | "
                     f"{cell(g['instant'])} |")
    lines.append(f"| all | {len(off):,} | {cell(off['end'])} | {cell(off['start'])} | {cell(off['instant'])} |")
    lines.append("")
    return "\n".join(lines)


def write_report(path: Path, raw: Path = wpp.RAW, manifest: Path | None = None) -> str:
    obs = wpp.load_observed(raw=raw, strict=False)
    if obs.empty:
        df = obs
    else:
        df = with_conventions(obs, cs.cells(manifest or Path(raw) / "manifest.json"))
    text = build_report(df)
    Path(path).write_text(text, encoding="utf-8")
    return text
