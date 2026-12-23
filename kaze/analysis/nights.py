"""Puzzle: why does Kyushu report solar at night since November 2026?

The facts (day 12, `data/grid/FORMAT.md`): between 20:00 and 04:00 Kyushu's
solar was exactly 0 until 31 October 2026, and since 1 November it often isn't.
Panels make nothing in the dark, so either the numbers changed or something
else is counted as solar. What each explanation would leave behind in the files:

| explanation | would also show up as |
|---|---|
| the clock slipped (slots shifted) | sunrise and the midday peak move too |
| noise around zero | as many negative values as positive |
| a plug that closes the balance | follows supply − demand |
| wind booked as solar | follows wind |
| final files are cut to daylight hours, provisional ones aren't | a sharp edge at a fixed time in final months, and output after dark *before* that edge already in older final months |

`window()` looks for the edge, `dark_output()` measures what is reported after
dark inside it, and `verdict()` is a prediction that checks itself: once a
month goes final, its night values should be exactly 0 again.

    python -m kaze.analysis.nights
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from kaze import data

AREA = "09"
# Nagasaki, the westernmost of kaze's Kyushu weather points, so the sun sets
# there last. Civil twilight ends 6 degrees below the horizon: by then the sky
# gives a panel next to nothing.
LAT, LON = 32.75, 129.87
DARK_BELOW_DEG = -6.0
# hours in which final Kyushu files hold solar at all, [first, end), found by
# `window()` on every final month from 2024-03 to 2026-10
SUMMER_MONTHS = range(3, 10)
SUMMER_WINDOW, WINTER_WINDOW = (5.0, 19.5), (6.0, 18.5)


def sun_elevation(when: pd.Series | pd.DatetimeIndex, lat: float = LAT, lon: float = LON) -> np.ndarray:
    """Height of the sun above the horizon in degrees, from the usual textbook
    approximation (Spencer's 1971 series for declination and equation of time).
    Good to a few tenths of a degree, plenty to tell dusk from night; the exact
    geometry is roadmap day 19's job."""
    t = pd.DatetimeIndex(when).tz_convert("UTC")
    g = 2 * np.pi * (t.day_of_year.values - 1 + (t.hour.values - 12) / 24) / 365
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                    - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))      # minutes
    minutes = t.hour.values * 60 + t.minute.values + eqt + 4 * lon              # true solar time
    ha = np.radians(minutes / 4 - 180)
    phi = np.radians(lat)
    return np.degrees(np.arcsin(np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(ha)))


def add_time(df: pd.DataFrame) -> pd.DataFrame:
    """Columns `clock` (hours, 18.5 = 18:30), `month` (YYYY-MM), `dark` (the sun is
    below civil twilight for the whole half hour) and `inside` the window."""
    start = df["start"]
    clock = start.dt.hour + start.dt.minute / 60
    below = np.maximum(sun_elevation(start), sun_elevation(start + pd.Timedelta(minutes=30))) < DARK_BELOW_DEG
    summer = start.dt.month.isin(list(SUMMER_MONTHS))
    first = np.where(summer, SUMMER_WINDOW[0], WINTER_WINDOW[0])
    end = np.where(summer, SUMMER_WINDOW[1], WINTER_WINDOW[1])
    return df.assign(clock=clock, month=start.dt.strftime("%Y-%m"), dark=below,
                     inside=(clock >= first) & (clock < end))


def window(df: pd.DataFrame) -> pd.DataFrame:
    """Per month: the first and the last clock time at which solar was ever
    not 0, and how many slots outside the seasonal window weren't 0."""
    d = add_time(df)
    on = d[d["solar_mw"] != 0]
    out = on.groupby("month")["clock"].agg(first="min", last="max")
    out["final"] = d.groupby("month")["final"].all()
    out["outside"] = on[~on["inside"]].groupby("month").size().reindex(out.index).fillna(0).astype(int)
    out["slots_outside"] = d[~d["inside"]].groupby("month").size()
    return out


def dark_output(df: pd.DataFrame) -> pd.DataFrame:
    """Per month: mean solar MW reported in evening half hours that are fully dark
    but still inside the window. In a world of plain panels this is 0."""
    d = add_time(df)
    e = d[d["dark"] & d["inside"] & (d["clock"] > 12)]
    return e.groupby("month")["solar_mw"].agg(slots="size", mean_mw="mean", max_mw="max")


def rivals(df: pd.DataFrame) -> dict:
    """The numbers that test the other explanations, on the half hours outside
    the window in provisional months. Correlations are taken after removing each
    clock time's own mean, so "both are high in the evening" doesn't count."""
    d = add_time(df)
    n = d[~d["final"] & ~d["inside"]].copy()
    n["gap_mw"] = n["supply_total_mw"] - n["demand_mw"]
    cols = ["solar_mw", "gap_mw", "wind_mw", "battery_mw"]
    within = n[cols] - n.groupby("clock")[cols].transform("mean")
    corr = within.corr()["solar_mw"]
    s = n["solar_mw"]
    ev, late = n[n["clock"] >= 12], n[n["clock"] < 12]
    return {
        "slots": len(n), "nonzero": int((s != 0).sum()), "negative": int((s < 0).sum()),
        "positive": int((s > 0).sum()), "max_mw": float(s.max()), "mwh": float(s.sum() * 0.5),
        "evening_share": float(ev["solar_mw"].sum() / s.sum()),
        "evening_mean_mw": float(ev["solar_mw"].mean()), "after_midnight_mean_mw": float(late["solar_mw"].mean()),
        "corr_gap": float(corr["gap_mw"]), "corr_wind": float(corr["wind_mw"]),
        "corr_battery": float(corr["battery_mw"]),
    }


def noon(df: pd.DataFrame) -> pd.Series:
    """Per month: energy-weighted mean clock time of potential solar. A slipped
    clock would move it by the size of the slip."""
    d = add_time(df)
    p = d["solar_mw"] + d["solar_curtailed_mw"]
    d = d.assign(p=p.where(d["inside"], 0.0), pc=(p * (d["clock"] + 0.25)).where(d["inside"], 0.0))
    g = d.groupby("month")[["p", "pc"]].sum()
    return g["pc"] / g["p"]


def verdict(df: pd.DataFrame, since: str = "2026-11") -> dict[str, str]:
    """The prediction, month by month: "pending" while a month is provisional,
    then "confirmed" (no solar outside the window) or "refuted"."""
    w = window(df)
    return {m: "pending" if not r["final"] else "confirmed" if r["outside"] == 0 else "refuted"
            for m, r in w[w.index >= since].iterrows()}


def main() -> int:
    df = data.load(AREA)
    print(window(df).to_string())
    print(dark_output(df).round(1).to_string())
    print(rivals(df))
    for m, v in verdict(df).items():
        print(f"prediction, {m}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
