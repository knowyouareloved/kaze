"""The physics baseline: tomorrow's solar per area without machine learning (day 20).

    predicted_mw(area, hour) = k(area, day) × pv_pu(area, hour)

`pv_pu` is the PV model's output per kW (`kaze.physics.pv`) from the weather,
weighted over the area's points like day 18's index. `k` is the **effective
capacity** in MW: how many MW one unit of `pv_pu` has been worth in the area's
own recent history. It is refitted for every forecast day from what was known
when the forecast was issued:

    k(area, D) = Σ actual_mw ÷ Σ pv_pu     over the complete days in [E − WINDOW_DAYS + 1, E]

- **the issue time** is kaze's default, 18:00 JST the evening before
  (`kaze.weather.forecast.issue_time`).
- **E**, the newest day the scale may use, is the earlier of two limits: the
  truth rule (a day counts as truth from D+2, `kaze.grid.revisions.is_settled`,
  so at 18:00 on D−1 the newest settled day is D−3) and how late the area
  publishes (`max_hours` in `data/grid/revisions.json`: Hokkaido's newest half
  hour has been up to 7½ days old, Tohoku's up to 54 days, because it publishes
  a month at a time). An area whose data is late gets an older scale, as it
  would live.
- **actual_mw** is the potential output: solar generated **plus** solar
  curtailed (`solar_mw + solar_curtailed_mw`). The weather says what the panels
  could make; whether the operator let them is a separate question (day 31).
- **complete day:** all 24 hours have both an actual value and `pv_pu`. The
  scale needs at least `MIN_DAYS` of them in its window, else no forecast.

Two ways to feed it weather, scored on the same days:

- **day-ahead** (the real first forecast): JMA MSM's archived forecasts as
  known at the issue time (`day_ahead()`, the same cut-off as day 16's
  `as_of`), and the scale fitted on the forecasts of past days, so a forecast
  that is always a bit too sunny gets scaled down.
- **observed weather** (not a forecast: ERA5 isn't out at the issue time): the
  same model on what the weather turned out to be. The gap between the two is
  what the weather forecast costs; what's left is the PV model's own error.

Grid hours: the hour ending at a weather label is the mean of the two
30-minute slots that start 60 and 30 minutes before it (`grid_hours()`), and
only hours with both slots count. That is only the simplest match, for
scoring hours; the forecast on the 30-minute slots themselves is day 21's
`kaze.physics.slots` (rules in `kaze.align`).

For context, two naive forecasts known at the same issue time are scored on the
same days: **persistence** (each hour as on day E) and **7-day mean** (the
mean of each hour over E−6 … E). Day 26 puts all of them into the backtest
harness properly.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.errors import KazeError
from kaze.grid import revisions as gr
from kaze.weather import forecast as fc

JST = "Asia/Tokyo"
WINDOW_DAYS = 28
MIN_DAYS = 14
HOURS = 24
REVISIONS_JSON = gr.OUT_JSON
METHODS = ["physics", "persistence", "mean7"]


class BaselineError(KazeError, ValueError):
    """The baseline was asked for something it can't do honestly."""


# ------------------------------------------------------------------ the grid side

def grid_hours(grid: pd.DataFrame) -> pd.DataFrame:
    """The store's 30-minute rows → one row per area and hour, labelled like
    Open-Meteo (the END of the hour): time, area, actual_mw (= solar +
    curtailed), solar_mw, curtailed_mw. An hour missing one of its slots is left out."""
    if grid.empty:
        return pd.DataFrame(columns=["time", "area", "actual_mw", "solar_mw", "curtailed_mw"])
    g = grid[["start", "area", "solar_mw", "solar_curtailed_mw"]].copy()
    start = pd.DatetimeIndex(g["start"])
    if start.tz is None:
        raise BaselineError("grid starts need a time zone (JST)")
    start = start.tz_convert(JST)
    off = (start - start.floor("h")).total_seconds().to_numpy()
    if not np.isin(off, (0.0, 1800.0)).all():
        raise BaselineError("grid slots must start on the hour or the half hour")
    g["time"] = start.floor("h") + pd.Timedelta(hours=1)
    g["curtailed_mw"] = g["solar_curtailed_mw"].fillna(0.0)
    out = g.groupby(["area", "time"], sort=True).agg(
        solar_mw=("solar_mw", "mean"), curtailed_mw=("curtailed_mw", "mean"), n=("solar_mw", "count"))
    out = out[out["n"] == 2].reset_index()
    out["actual_mw"] = out["solar_mw"] + out["curtailed_mw"]
    return out[["time", "area", "actual_mw", "solar_mw", "curtailed_mw"]]


def target_day(labels) -> pd.Series:
    """The JST day an hour label belongs to: 01:00 … 24:00 (the next 00:00) are one day."""
    t = pd.DatetimeIndex(labels).tz_convert(JST) - pd.Timedelta(hours=1)
    return pd.Series(t.normalize().tz_localize(None).date, dtype="object")


# ------------------------------------------------------------------ the weather side

