"""The three baselines, run through the backtest harness (roadmap day 26).

    from kaze.backtest import baselines as bb
    table = bb.with_physics(features(), bb.physics_slots())
    res = bb.run_all(table)                      # {"persistence": Result, "mean7": …, "physics": …}
    bb.compare(res)                              # one row per slot, a column per baseline

Every model kaze trains from day 28 on has to beat these, scored the same way
(`kaze.backtest.run`, then `score()`), on the same slots:

- **persistence** (`Persistence`): each slot as on the newest day the model may
  learn from (the area's cut-off, `known_through`). Through the harness it must
  equal the table's own `lag_potential_mw`, and the report checks that it does.
- **7-day slot average** (`SlotMean`): each slot's mean over the 7 days ending
  on the cut-off, over the days that have a value (like the table's
  `mean7_potential_mw`, which the report checks it against).
- **physics** (`Physics`): day 20's baseline, k × `phys_pu`. `phys_pu` is the
  PV model's output per kW of panels for the slot, from the weather forecast
  known at 18:00 the day before (`physics_slots()`: day 20's `pv_pu`, put on
  slots with day 21's clear-sky split). k, the area's effective capacity, is
  refitted at every origin as Σ target ÷ Σ `phys_pu` over the complete days
  (all 48 slots have both) among the last `window_days` = 28 training days,
  with at least `min_days` = 14 of them; else no forecast. The harness decides
  which days those are, so k can only use what was settled and published by the
  issue time, the same rule as day 20. The report checks the harness's forecast
  against day 21's own slot forecast (`kaze.physics.slots`).

None of them fills anything in: a slot with no history (or no weather) gets
NaN, "no forecast", and is left out of the scores, which are only compared on
the (area, day)s where every baseline and the actual have all 48 slots.

`phys_pu` isn't in day 22's feature table: it needs pvlib and pandas, not SQL.
`with_physics()` joins it on (area, date, slot). It is a feature, not a label:
it only uses forecasts issued by 18:00 the day before (`baseline.day_ahead()`).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable

import numpy as np
import pandas as pd

from kaze import align
from kaze.backtest import harness as bh
from kaze.errors import KazeError

TARGET = "target_potential_mw"
PHYS = "phys_pu"
SLOTS = 48
NAMES = ["persistence", "mean7", "physics"]
LABELS = {"persistence": "persistence", "mean7": "7-day slot average", "physics": "physics"}
KEYS = ["area", "date", "slot"]


class BaselineError(KazeError, ValueError):
    """A baseline was asked for something it can't do honestly."""


def _newest_days(train: pd.DataFrame, n: int) -> pd.DataFrame:
    """Each area's rows on its `n` newest days up to its own newest training day."""
    d = pd.to_datetime(train["date"])
    newest = d.groupby(train["area"]).transform("max")
    return train[d > newest - pd.Timedelta(days=n)]


def _lookup(rows: pd.DataFrame, table: pd.Series) -> np.ndarray:
    """table indexed by (area, slot) → one value per row (NaN where it has none)."""
    if table.empty:
        return np.full(len(rows), np.nan)
    idx = pd.MultiIndex.from_arrays([rows["area"].astype(str).to_numpy(), rows["slot"].to_numpy()])
    return table.reindex(idx).to_numpy(dtype=float)


class SlotMean:
    """Each slot's mean over the `days` newest training days (days without a value skipped).
    `days=1` is persistence."""

    def __init__(self, days: int = 7):
        if days < 1:
            raise BaselineError(f"days {days}: must be ≥ 1")
        self.days = days

    def fit(self, train: pd.DataFrame, target: str) -> None:
        t = _newest_days(train, self.days)
        self.table = t.assign(area=t["area"].astype(str)).groupby(["area", "slot"])[target].mean()

    def predict(self, rows: pd.DataFrame) -> np.ndarray:
        return _lookup(rows, self.table)


class Persistence(SlotMean):
    """Each slot as on the newest training day."""

    def __init__(self):
        super().__init__(days=1)


