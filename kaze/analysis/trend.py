"""Is curtailment rising?

"Kyushu switched off 5.5% last year and 9.1% this year" is true and not yet an
answer, for three reasons this module takes in turn.

1. **Compare like with like.** Curtailment lives in spring, and the first and
   last fiscal years in the files are cut short. `season()` compares the same
   calendar days, 1 April to 30 November, in FY2024, FY2025 and FY2026
   (Tohoku to 31 October, the last day it has published).
2. **Allow for the season, and for days that come in runs.** `slope()` fits a
   straight line through the daily values after taking out a yearly wave, with
   Newey-West errors; nine areas are tested, so the p-values are Holm-adjusted.
   Then it adds what sun, demand and nuclear were each day: the slope that is
   left is a change those three don't account for.
3. **Three years are three draws.** Days within one spring share that spring's
   weather, outages and reactors, and no daily method can see how different
   another year might have been. `yearly()` treats each year as one observation,
   which is what the question "is it rising?" is about, and `kyushu_history()`
   sets the change against the older yearly rates the government published.

`explained()` splits a change between years into *how often* days with little
room came up and *how much* was switched off on days with the same room
(Kitagawa's decomposition). It is bookkeeping, not proof of a cause.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from kaze.analysis import stats
from kaze.analysis.hokuriku import published

YEARS = (2024, 2025, 2026)
LAST_MONTH = {"02": 10}           # everyone else: november
BLOCK_DAYS = 14
HAC_LAG = 28                      # days; two bootstrap blocks
T_1DF = 12.706                    # 97.5% point of Student's t with 1 degree of freedom


def same_days(m: pd.DataFrame, area: str) -> pd.DataFrame:
    """The area's days from 1 April to its last common month, FY2024 to FY2026,
    with `pos`, the day's place in the season (0 = 1 April)."""
    d = m[(m["area"] == area) & m["month"].between(4, LAST_MONTH.get(area, 11)) & m["fy"].isin(YEARS)]
    pos = (d["date"] - pd.to_datetime(d["fy"].astype(str) + "-04-01")).dt.days
    return d.assign(pos=pos).sort_values("date")


def _wide(d: pd.DataFrame, col: str) -> np.ndarray:
    w = d.pivot(index="fy", columns="pos", values=col)
    if w.isna().to_numpy().any():
        raise ValueError(f"{d['area'].iloc[0]}: a day is missing in one of the years")
    return w.to_numpy()


def season(m: pd.DataFrame, area: str, reps: int = 2000, seed: int = 11) -> dict:
    """Rate per year over the same days, and the change with a block bootstrap
    interval. The same calendar blocks are drawn in every year, so a resample
    never sets one year's May against another year's August."""
    d = same_days(m, area)
    C, P = _wide(d, "curtailed_mwh"), _wide(d, "potential_mwh")
    n = C.shape[1]

    def rates(ix) -> np.ndarray:
        return 100 * C[:, ix].sum(1) / P[:, ix].sum(1)

    est = rates(slice(None))
    rng = np.random.default_rng(seed)
    boot = np.array([rates(stats.block_indices(n, BLOCK_DAYS, rng)) for _ in range(reps)])
    out = {"days": n, "rate": dict(zip(map(str, YEARS), map(float, est))),
           "gwh": dict(zip(map(str, YEARS), map(float, C.sum(1) / 1000)))}
    for a, b in ((0, 1), (1, 2), (0, 2)):
        lo, hi = stats.interval(boot[:, b] - boot[:, a])
        out[f"change_{YEARS[a]}_{YEARS[b]}"] = {"points": float(est[b] - est[a]), "low": lo, "high": hi}
    means = d.groupby("fy")[["demand", "potential", "nuclear", "residual", "residual_after_nuclear"]].mean()
    out["means"] = {k: dict(zip(map(str, YEARS), map(float, means[k]))) for k in means}
    return out


def month_driving(m: pd.DataFrame, area: str, a: int, b: int) -> dict:
    """The month that changed most between years a and b (same days), and what
    share of the whole change it is. One month near 100% means the "trend" is
    one month's story."""
    d = same_days(m, area)
    g = d.pivot_table(index="month", columns="fy", values="curtailed_mwh", aggfunc="sum") / 1000
    diff = g[b] - g[a]
    k = int(diff.abs().idxmax())
    return {"month": k, "gwh": float(diff[k]), "all_gwh": float(diff.sum()), "share": float(diff[k] / diff.sum())}


