"""Named sets of runs made together and written to the ledger as one batch (roadmap day 27).

    kaze run baselines          # the three baselines of day 26, as ledger runs
    kaze run physics-window     # the physics baseline with k fitted over 14, 28 or 56 days

Every run of a suite goes through the backtest harness the same way (one model
per area, refitted every day, cut at the table's `known_through`), and all of
them are scored on the **same** slots: the area-days where every run of the
suite and the actual have all 48 slots (`kaze.backtest.baselines.compare`). So
the runs of one batch are like for like by construction, and the ledger's
`eval` hash says so.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd

from kaze.backtest import baselines as bb
from kaze.backtest import harness as bh
from kaze.errors import KazeError
from kaze.experiments import ledger as xl


class SuiteError(KazeError, ValueError):
    """An unknown suite, or one that can't be run on this table."""


@dataclass(frozen=True)
class Spec:
    """One run: its name, the model's class name and params, how to make a fresh one, the harness window."""
    name: str
    model: str
    params: dict
    make: Callable[[], object]
    window_days: int | None
    run_kwargs: dict = field(default_factory=dict)


def _physics(window: int, min_days: int) -> Spec:
    return Spec(name=f"physics, k over {window} days", model="Physics",
                params={"column": bb.PHYS, "window_days": window, "min_days": min_days},
                make=lambda: bb.Physics(window_days=window, min_days=min_days), window_days=window)


SUITES: dict[str, dict] = {
    "baselines": {
        "about": "day 26's three baselines, as ledger runs",
        "runs": [Spec("persistence", "Persistence", {}, bb.Persistence, 1),
                 Spec("7-day slot average", "SlotMean", {"days": 7}, lambda: bb.SlotMean(7), 7),
                 _physics(28, 14)],
    },
    "physics-window": {
        "about": "how many days the physics scale k is fitted over (min_days = half the window)",
        "runs": [_physics(14, 7), _physics(28, 14), _physics(56, 28)],
    },
}


def specs(suite: str) -> list[Spec]:
    if suite not in SUITES:
        raise SuiteError(f"unknown suite {suite!r}; one of {sorted(SUITES)}")
    return list(SUITES[suite]["runs"])


def run_suite(table: pd.DataFrame, suite: str | list[Spec], *, target: str = bb.TARGET, first=None,
              last=None, data: dict | None = None, ledger=xl.LEDGER, batch: str | None = None,
              notes: str = "", by=("area", "season"), write: bool = True,
              at: dt.datetime | None = None) -> tuple[list[dict], pd.DataFrame]:
    """Run every spec through the harness, score them on their common complete area-days, and write
    one ledger line per run (all with the same `batch`). Returns (the lines, the compared slots)."""
    runs = specs(suite) if isinstance(suite, str) else list(suite)
    if not runs:
        raise SuiteError("no runs")
    names = [s.name for s in runs]
    if len(set(names)) != len(names):
        raise SuiteError(f"two runs with one name: {names}")
    at = (at or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).replace(microsecond=0)
    label = suite if isinstance(suite, str) else "custom"
    batch = batch or f"{label}-{at.strftime('%Y%m%dT%H%M%SZ')}"
    results = {s.name: bh.run(table, s.make, target=target, first=first, last=last, per_group=True,
                              window_days=s.window_days, **s.run_kwargs) for s in runs}
    cmp = bb.compare(results)
    if cmp.empty:
        raise SuiteError("no area-day where every run and the actual have all 48 slots")
    data = data if data is not None else xl.data_info(table)
    code, env = xl.code_version(), xl.environment()
    out = []
    for s in runs:
        r = results[s.name]
        preds = cmp[[*bb.KEYS, "actual"]].assign(pred=cmp[s.name].to_numpy(float))
        settings = {**r.settings, "scored_on": "common complete area-days of the batch",
                    "forecast_rows": int(r.predictions["pred"].notna().sum()),
                    "skipped_area_days": len(r.skipped), "fits": len(r.fits)}
        e = xl.entry(preds, name=s.name, model=s.model, params=s.params, settings=settings, data=data,
                     by=by, batch=batch, notes=notes, code=code, env=env, at=at)
        out.append(xl.append(e, ledger) if write else e)
    return out, cmp


def real_table() -> tuple[pd.DataFrame, dict]:
    """Day 22's feature table from the committed data with day 26's `phys_pu` joined, and where it came
    from (the feature cache key). The same inputs `python -m kaze.backtest --report` uses."""
    from kaze.features import build, read
    from kaze.physics import baseline as bl
    from kaze.physics import baseline_report as br
    from kaze.physics import clearsky as cs
    from kaze.physics import pv
    from kaze.weather import forecast as fc
    from kaze.weather import index as wi
    w, where = wi.load_weights(), cs.cells()
    hourly = br.area_pv(bl.day_ahead(fc.load_forecast()), w, pv.DEFAULT, {}, where)
    phys = bb.hourly_to_slots(hourly, w, where)
    built = build()
    table = bb.with_physics(read(built), phys)
    return table, {"features_key": built.key, "built_from": "kaze.features.build() + with_physics(phys_pu)"}


__all__ = ["SUITES", "Spec", "SuiteError", "real_table", "run_suite", "specs"]
