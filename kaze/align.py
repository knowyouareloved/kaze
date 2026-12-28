"""Time alignment: the hourly weather on the grid's 30-minute slots, JST throughout (day 21).

Three clocks meet in kaze, and each one was read (and, where possible, measured)
on an earlier day:

- **grid slots** (`kaze.grid.parse`, day 04/06): `start` is the slot's start in
  Asia/Tokyo, the value is the mean over ``[start, start + 30 min)``. Kyushu
  writes the slot's end (``0:30`` … ``24:00``), the other areas its start; the
  parser turns both into `start`. The slot that **ends at 0:00** starts at 23:30
  and belongs to the day it starts on (Kyushu writes it ``24:00`` on that day).
- **Open-Meteo radiation** (ERA5 observed, JMA MSM forecasts; day 15/16): the
  row labelled ``t`` is the mean over the hour ``(t − 1 h, t]`` that *ends* at
  ``t`` ("backward-averaged"). Day 19 measured it on the real files: the middle
  of ERA5's sunshine sits −0.9 minutes from the clear sky of the hour ending at
  the label, against +59.1 for the hour starting there. So the hour labelled
  ``00:00`` on D+1 is 23:00–24:00 on D, belongs to day D, and lives in the
  **next month's** raw file when D is the last day of a month.
- **Open-Meteo temperature and cloud cover:** the value at the instant ``t``.

The rules here, one function each:

- `hour_label(start)`: the weather hour a slot sits in is the one labelled
  ``floor(start, 1 h) + 1 h``. Slot 23:30–24:00 on D → label 00:00 on D+1.
- `slot_day(start)` and `hour_day(label)` give the same JST day for a slot
  and its hour (a test checks every slot of a year).
- **means** (radiation, and anything computed from it, like the PV forecast)
  go to slots with `mean_to_slots()`, in one of three ways:

  - ``"clearsky"`` (the default): the hour's mean is shared between its two
    slots in proportion to the clear-sky irradiance of each slot (day 19's
    interval means), ``slot = hour × cs_slot ÷ mean(cs_first, cs_second)``.
    The two slots average back to the hour exactly, and at sunrise the first
    half-hour gets less than the second, as it should. An hour whose clear
    sky is 0 (night) is split evenly.
  - ``"step"``: both slots get the hour's mean. Also exact on the hour, but the
    sunrise slot gets half the hour's light it never saw.
  - ``"centre"``: the hour's mean is treated as the value at the middle of the
    hour (label − 30 min) and interpolated linearly to the middle of each slot.
    Smooth, but it doesn't add up to the hour and it needs the neighbouring
    hours.

  What is **never** done: interpolating between the labels as if a mean were
  the value at its label. That shifts the whole day by 30 minutes.
- **instants** (temperature, cloud cover) go to slots with
  `instant_to_slots()`: the slot's mean of a straight line between the two
  labels around it, which is the value at the slot's middle:
  ``0.75 v(L − 1 h) + 0.25 v(L)`` for the first half of the hour ending at
  ``L``, ``0.25 v(L − 1 h) + 0.75 v(L)`` for the second.
- `slots_to_hours()` goes back: an hour is the mean of its two slots, only when
  both are there (what `kaze.physics.baseline.grid_hours` does for the grid).

Nothing is filled in: a slot whose hour (or a needed neighbour, or the clear-sky
shape) is missing comes out as NaN. Times without a time zone are refused; any
other zone is converted to JST, which has no daylight saving.

    from kaze import align
    align.hour_label(grid["start"])                       # which weather hour each slot sits in
    align.weather_to_slots(obs, shape=clear_sky_slots)    # the weather, per point and slot
    align.mean_to_slots(hourly_fc, ["physics"], keys=["area"], shape=area_clear_sky)
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from kaze.errors import KazeError

JST = "Asia/Tokyo"
SLOT = pd.Timedelta("30min")
HOUR = pd.Timedelta("1h")
METHODS = ("clearsky", "step", "centre")
DEFAULT_METHOD = "clearsky"
SHAPE_COLUMN = "cs_ghi_wm2"
MEANS = ["ghi_wm2", "dni_wm2", "dhi_wm2"]
INSTANTS = ["temp_c", "cloud_pct"]
# a clear-sky hour below this (W/m², as a mean of its two slots) counts as night: split evenly
DARK_WM2 = 1e-9


class AlignError(KazeError, ValueError):
    """Times that can't be aligned honestly (no time zone, off the grid, duplicated)."""


# ------------------------------------------------------------------ the clocks

def jst(times, what: str = "times") -> pd.DatetimeIndex:
    """`times` as a tz-aware DatetimeIndex in JST. Naive times are refused:
    whether they meant JST or UTC is exactly the mistake this module exists to stop."""
    t = pd.DatetimeIndex(times)
    if t.tz is None:
        raise AlignError(f"{what} have no time zone; say whether they are JST or UTC")
    return t.tz_convert(JST)


