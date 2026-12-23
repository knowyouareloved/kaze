"""A few days, and many areas at once.

`days()`: how unevenly the switched-off energy is spread over a year. The Lorenz
curve ranks the days from the most to the least curtailed and follows how fast
the total fills up.

`together()`: do neighbours curtail on the same days? They share the season and
the calendar, so they would even if the weather over one said nothing about the
other. The *lift* takes that out: both-curtailed days divided by the number
expected if, within each month of the record and each kind of day (working or
off), the areas picked their days independently. Lift 1 = nothing beyond season
and calendar; 2 = twice as many shared days as that.

`company()`: how much of one area's switched-off energy fell in half hours when
other areas on the same frequency were switching off too. Those neighbours are
where a surplus would otherwise go.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from kaze.analysis import stats

BLOCK_DAYS = 14
HZ50, HZ60 = ["01", "02", "03"], ["04", "05", "06", "07", "08", "09"]
MIN_DAYS = 20


def days(m: pd.DataFrame, area: str, fy: int, top: int = 10) -> dict | None:
    """Concentration of one area's curtailed energy over one full fiscal year."""
    x = m[(m["area"] == area) & (m["fy"] == fy)]["curtailed_mwh"].to_numpy()
    if len(x) < 365 or x.sum() == 0:
        return None
    _, y = stats.lorenz(x)
    return {"days": len(x), "gwh": float(x.sum() / 1000), "gini": stats.gini(x), "top_share": float(y[top]),
            "days_for_half": int(np.searchsorted(y, 0.5)), "days_for_90": int(np.searchsorted(y, 0.9)),
            "largest_day_gwh": float(x.max() / 1000)}


def _pair(m: pd.DataFrame, a: str, b: str) -> pd.DataFrame:
    w = m[m["area"].isin([a, b])].pivot(index="date", columns="area", values="material").dropna()
    off = m[m["area"] == a].set_index("date")["day_off"].reindex(w.index)
    key = [w.index.strftime("%Y-%m"), off.to_numpy()]
    chance = w.groupby(key).transform("mean")
    return pd.DataFrame({"both": w[a] * w[b], "expected": chance[a] * chance[b], "n_a": w[a], "n_b": w[b]})


def lift(m: pd.DataFrame, a: str, b: str, reps: int = 1000, seed: int = 17) -> dict:
    p = _pair(m, a, b)
    both, exp = p["both"].to_numpy(), p["expected"].to_numpy()
    rng = np.random.default_rng(seed)
    logs = []
    for _ in range(reps):
        ix = stats.block_indices(len(p), BLOCK_DAYS, rng)
        logs.append(np.log(both[ix].sum() / exp[ix].sum()) if both[ix].sum() > 0 else np.nan)
    est = both.sum() / exp.sum()
    lo, hi = stats.interval(np.exp(logs))
    return {"a": a, "b": b, "days_a": int(p["n_a"].sum()), "days_b": int(p["n_b"].sum()), "both": int(both.sum()),
            "expected": float(exp.sum()), "lift": float(est), "low": lo, "high": hi,
            "p": stats.normal_p(np.log(est) / np.nanstd(logs)) if est > 0 else 1.0}


def together(m: pd.DataFrame, reps: int = 1000) -> list[dict]:
    """Every pair of areas with enough curtailed days, Holm-adjusted together."""
    n = m.groupby("area")["material"].sum()
    out = [lift(m, a, b, reps) for a, b in combinations(sorted(n.index[n >= MIN_DAYS]), 2)]
    for r, q in zip(out, stats.holm([r["p"] for r in out])):
        r["p_holm"] = q
    return out


def company(s: pd.DataFrame, area: str) -> dict:
    """Share of the area's curtailed energy by how many others on its frequency
    were also switching off in that half hour."""
    zone = HZ60 if area in HZ60 else HZ50
    c = s[s["area"].isin(zone)].pivot(index="start", columns="area", values="curtailed").dropna()
    others = (c.drop(columns=area) > 0).sum(axis=1)
    e = c[area].groupby(others).sum() / c[area].sum()
    return {"others": len(zone) - 1, "alone": float(e.get(0, 0.0)), "with_any": float(1 - e.get(0, 0.0)),
            "with_most": float(e[e.index >= 3].sum()) if len(zone) > 3 else None}


def study(s: pd.DataFrame, m: pd.DataFrame, reps: int = 1000) -> dict:
    areas = sorted(m["area"].unique())
    return {"days": {a: {str(fy): r for fy in (2024, 2025) if (r := days(m, a, fy))} for a in areas},
            "together": together(m, reps), "company": {a: company(s, a) for a in areas}}
