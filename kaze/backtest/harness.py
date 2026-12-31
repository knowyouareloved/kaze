"""Rolling-origin backtests: train on the past, forecast the next day, step forward (roadmap day 25).

    from kaze.backtest import run, score
    res = run(table, MyModel, target="target_potential_mw", first="2025-04-01", last="2026-11-30")
    score(res.predictions, by=["area"])

Every model in kaze is judged this way and no other. There is no random split
anywhere: a random split puts tomorrow in the training set and the score says
nothing about a real evening.

**The loop.** For each target day D from `first` to `last` (every `step_days`):

1. **the cut-off.** For each group (an area) the newest day the model may learn
   from. By default it is read from the table's own `known_through` column
   (day 22: settled by the issue time, 18:00 JST on D−1, and already published,
   so 3 days back for most areas, 9 for Hokkaido, 56 for Tohoku); or it is
   D − `lag_days` (one number, or one per group). It must be before D, or the
   run stops with `LeakageError`.
2. **the training rows.** Rows of that group with date ≤ cut-off, and with
   date > cut-off − `window_days` if a window is set (else everything since the
   start: an expanding window). A group with fewer than `min_train_days`
   distinct days isn't forecast that day; the day is listed in `skipped` with
   the reason, not dropped silently.
3. **fit.** A fresh model (`make_model()`) is fitted on them, on the first day
   and then every `refit_every` target days. In between, the last fitted model
   is reused, and its older cut-off is what the predictions say they learned
   from (`cutoff`). One model per group with `per_group=True`, else one model
   for every group at once, each group cut at its own cut-off.
4. **predict.** The model gets D's rows **without any target column** (every
   column in `targets`, by default every column starting with `target_`, not
   only the one being forecast: `target_solar_mw` would give away
   `target_potential_mw`). It must return one number per row; NaN means "no
   forecast", inf is refused.
5. **keep.** Each row's forecast next to what happened (`actual`, still NaN where
   the truth isn't in the table) goes into `predictions`.

**A model** is any object with

    fit(train: DataFrame, target: str) -> None
    predict(rows: DataFrame) -> array-like, one value per row

`make_model` is a class or any function that returns a new one, so nothing
learned at one origin can survive into the next by accident.

**What the harness can't check.** It only hands a model rows from before the
cut-off, so a model can only see the future if it got it some other way (it
was given the whole table when it was made, or it reads a file). `leak_check()`
catches the first: the model is built from the table, then rebuilt from a copy
with everything after the cut-off overwritten, and the forecast must not move.
The second it can't see, so models keep to their inputs. Whether a row's *features* were known at the
issue time is the feature table's job (day 22's leakage tests), not this one's.

**Scores** (`score()`): MAE, nMAE = Σ|forecast − actual| ÷ Σ actual (the same
definition as the physics baseline, `kaze.physics.baseline.score`), bias = Σ
error ÷ Σ actual and RMSE, over the rows that have both, grouped any way.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np
import pandas as pd

from kaze.errors import KazeError
from kaze.weather.forecast import LeakageError

ALL = "__all__"
DEFAULT_CUTOFF = "known_through"


class BacktestError(KazeError, ValueError):
    """The backtest was set up in a way that can't give an honest score."""


class Model(Protocol):
    def fit(self, train: pd.DataFrame, target: str) -> Any: ...

    def predict(self, rows: pd.DataFrame) -> Any: ...


@dataclass
class Result:
    """What `run()` gives back.

    predictions  one row per forecast row: the keys, `actual`, `pred`,
                 `cutoff` (newest day the model learned from), `fit_day` (the
                 target day it was fitted on), `train_days`, `train_rows`
    skipped      group, date, reason: every target day a group wasn't forecast
    fits         one row per fit: model, fit_day, groups, train_rows, seconds
    """
    predictions: pd.DataFrame
    skipped: pd.DataFrame
    fits: pd.DataFrame
    settings: dict = field(default_factory=dict)