def day_ahead(df: pd.DataFrame, cfg: dict | None = None) -> pd.DataFrame:
    """The archived forecasts as a day-ahead model sees them: each row's target day
    D gets the issue time 18:00 JST on D−1, only rows known by then stay, and per
    point and hour the freshest lead. The same rule as `fc.for_day()` for every
    day at once; every kept row is checked against its own issue time."""
    cfg = cfg or fc.load_config()
    if df.empty:
        return df.assign(issue=pd.Series(dtype="datetime64[ns, Asia/Tokyo]"))
    d = df.copy().reset_index(drop=True)
    day = pd.DatetimeIndex(pd.to_datetime(target_day(d["time"]).to_numpy())).tz_localize(JST)
    d["issue"] = day - pd.Timedelta(days=1) + pd.Timedelta(hours=int(cfg["issue_hour_jst"]))
    known = d[(d["available_by"] <= d["issue"]) & d[fc.VALUE_COLUMNS].notna().all(axis=1)]
    out = (known.sort_values(["area", "point", "time", "lead_days"])
           .drop_duplicates(["area", "point", "time"], keep="first")
           .reset_index(drop=True))
    late = out[~(out["available_by"] <= out["issue"])]
    if len(late):
        raise fc.LeakageError(f"{len(late)} row(s) kept that weren't known at their issue time")
    return out


# ------------------------------------------------------------------ what was known when

def delays(path: Path | None = None) -> dict[str, float]:
    """Area → the longest delay seen (hours from the end of its newest half hour
    to a fetch), from `data/grid/revisions.json`. An area not in it gets 0."""
    p = Path(path) if path is not None else REVISIONS_JSON
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for area, a in raw.get("areas", {}).items():
        h = (a.get("delay") or {}).get("max_hours")
        if h is not None:
            out[str(area)] = float(h)
    return out


def last_known_day(day: dt.date, delay_hours: float = 0.0, *, cfg: dict | None = None,
                   settle_days: int = gr.SETTLE_DAYS) -> dt.date:
    """The newest complete day a forecast for `day` may learn from, at the
    default issue time: settled by then (D+settle_days has begun) **and**
    published by then (its last half hour ended at least `delay_hours` before)."""
    if delay_hours < 0 or not math.isfinite(delay_hours):
        raise BaselineError(f"delay {delay_hours} h: must be finite and ≥ 0")
    issue = fc.issue_time(day, cfg)
    settled = issue.date() - dt.timedelta(days=settle_days)
    seen = issue - pd.Timedelta(hours=delay_hours)
    # a day is complete once its end (the next midnight) has passed
    published = seen.floor("D").date() - dt.timedelta(days=1)
    return min(settled, published)


# ------------------------------------------------------------------ the scale and the forecast

def daily(hours: pd.DataFrame, pred: str = "pv_pu") -> pd.DataFrame:
    """Per area and day: Σ actual, Σ pred over hours with both, and whether the
    day is complete (all 24 hours have both)."""
    h = hours.dropna(subset=["actual_mw", pred]).copy()
    h["day"] = target_day(h["time"]).to_numpy()
    out = h.groupby(["area", "day"], sort=True).agg(actual=("actual_mw", "sum"), pred=(pred, "sum"),
                                                    hours=("actual_mw", "size")).reset_index()
    out["complete"] = out["hours"] == HOURS
    return out


def scales(days: pd.DataFrame, targets: list[dt.date] | None = None, *, delay: dict[str, float] | None = None,
           window: int = WINDOW_DAYS, min_days: int = MIN_DAYS, cfg: dict | None = None) -> pd.DataFrame:
    """k per area and target day from `daily()`'s complete days. Columns: area,
    day, k, days_used, window_end. No row where the window has < min_days."""
    if window < 1 or not 1 <= min_days <= window:
        raise BaselineError(f"window {window}, min_days {min_days}: need 1 ≤ min_days ≤ window")
    cfg = cfg or fc.load_config()
    delay = delay or {}
    rows = []
    for area, g in days[days["complete"]].groupby("area", sort=True):
        if g.empty:
            continue
        cal = pd.DataFrame({"day": pd.date_range(g["day"].min(), g["day"].max(), freq="D").date})
        m = cal.merge(g[["day", "actual", "pred"]], on="day", how="left")
        m["n"] = m["actual"].notna().astype(int)
        cs_a, cs_p, cs_n = (np.concatenate([[0.0], m[c].fillna(0.0).cumsum().to_numpy()])
                            for c in ("actual", "pred", "n"))
        first = m["day"].iloc[0]
        want = targets if targets is not None else \
            list(pd.date_range(first + dt.timedelta(days=1), m["day"].iloc[-1] + dt.timedelta(days=60), freq="D").date)
        lag = float(delay.get(str(area), 0.0))
        for d in want:
            e = last_known_day(d, lag, cfg=cfg)
            end = (e - first).days + 1                       # days [first, e] → rows [0, end)
            hi, lo = min(end, len(m)), max(end - window, 0)
            if hi <= lo:
                continue
            n = int(cs_n[hi] - cs_n[lo])
            sp = cs_p[hi] - cs_p[lo]
            if n < min_days or sp <= 0:
                continue
            rows.append({"area": str(area), "day": d, "k": (cs_a[hi] - cs_a[lo]) / sp, "days_used": n,
                         "window_end": e})
    return pd.DataFrame(rows, columns=["area", "day", "k", "days_used", "window_end"])