class Physics:
    """k × `column`, k = Σ target ÷ Σ `column` over the complete days among the
    `window_days` newest training days, refitted per area at every fit."""

    def __init__(self, column: str = PHYS, window_days: int = 28, min_days: int = 14):
        if window_days < 1 or not 1 <= min_days <= window_days:
            raise BaselineError(f"window_days {window_days}, min_days {min_days}: need 1 ≤ min_days ≤ window_days")
        self.column, self.window_days, self.min_days = column, window_days, min_days

    def fit(self, train: pd.DataFrame, target: str) -> None:
        if self.column not in train.columns:
            raise BaselineError(f"the table has no {self.column!r} column: join it with with_physics() first")
        t = _newest_days(train, self.window_days)
        t = t.dropna(subset=[target, self.column])
        t = t.assign(area=t["area"].astype(str))
        day = t.groupby(["area", "date"]).agg(a=(target, "sum"), p=(self.column, "sum"), n=(target, "size"))
        day = day[day["n"] == SLOTS]
        per = day.groupby(level="area").agg(a=("a", "sum"), p=("p", "sum"), n=("n", "size"))
        per = per[(per["n"] >= self.min_days) & (per["p"] > 0)]
        self.k = (per["a"] / per["p"]).to_dict()
        self.days_used = per["n"].astype(int).to_dict()

    def predict(self, rows: pd.DataFrame) -> np.ndarray:
        k = rows["area"].astype(str).map(self.k).to_numpy(dtype=float)
        return k * rows[self.column].to_numpy(dtype=float)


# the settings each baseline runs with: the window is only what the model needs,
# which keeps every fit small (a longer one gives the same forecast)
SETUPS: dict[str, tuple[Callable[[], object], int]] = {
    "persistence": (Persistence, 1),
    "mean7": (lambda: SlotMean(7), 7),
    "physics": (Physics, 28),
}


# ------------------------------------------------------------------ phys_pu per slot

def physics_slots(fcst: pd.DataFrame | None = None, weights: pd.DataFrame | None = None,
                  where: dict | None = None, setup=None) -> pd.DataFrame:
    """`phys_pu` per area, day and slot from the archived forecasts as known at
    18:00 the day before: area, date, slot, phys_pu.

    The hourly `pv_pu` is day 20's (`baseline_report.area_pv(baseline.day_ahead(…))`),
    put on slots with day 21's default clear-sky split (`kaze.physics.slots`)."""
    from kaze.physics import baseline as bl
    from kaze.physics import baseline_report as br
    from kaze.physics import clearsky as cs
    from kaze.physics import pv
    from kaze.weather import forecast as fc
    from kaze.weather import index as wi
    fcst = fc.load_forecast() if fcst is None else fcst
    weights = wi.load_weights() if weights is None else weights
    where = cs.cells() if where is None else where
    hourly = br.area_pv(bl.day_ahead(fcst), weights, setup or pv.DEFAULT, {}, where)
    return hourly_to_slots(hourly, weights, where)


def hourly_to_slots(hourly: pd.DataFrame, weights: pd.DataFrame, where: dict, column: str = "pv_pu",
                    method: str = align.DEFAULT_METHOD) -> pd.DataFrame:
    """An hourly per-kW series (time = hour end, area, `column`) → area, date, slot, phys_pu."""
    from kaze.physics import slots as ps
    cols = ["area", "date", "slot", PHYS]
    h = hourly.dropna(subset=[column])
    if h.empty:
        return pd.DataFrame(columns=cols)
    days = pd.DataFrame({"area": h["area"].astype(str).to_numpy(),
                         "day": align.hour_day(h["time"])}).drop_duplicates()
    shape = ps.area_shape(days, weights, where) if method == "clearsky" else None
    s = ps.to_slots(h[["time", "area", column]], method, shape, column)
    s = s.dropna(subset=[column])
    out = pd.DataFrame({"area": s["area"].astype(str).to_numpy(), "date": s["day"],
                        "slot": align.slot_of_day(s["start"]).astype("int32"), PHYS: s[column].to_numpy(float)})
    return out.sort_values(["area", "date", "slot"]).reset_index(drop=True)[cols]