@dataclass
class _Fitted:
    model: Any
    fit_day: dt.date
    cutoffs: dict[str, dt.date]
    train_days: dict[str, int]
    train_rows: dict[str, int]
    age: int = 0


def _as_date(x, name: str) -> dt.date | None:
    if x is None:
        return None
    try:
        return pd.Timestamp(x).date()
    except (TypeError, ValueError) as e:
        raise BacktestError(f"{name} = {x!r}: not a date") from e


def target_columns(table: pd.DataFrame) -> list[str]:
    """Every label column: they're all hidden from `predict`."""
    return [c for c in table.columns if str(c).startswith("target_")]


def origins(first: dt.date, last: dt.date, step_days: int = 1) -> list[dt.date]:
    """The target days, oldest first: first, first + step, … up to last (inclusive)."""
    if step_days < 1:
        raise BacktestError(f"step_days {step_days}: must be ≥ 1")
    if last < first:
        raise BacktestError(f"last {last} is before first {first}")
    n = (last - first).days // step_days + 1
    return [first + dt.timedelta(days=i * step_days) for i in range(n)]


def _lag_cutoff(day: dt.date, group: str, lag_days: int | Mapping[str, int]) -> dt.date:
    lag = lag_days.get(group) if isinstance(lag_days, Mapping) else lag_days
    if lag is None:
        raise BacktestError(f"group {group}: no lag_days given for it")
    if int(lag) != lag or lag < 1:
        raise LeakageError(f"group {group}: lag_days {lag} must be a whole number ≥ 1, "
                           "else the model would learn from the day it forecasts")
    return day - dt.timedelta(days=int(lag))


def _column_cutoff(day: dt.date, group: str, values: np.ndarray, name: str) -> dt.date | None:
    vals = np.unique(values[~np.isnat(values)])
    if len(vals) == 0:
        return None
    if len(vals) > 1:
        raise BacktestError(f"group {group}, {day}: {len(vals)} different {name} values on one day")
    c = vals[0].astype(object)
    if c >= day:
        raise LeakageError(f"group {group}, {day}: {name} = {c} is not before the target day")
    return c


class _Index:
    """The table sorted by group, then date, so a group's rows up to a day are one slice."""

    def __init__(self, t: pd.DataFrame, group: str, date: str):
        self.dates = pd.to_datetime(t[date]).to_numpy(dtype="datetime64[D]")
        self.groups = sorted(t[group].unique())
        self.start, self.stop, self.days, self.udays = {}, {}, {}, {}
        g_arr = t[group].to_numpy()
        i = 0
        for g in self.groups:              # t is already sorted by (group, date)
            n = int((g_arr == g).sum())
            self.start[g], self.stop[g] = i, i + n
            self.days[g] = self.dates[i:i + n]
            self.udays[g] = np.unique(self.days[g])
            i += n

    def rows(self, g: str, lo: np.datetime64 | None, hi: np.datetime64, side_lo: str = "left") -> tuple[int, int]:
        d = self.days[g]
        a = 0 if lo is None else int(np.searchsorted(d, lo, side_lo))
        b = int(np.searchsorted(d, hi, "right"))
        return self.start[g] + a, self.start[g] + b

    def n_days(self, g: str, lo: np.datetime64 | None, hi: np.datetime64) -> int:
        u = self.udays[g]
        return int(np.searchsorted(u, hi, "right") - (0 if lo is None else np.searchsorted(u, lo, "left")))