def _on(t: pd.DatetimeIndex, step: pd.Timedelta, what: str) -> None:
    off = (t - t.floor(step)) if len(t) else t
    if len(t) and (np.asarray(off != pd.Timedelta(0))).any():
        bad = t[np.asarray(off != pd.Timedelta(0))][0]
        raise AlignError(f"{what} must sit on the {'hour' if step == HOUR else 'half hour'}: {bad}")


def hour_label(starts) -> pd.DatetimeIndex:
    """The label of the weather hour a slot sits in: floor(start, 1 h) + 1 h (the hour's END).
    The slot 23:30–24:00 on D gets 00:00 on D+1."""
    s = jst(starts, "slot starts")
    _on(s, SLOT, "slot starts")
    return s.floor("h") + HOUR


def slot_starts(labels) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]:
    """The two slots inside the hour ending at each label: (label − 60 min, label − 30 min)."""
    t = jst(labels, "hour labels")
    _on(t, HOUR, "hour labels")
    return t - HOUR, t - SLOT


def slot_end(starts) -> pd.DatetimeIndex:
    s = jst(starts, "slot starts")
    _on(s, SLOT, "slot starts")
    return s + SLOT


def slot_day(starts) -> np.ndarray:
    """The JST day a slot belongs to: the day it starts on (the 23:30 slot stays on its day)."""
    s = jst(starts, "slot starts")
    return np.asarray(s.normalize().tz_localize(None).date, dtype="object")


def hour_day(labels) -> np.ndarray:
    """The JST day an hour belongs to: labels 01:00 … 24:00 (= the next day's 00:00) are one day."""
    t = jst(labels, "hour labels") - HOUR
    return np.asarray(t.normalize().tz_localize(None).date, dtype="object")