def with_physics(table: pd.DataFrame, phys: pd.DataFrame) -> pd.DataFrame:
    """The feature table with `phys_pu` joined on (area, date, slot): NaN where there's no weather."""
    if PHYS in table.columns:
        raise BaselineError(f"the table already has a {PHYS!r} column")
    p = phys[["area", "date", "slot", PHYS]].copy()
    p["area"] = p["area"].astype(str)
    p["date"] = pd.to_datetime(p["date"]).dt.date
    p["slot"] = p["slot"].astype(int)
    if p.duplicated(["area", "date", "slot"]).any():
        raise BaselineError("phys_pu has two values for one (area, date, slot)")
    t = table.copy()
    t["_area"] = t["area"].astype(str)
    t["_date"] = pd.to_datetime(t["date"]).dt.date
    t["_slot"] = t["slot"].astype(int)
    out = t.merge(p.rename(columns={"area": "_area", "date": "_date", "slot": "_slot"}),
                  on=["_area", "_date", "_slot"], how="left", validate="many_to_one")
    if len(out) != len(table):
        raise BaselineError("joining phys_pu changed the number of rows")
    return out.drop(columns=["_area", "_date", "_slot"])


# ------------------------------------------------------------------ run and compare

def run_all(table: pd.DataFrame, names: list[str] | None = None, *, target: str = TARGET,
            first=None, last=None, **kwargs) -> dict[str, bh.Result]:
    """Each baseline through the harness: one model per area, refitted every day,
    cut at the table's `known_through`."""
    out = {}
    for name in names or NAMES:
        if name not in SETUPS:
            raise BaselineError(f"unknown baseline {name!r}; one of {list(SETUPS)}")
        make, window = SETUPS[name]
        out[name] = bh.run(table, make, target=target, first=first, last=last, per_group=True,
                           window_days=window, **kwargs)
    return out


def compare(results: dict[str, bh.Result], *, complete: bool = True) -> pd.DataFrame:
    """One row per forecast slot: area, date, slot, actual, then one column per
    baseline. With `complete`, only the (area, day)s where every baseline and the
    actual have all 48 slots, so every baseline is scored on the same rows."""
    m = None
    for name, r in results.items():
        p = r.predictions[[*KEYS, "actual", "pred"]].rename(columns={"pred": name})
        m = p if m is None else m.merge(p.drop(columns="actual"), on=KEYS, how="outer")
    if m is None:
        return pd.DataFrame(columns=[*KEYS, "actual"])
    if m.duplicated(KEYS).any():
        raise BaselineError("two forecasts for one (area, date, slot)")
    if complete:
        ok = m.dropna(subset=["actual", *results]).groupby(["area", "date"]).size()
        keep = ok[ok == SLOTS].index
        m = m[pd.MultiIndex.from_frame(m[["area", "date"]]).isin(keep)]
    return m.sort_values(KEYS).reset_index(drop=True)


def season(day: dt.date) -> str:
    """DJF, MAM, JJA or SON (the same seasons as day 20's report)."""
    from kaze.physics.baseline import season as s
    return s(day)


def scores(cmp: pd.DataFrame, by: list[str] | str | None = None, names: list[str] | None = None) -> pd.DataFrame:
    """MAE, nMAE, bias, RMSE (`harness.score()`) for each baseline on `cmp`'s rows,
    grouped by `by` (e.g. ["area", "season"]); long: baseline, *by, rows, days, mae, nmae, bias, rmse."""
    by = [by] if isinstance(by, str) else list(by or [])
    names = names or [c for c in NAMES if c in cmp.columns]
    c = cmp.copy()
    if "season" in by and "season" not in c.columns:
        c["season"] = [season(d) for d in c["date"]]
    cols = list(dict.fromkeys([*by, "area", "date", "actual"]))
    parts = []
    for n in names:
        s = bh.score(c[cols].assign(pred=c[n].to_numpy(float)), by=by)
        s.insert(0, "baseline", n)
        parts.append(s)
    return pd.concat(parts, ignore_index=True)


__all__ = [
    "KEYS",
    "LABELS",
    "NAMES",
    "PHYS",
    "SETUPS",
    "TARGET",
    "BaselineError",
    "Persistence",
    "Physics",
    "SlotMean",
    "compare",
    "hourly_to_slots",
    "physics_slots",
    "run_all",
    "scores",
    "season",
    "with_physics",
]