def run(table: pd.DataFrame, make_model: Callable[[], Model], *, target: str,
        first=None, last=None, step_days: int = 1,
        group: str = "area", date: str = "date", keys: list[str] | None = None,
        cutoff: str | None = DEFAULT_CUTOFF, lag_days: int | Mapping[str, int] | None = None,
        window_days: int | None = None, min_train_days: int = 1, refit_every: int = 1,
        per_group: bool = False, targets: list[str] | None = None) -> Result:
    """Rolling-origin backtest of `make_model` on `table` (see the module docstring).

    table        one row per group × date (× slot or hour): features and targets
    target       the column to forecast
    first, last  the first and last target day (default: the table's)
    cutoff       column holding each row's newest learnable day (default
                 `known_through`); ignored when `lag_days` is given
    lag_days     cut-off = D − lag_days (an int, or {group: int})
    window_days  train only on the newest `window_days` days up to the cut-off
                 (None: everything since the start)
    """
    t0 = time.perf_counter()
    for c in (group, date, target):
        if c not in table.columns:
            raise BacktestError(f"the table has no column {c!r}")
    if lag_days is None and (cutoff is None or cutoff not in table.columns):
        raise BacktestError(f"no cut-off: the table has no {cutoff!r} column and no lag_days was given")
    if window_days is not None and window_days < 1:
        raise BacktestError(f"window_days {window_days}: must be ≥ 1 or None")
    if min_train_days < 1:
        raise BacktestError(f"min_train_days {min_train_days}: must be ≥ 1")
    if refit_every < 1:
        raise BacktestError(f"refit_every {refit_every}: must be ≥ 1")
    if table.empty:
        raise BacktestError("the table is empty")
    hidden = list(dict.fromkeys(targets if targets is not None else target_columns(table)))
    if target not in hidden:
        hidden.append(target)
    keys = keys if keys is not None else [group, date, *[c for c in ("slot", "hour") if c in table.columns]]

    t = table.copy()
    t[group] = t[group].astype(str)
    t[date] = pd.to_datetime(t[date]).dt.date
    t = t.sort_values([group, date], kind="stable").reset_index(drop=True)
    ix = _Index(t, group, date)
    cut_col = (pd.to_datetime(t[cutoff]).to_numpy(dtype="datetime64[D]")
               if lag_days is None else None)
    shown = t.drop(columns=[c for c in hidden if c in t.columns])   # what predict() may see
    actual = pd.to_numeric(t[target], errors="coerce").to_numpy(float)

    first = _as_date(first, "first") or t[date].min()
    last = _as_date(last, "last") or t[date].max()
    slots = {g: [g] for g in ix.groups} if per_group else {ALL: ix.groups}
    fitted: dict[str, _Fitted | None] = {s: None for s in slots}

    preds, skipped, fits = [], [], []
    for day in origins(first, last, step_days):
        d64 = np.datetime64(day, "D")
        for slot, members in slots.items():
            # today's rows and the cut-off each group would have today
            today: dict[str, tuple[int, int]] = {}
            cut_today: dict[str, dt.date] = {}
            for g in members:
                lo, hi = ix.rows(g, d64, d64)
                if hi <= lo:
                    continue          # nothing to forecast for this group today
                c = (_lag_cutoff(day, g, lag_days) if lag_days is not None
                     else _column_cutoff(day, g, cut_col[lo:hi], cutoff))
                if c is None:
                    skipped.append({group: g, date: day, "reason": f"no {cutoff} on the target day"})
                    continue
                today[g], cut_today[g] = (lo, hi), c
            if not cut_today:
                continue

            f = fitted[slot]
            if f is None or f.age >= refit_every:
                f, secs = _fit(t, ix, cut_today, make_model, target=target, window_days=window_days,
                               min_train_days=min_train_days, day=day)
                if f is not None:
                    fits.append({"model": slot, "fit_day": day, "groups": ",".join(sorted(f.cutoffs)),
                                 "train_rows": sum(f.train_rows.values()), "seconds": secs})
                fitted[slot] = f
            if f is None:
                for g in cut_today:
                    skipped.append({group: g, date: day,
                                    "reason": f"fewer than {min_train_days} training day(s) by {cut_today[g]}"})
                continue
            f.age += 1

            for g in sorted(cut_today):
                if g not in f.cutoffs:
                    skipped.append({group: g, date: day,
                                    "reason": f"fewer than {min_train_days} training day(s) at the last fit "
                                              f"({f.fit_day})"})
                    continue
                lo, hi = today[g]
                p = _predict(f.model, shown.iloc[lo:hi].reset_index(drop=True), day, g)
                out = t.iloc[lo:hi][keys].copy()
                out["actual"] = actual[lo:hi]
                out["pred"] = p
                out["cutoff"] = f.cutoffs[g]
                out["fit_day"] = f.fit_day
                out["train_days"] = f.train_days[g]
                out["train_rows"] = f.train_rows[g]
                preds.append(out)

    pcols = [*keys, "actual", "pred", "cutoff", "fit_day", "train_days", "train_rows"]
    predictions = (pd.concat(preds, ignore_index=True) if preds else pd.DataFrame(columns=pcols))
    if len(predictions):
        predictions = predictions.sort_values(keys, kind="stable").reset_index(drop=True)
    settings = {"target": target, "first": str(first), "last": str(last), "step_days": step_days,
                "cutoff": None if lag_days is not None else cutoff,
                "lag_days": dict(lag_days) if isinstance(lag_days, Mapping) else lag_days,
                "window_days": window_days, "min_train_days": min_train_days, "refit_every": refit_every,
                "per_group": per_group, "hidden": hidden, "seconds": round(time.perf_counter() - t0, 3)}
    return Result(predictions=predictions,
                  skipped=pd.DataFrame(skipped, columns=[group, date, "reason"]),
                  fits=pd.DataFrame(fits, columns=["model", "fit_day", "groups", "train_rows", "seconds"]),
                  settings=settings)