def slot_of_day(starts) -> np.ndarray:
    """0 … 47, like the store's `slot` column."""
    s = jst(starts, "slot starts")
    return np.asarray(s.hour * 2 + s.minute // 30, dtype=int)


# ------------------------------------------------------------------ helpers

def _keys(keys: Sequence[str] | str | None) -> list[str]:
    if keys is None:
        return []
    return [keys] if isinstance(keys, str) else list(keys)


def _check_unique(df: pd.DataFrame, cols: list[str], what: str) -> None:
    dup = df.duplicated(cols, keep=False)
    if dup.any():
        first = df.loc[dup, cols].iloc[0].to_dict()
        raise AlignError(f"{what}: {int(dup.sum())} rows share a key, e.g. {first}")


def _hourly(df: pd.DataFrame, columns: list[str], keys: list[str]) -> pd.DataFrame:
    missing = [c for c in ["time", *keys, *columns] if c not in df.columns]
    if missing:
        raise AlignError(f"hourly table has no column(s) {missing}")
    h = df[[*keys, "time", *columns]].copy()
    h["time"] = jst(h["time"], "hour labels")
    _on(pd.DatetimeIndex(h["time"]), HOUR, "hour labels")
    _check_unique(h, [*keys, "time"], "hourly table")
    return h.reset_index(drop=True)


def _shift(h: pd.DataFrame, columns: list[str], keys: list[str], by: pd.Timedelta, suffix: str) -> pd.DataFrame:
    """Each row with the values of the row `by` later on the same keys (NaN if there is none)."""
    other = h[[*keys, "time", *columns]].copy()
    other["time"] = other["time"] - by
    return h.merge(other, on=[*keys, "time"], how="left", suffixes=("", suffix))


def _expand(h: pd.DataFrame, keys: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    t = pd.DatetimeIndex(h["time"])
    a, b = h.copy(), h.copy()
    a.insert(len(keys), "start", t - HOUR)
    b.insert(len(keys), "start", t - SLOT)
    return a, b


def _out(a: pd.DataFrame, b: pd.DataFrame, keys: list[str], columns: list[str]) -> pd.DataFrame:
    out = pd.concat([a, b], ignore_index=True)
    out = out[[*keys, "start", "time", *columns]].rename(columns={"time": "hour"})
    return out.sort_values([*keys, "start"], kind="stable").reset_index(drop=True)


# ------------------------------------------------------------------ hours → slots

def mean_to_slots(hourly: pd.DataFrame, columns: Sequence[str], keys: Sequence[str] | str | None = ("area", "point"),
                  *, method: str = DEFAULT_METHOD, shape: pd.DataFrame | None = None,
                  shape_column: str = SHAPE_COLUMN) -> pd.DataFrame:
    """Hour means (labelled by the hour's end, `time`) → two rows per hour, one per slot.

    Returns keys…, `start` (slot start, JST), `hour` (the label it came from), columns.
    `method` is one of METHODS (see the module docstring). ``"clearsky"`` needs
    `shape`: keys…, `start`, `shape_column` per slot (e.g. `kaze.physics.clearsky`'s
    `point_slots()` or `area_slots()` with `time`/`start` as the slot start)."""
    columns, keys = list(columns), _keys(keys)
    if method not in METHODS:
        raise AlignError(f"unknown method {method!r}; one of {METHODS}")
    h = _hourly(hourly, columns, keys)
    if method == "centre":
        h = _shift(h, columns, keys, -HOUR, "_prev")     # the row one hour earlier
        h = _shift(h, columns, keys, HOUR, "_next")      # the row one hour later
        a, b = _expand(h, keys)
        for c in columns:
            a[c] = 0.25 * h[f"{c}_prev"].to_numpy() + 0.75 * h[c].to_numpy()
            b[c] = 0.75 * h[c].to_numpy() + 0.25 * h[f"{c}_next"].to_numpy()
        return _out(a, b, keys, columns)
    a, b = _expand(h, keys)
    if method == "step":
        return _out(a, b, keys, columns)
    # clearsky
    if shape is None:
        raise AlignError("method 'clearsky' needs the clear-sky shape per slot (shape=…)")
    s = shape.rename(columns={"time": "start"}) if "start" not in shape.columns else shape
    miss = [c for c in [*keys, "start", shape_column] if c not in s.columns]
    if miss:
        raise AlignError(f"shape has no column(s) {miss}")
    s = s[[*keys, "start", shape_column]].copy()
    s["start"] = jst(s["start"], "shape slot starts")
    _check_unique(s, [*keys, "start"], "shape")
    ca = a[[*keys, "start"]].merge(s, on=[*keys, "start"], how="left")[shape_column].to_numpy(dtype=float)
    cb = b[[*keys, "start"]].merge(s, on=[*keys, "start"], how="left")[shape_column].to_numpy(dtype=float)
    if (np.nan_to_num(ca) < 0).any() or (np.nan_to_num(cb) < 0).any():
        raise AlignError(f"the shape column {shape_column!r} has negative values")
    mean = (ca + cb) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        fa = np.where(mean > DARK_WM2, ca / mean, 1.0)
        fb = np.where(mean > DARK_WM2, cb / mean, 1.0)
    unknown = np.isnan(mean)                             # no shape for a slot: no value, not a guess
    fa[unknown] = np.nan
    fb[unknown] = np.nan
    for c in columns:
        v = h[c].to_numpy(dtype=float)
        a[c] = v * fa
        b[c] = v * fb
    return _out(a, b, keys, columns)


def instant_to_slots(hourly: pd.DataFrame, columns: Sequence[str],
                     keys: Sequence[str] | str | None = ("area", "point")) -> pd.DataFrame:
    """Values at the labels (temperature, cloud cover) → each slot's mean of a straight
    line between the labels around it. A slot needs both its labels (L − 1 h and L)."""
    columns, keys = list(columns), _keys(keys)
    h = _hourly(hourly, columns, keys)
    h = _shift(h, columns, keys, -HOUR, "_prev")
    a, b = _expand(h, keys)
    for c in columns:
        prev, cur = h[f"{c}_prev"].to_numpy(dtype=float), h[c].to_numpy(dtype=float)
        a[c] = 0.75 * prev + 0.25 * cur
        b[c] = 0.25 * prev + 0.75 * cur
    return _out(a, b, keys, columns)


def weather_to_slots(df: pd.DataFrame, keys: Sequence[str] | str | None = ("area", "point"), *,
                     means: Sequence[str] | None = None, instants: Sequence[str] | None = None,
                     method: str = DEFAULT_METHOD, shape: pd.DataFrame | None = None,
                     shape_column: str = SHAPE_COLUMN) -> pd.DataFrame:
    """The hourly weather table (`load_observed()`, or forecasts with one lead per
    point and hour) on slots: radiation by `mean_to_slots`, temperature and cloud
    cover by `instant_to_slots`. Other columns are dropped."""
    keys = _keys(keys)
    means = [c for c in MEANS if c in df.columns] if means is None else list(means)
    instants = [c for c in INSTANTS if c in df.columns] if instants is None else list(instants)
    out = mean_to_slots(df, means, keys, method=method, shape=shape, shape_column=shape_column)
    if instants:
        inst = instant_to_slots(df, instants, keys)
        out = out.merge(inst.drop(columns="hour"), on=[*keys, "start"], how="left")
    return out


# ------------------------------------------------------------------ slots → hours

def slots_to_hours(slots: pd.DataFrame, columns: Sequence[str], keys: Sequence[str] | str | None = ("area",),
                   *, start: str = "start") -> pd.DataFrame:
    """Slot means → hour means labelled like Open-Meteo (the hour's END, `time`).
    An hour with one of its slots missing (no row, or NaN) is left out."""
    columns, keys = list(columns), _keys(keys)
    s = slots[[*keys, start, *columns]].copy()
    s[start] = jst(s[start], "slot starts")
    _on(pd.DatetimeIndex(s[start]), SLOT, "slot starts")
    _check_unique(s, [*keys, start], "slot table")
    s["time"] = hour_label(s[start])
    s = s.dropna(subset=columns)
    g = s.groupby([*keys, "time"], sort=True)
    out = g[columns].mean()
    out = out[g.size() == 2].reset_index()
    return out[[*keys, "time", *columns]]


__all__ = ["AlignError", "JST", "SLOT", "HOUR", "METHODS", "DEFAULT_METHOD", "jst", "hour_label", "slot_starts",
           "slot_end", "slot_day", "hour_day", "slot_of_day", "mean_to_slots", "instant_to_slots",
           "weather_to_slots", "slots_to_hours"]