def naive(actual: pd.DataFrame, targets: pd.DataFrame, *, delay: dict[str, float] | None = None,
          cfg: dict | None = None) -> pd.DataFrame:
    """Persistence and 7-day mean for each (area, day) in `targets`, hour by
    hour, from days up to `last_known_day()` only. Columns: area, day, hour
    (1..24), persistence, mean7."""
    cfg = cfg or fc.load_config()
    delay = delay or {}
    a = actual.dropna(subset=["actual_mw"]).copy()
    a["day"] = target_day(a["time"]).to_numpy()
    a["hour"] = ((pd.DatetimeIndex(a["time"]).tz_convert(JST) - pd.Timedelta(hours=1)).hour + 1).to_numpy()
    table = a.pivot_table(index=["area", "day"], columns="hour", values="actual_mw")
    rows = []
    for area, day in targets[["area", "day"]].drop_duplicates().itertuples(index=False):
        e = last_known_day(day, float(delay.get(str(area), 0.0)), cfg=cfg)
        last = table.loc[(area, e)] if (area, e) in table.index else None
        week = [table.loc[(area, e - dt.timedelta(days=i))] for i in range(7)
                if (area, e - dt.timedelta(days=i)) in table.index]
        mean7 = pd.concat(week, axis=1).mean(axis=1) if len(week) >= 4 else None
        for h in range(1, HOURS + 1):
            rows.append({"area": area, "day": day, "hour": h,
                         "persistence": float(last[h]) if last is not None and h in last.index else np.nan,
                         "mean7": float(mean7[h]) if mean7 is not None and h in mean7.index else np.nan})
    return pd.DataFrame(rows, columns=["area", "day", "hour", "persistence", "mean7"])


def forecast(pv_hours: pd.DataFrame, actual: pd.DataFrame, *, delay: dict[str, float] | None = None,
             window: int = WINDOW_DAYS, min_days: int = MIN_DAYS, cfg: dict | None = None) -> pd.DataFrame:
    """The physics forecast, hour by hour: time, area, day, hour, pv_pu, k,
    physics (MW), actual_mw. `pv_hours` has time, area, pv_pu; `actual` comes
    from `grid_hours()`."""
    m = pv_hours[["time", "area", "pv_pu"]].merge(actual[["time", "area", "actual_mw"]], on=["time", "area"],
                                                    how="left")
    m["day"] = target_day(m["time"]).to_numpy()
    m["hour"] = ((pd.DatetimeIndex(m["time"]).tz_convert(JST) - pd.Timedelta(hours=1)).hour + 1).to_numpy()
    targets = sorted(m["day"].unique())
    k = scales(daily(m), targets, delay=delay, window=window, min_days=min_days, cfg=cfg)
    m = m.merge(k[["area", "day", "k", "window_end"]], on=["area", "day"], how="inner")
    m["physics"] = m["k"] * m["pv_pu"]
    return m.sort_values(["area", "time"]).reset_index(drop=True)


# ------------------------------------------------------------------ scoring

@dataclass(frozen=True)
class Score:
    days: int
    hours: int
    mean_mw: float
    mae_mw: float
    nmae: float
    bias: float
    daily_nmae: float


def score(df: pd.DataFrame, pred: str, actual: str = "actual_mw") -> Score:
    """MAE over every hour (night included), nMAE = Σ|error| ÷ Σ actual, bias =
    Σ error ÷ Σ actual, daily nMAE = the same on each day's energy."""
    d = df.dropna(subset=[pred, actual])
    if d.empty or d[actual].sum() <= 0:
        return Score(0, 0, float("nan"), float("nan"), float("nan"), float("nan"), float("nan"))
    err = d[pred] - d[actual]
    tot = d[actual].sum()
    day = d.groupby(["area", "day"])[[pred, actual]].sum()
    return Score(days=len(day), hours=len(d), mean_mw=float(d[actual].mean()),
                 mae_mw=float(err.abs().mean()), nmae=float(err.abs().sum() / tot), bias=float(err.sum() / tot),
                 daily_nmae=float((day[pred] - day[actual]).abs().sum() / day[actual].sum()))


def common_days(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Only the (area, day)s where every column in `columns` and the actual
    have all 24 hours, so every method is scored on the same days."""
    ok = df.dropna(subset=[*columns, "actual_mw"]).groupby(["area", "day"]).size()
    keep = ok[ok == HOURS].index
    idx = pd.MultiIndex.from_frame(df[["area", "day"]])
    return df[idx.isin(keep)].reset_index(drop=True)


def season(day: dt.date) -> str:
    return {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM", 6: "JJA", 7: "JJA", 8: "JJA"}.get(
        day.month, "SON")


__all__ = ["BaselineError", "Score", "grid_hours", "target_day", "day_ahead", "delays", "last_known_day", "daily",
           "scales", "naive", "forecast", "score", "common_days", "season"]