def _fit(t: pd.DataFrame, ix: _Index, cut: dict[str, dt.date], make_model, *, target: str,
         window_days: int | None, min_train_days: int, day: dt.date) -> tuple[_Fitted | None, float]:
    """Fit a fresh model on every group's rows up to its own cut-off."""
    ok, n_days, n_rows, spans = {}, {}, {}, []
    for g in sorted(cut):
        hi = np.datetime64(cut[g], "D")
        lo = None if window_days is None else hi - np.timedelta64(window_days - 1, "D")
        a, b = ix.rows(g, lo, hi)
        nd = ix.n_days(g, lo, hi)
        if nd >= min_train_days and b > a:
            if ix.dates[b - 1] > hi or ix.dates[b - 1] >= np.datetime64(day, "D"):   # can't happen; it matters
                raise LeakageError(f"{day}: group {g} has training rows after its cut-off {cut[g]}")
            ok[g], n_days[g], n_rows[g] = cut[g], nd, b - a
            spans.append((a, b))
    if not ok:
        return None, 0.0
    if len(spans) == 1:
        train = t.iloc[spans[0][0]:spans[0][1]]
    else:
        train = t.iloc[np.concatenate([np.arange(a, b) for a, b in spans])]
    model = make_model()
    s = time.perf_counter()
    model.fit(train.reset_index(drop=True), target)
    return (_Fitted(model=model, fit_day=day, cutoffs=ok, train_days=n_days, train_rows=n_rows),
            round(time.perf_counter() - s, 4))


def _predict(model, rows: pd.DataFrame, day: dt.date, g: str) -> np.ndarray:
    raw = model.predict(rows.reset_index(drop=True))
    try:
        p = np.asarray(raw.to_numpy() if hasattr(raw, "to_numpy") else raw, dtype=float).reshape(-1)
    except (TypeError, ValueError) as e:
        raise BacktestError(f"{day}, group {g}: predict() didn't return numbers ({e})") from e
    if len(p) != len(rows):
        raise BacktestError(f"{day}, group {g}: predict() returned {len(p)} value(s) for {len(rows)} row(s)")
    if np.isinf(p).any():
        raise BacktestError(f"{day}, group {g}: predict() returned inf")
    return p


# ------------------------------------------------------------------ scoring