def slope(m: pd.DataFrame, area: str, conditions: bool = False, lag: int = HAC_LAG) -> dict:
    """Change per year in the daily curtailed energy, as a percentage of the
    area's mean daily potential, so it reads roughly like points of the rate.
    Uses every day in the record, partial years included: the seasonal wave
    (two harmonics) takes the season out.

    With `conditions`, potential solar + wind, demand, nuclear and the shortfall
    below the median residual load (after nuclear) are held fixed as well."""
    d = m[m["area"] == area].sort_values("date")
    y = 100 * d["curtailed_mwh"].to_numpy() / d["potential_mwh"].mean()
    t = (d["date"] - d["date"].iloc[0]).dt.days.to_numpy() / 365.25
    w = 2 * np.pi * d["date"].dt.day_of_year.to_numpy() / 365.25
    cols = [np.ones(len(d)), t, *(f(k * w) for k in (1, 2) for f in (np.sin, np.cos))]
    if conditions:
        r = d["residual_after_nuclear"].to_numpy() / 1000
        low = np.clip(np.quantile(r, 0.5) - r, 0, None)
        cols += [d["potential"].to_numpy() / 1000, d["demand"].to_numpy() / 1000, low, low ** 2]
        if d["nuclear"].std() > 0:
            cols.append(d["nuclear"].to_numpy() / 1000)
    b, se = stats.ols_hac(np.column_stack(cols), y, lag)
    return {"days": len(d), "per_year": float(b[1]), "se": float(se[1]), "low": float(b[1] - 1.96 * se[1]),
            "high": float(b[1] + 1.96 * se[1]), "p": stats.normal_p(b[1] / se[1])}


def slopes(m: pd.DataFrame, conditions: bool = False) -> dict[str, dict]:
    """`slope` for every area, Holm-adjusted together."""
    out = {a: slope(m, a, conditions) for a in sorted(m["area"].unique())}
    for r, q in zip(out.values(), stats.holm([r["p"] for r in out.values()])):
        r["p_holm"] = q
    return out


def yearly(rates: dict[str, float]) -> dict:
    """A straight line through three yearly rates, with the honest interval: three
    points minus two fitted numbers leave one degree of freedom."""
    y = np.array(list(rates.values()))
    if len(y) != 3:
        raise ValueError("needs exactly three years")
    b = (y[2] - y[0]) / 2
    left = y - y.mean() - b * np.array([-1, 0, 1])
    se = np.sqrt((left @ left) / 1 / 2)
    return {"per_year": float(b), "low": float(b - T_1DF * se), "high": float(b + T_1DF * se)}


def explained(m: pd.DataFrame, area: str, a: int, b: int, by: str = "residual_after_nuclear",
              reps: int = 1000, seed: int = 13) -> dict:
    """Change in midday curtailed MW between years a and b, split by `by`: ten
    bins, narrower where room is short, because that is where curtailment is."""
    d = same_days(m, area)
    X, Y = _wide(d, by), _wide(d, "curtailed")
    edges = np.unique(np.quantile(X, [0.03, 0.06, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6, 0.8]))
    i, j = YEARS.index(a), YEARS.index(b)

    def split(ix):
        return stats.kitagawa(X[i, ix], Y[i, ix], X[j, ix], Y[j, ix], edges)

    often, much = split(slice(None))
    rng = np.random.default_rng(seed)
    boot = np.array([split(stats.block_indices(X.shape[1], BLOCK_DAYS, rng)) for _ in range(reps)])
    (ol, oh), (ml, mh) = stats.interval(boot[:, 0]), stats.interval(boot[:, 1])
    return {"by": by, "change_mw": often + much, "often": often, "often_low": ol, "often_high": oh,
            "much": much, "much_low": ml, "much_high": mh}


def kyushu_history(m: pd.DataFrame) -> dict:
    """Kyushu's yearly rate (solar + wind) as published for FY2018 to FY2024, then
    ours for FY2025, and how big a change from one year to the next has been."""
    pub = published()["fiscal_year_rates"]["areas"]["09"]
    rates = {y: float(v) for y, v in pub.items()}
    k = m[(m["area"] == "09") & (m["fy"] == 2025)]
    rates["2025"] = float(100 * k["curtailed_mwh"].sum() / k["potential_mwh"].sum())
    steps = np.diff(list(rates.values()))
    return {"rates": rates, "steps": [float(x) for x in steps], "typical_step": float(np.sqrt((steps ** 2).mean())),
            "largest_step": float(np.abs(steps).max()), "ups": int((steps > 0).sum()), "downs": int((steps < 0).sum())}


def study(m: pd.DataFrame, reps: int = 2000) -> dict:
    areas = sorted(m["area"].unique())
    s = {a: season(m, a, reps) for a in areas}
    return {"season": s, "yearly": {a: yearly(s[a]["rate"]) for a in areas},
            "slope": slopes(m), "slope_given_conditions": slopes(m, conditions=True),
            "explained": {a: {f"{x}_{y}": {by: explained(m, a, x, y, by, reps // 2) for by in
                                           ("residual", "residual_after_nuclear")}
                              for x, y in ((2024, 2025), (2025, 2026), (2024, 2026))} for a in areas},
            "kyushu_history": kyushu_history(m), "kyushu_month": month_driving(m, "09", 2025, 2026)}