def score(predictions: pd.DataFrame, by: list[str] | str | None = None, *, actual: str = "actual",
          pred: str = "pred", day: str = "date", group: str = "area") -> pd.DataFrame:
    """Scores over the rows that have both a forecast and an actual: rows, days
    (distinct group × day), MAE, nMAE = Σ|e| ÷ Σ actual, bias = Σ e ÷ Σ actual,
    RMSE. One row per value of `by` (or one row for everything)."""
    by = [by] if isinstance(by, str) else list(by or [])
    d = predictions.dropna(subset=[actual, pred])
    cols = [*by, "rows", "days", "mae", "nmae", "bias", "rmse"]
    if d.empty:
        return pd.DataFrame(columns=cols)

    def one(g: pd.DataFrame) -> dict:
        e = g[pred].to_numpy(float) - g[actual].to_numpy(float)
        tot = float(g[actual].sum())
        nd = len(g[[c for c in (group, day) if c in g.columns]].drop_duplicates())
        return {"rows": len(g), "days": nd, "mae": float(np.abs(e).mean()),
                "nmae": float(np.abs(e).sum() / tot) if tot > 0 else math.nan,
                "bias": float(e.sum() / tot) if tot > 0 else math.nan,
                "rmse": float(np.sqrt((e ** 2).mean()))}

    if not by:
        return pd.DataFrame([one(d)], columns=cols[len(by):])
    out = [{**dict(zip(by, k if isinstance(k, tuple) else (k,))), **one(g)}
           for k, g in d.groupby(by, sort=True)]
    return pd.DataFrame(out, columns=cols)


# ------------------------------------------------------------------ the leak check

POISON = 9.0e9


def _poison(t: pd.DataFrame, rows: pd.Series, only: list[str] | None = None) -> None:
    """Overwrite every numeric value in `rows` (or only the columns `only`), keeping each column's dtype."""
    if not rows.any():
        return
    for c in t.select_dtypes("number").columns:
        if only is not None and c not in only:
            continue
        kind = t[c].dtype
        v = np.iinfo(kind).max // 2 if pd.api.types.is_integer_dtype(kind) else POISON
        t.loc[rows, c] = v


def leak_check(table: pd.DataFrame, build: Callable[[pd.DataFrame], Model], day, *, target: str,
               group: str = "area", date: str = "date", **kwargs) -> pd.DataFrame:
    """Forecast `day` twice: on `table`, and on a copy where every numeric value
    the model may not know is overwritten (every row after its group's
    cut-off, except the target day's own features; every target column on
    the target day; every row of a group not forecast that day). The two
    forecasts must be identical, else `LeakageError`. Returns the forecast.

    `build(table)` makes the model from the table it's given, the way a model
    could get hold of more data than the harness hands it (a lookup table, a
    reference kept from when it was made). A model that only uses what
    `fit()` and `predict()` get can ignore it: `leak_check(t, lambda _: Mean(), …)`.
    What the check can't see is data the model reads from anywhere else (a
    file, a global): keep models to their inputs.
    """
    day = _as_date(day, "day")
    kw = {**kwargs, "first": day, "last": day}
    kw.pop("refit_every", None)
    a = run(table, lambda: build(table), target=target, group=group, date=date, **kw)
    t = table.copy()
    d = pd.to_datetime(t[date]).dt.date
    cut = a.predictions.groupby(group)["cutoff"].first().to_dict() if len(a.predictions) else {}
    hidden = kwargs.get("targets") or target_columns(t)
    g_ = t[group].astype(str)
    for g, c in cut.items():
        _poison(t, (g_ == str(g)) & (d > c) & (d != day))
        _poison(t, (g_ == str(g)) & (d == day), only=hidden)
    _poison(t, ~g_.isin([str(g) for g in cut]))      # groups not forecast that day weren't trained on either
    # the poisoned copy keeps the true actuals out of the comparison
    b = run(t, lambda: build(t), target=target, group=group, date=date, **kw)
    pa_, pb = a.predictions["pred"].to_numpy(float), b.predictions["pred"].to_numpy(float)
    if len(pa_) != len(pb) or not np.array_equal(pa_, pb, equal_nan=True):
        raise LeakageError(f"{day}: the forecast changed when data after the cut-off was overwritten")
    return a.predictions


__all__ = ["ALL", "BacktestError", "LeakageError", "Model", "Result", "leak_check", "origins", "run", "score",
           "target_columns"]
