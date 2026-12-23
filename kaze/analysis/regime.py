"""When does an area switch solar and wind off?

The idea in one line: curtailment starts when `residual` (demand minus
everything solar and wind could make) falls below what the area can't turn
down, store or send away. That is a boundary in a plane with demand on one
axis and potential solar + wind on the other, and `boundary()` estimates it:

    log-odds(curtailed day) = a + b · residual       (GW, midday mean)

The day is as likely as not to be curtailed at residual = −a/b, the threshold.
`width` is how many GW of residual load it takes to go from a 10% to a 90%
chance: narrow means the boundary is sharp.

`exchange()` adds nuclear and the kind of day. A coefficient divided by −b has a
plain unit: by how many GW the threshold moves per GW of nuclear. If a nuclear
GW takes up exactly the room of a GW of demand, the answer is 1.

What is *not* put in the model: thermal output, pumping and exports. The
operator changes those on purpose to avoid curtailment, so they are partly its
result. `responses()` describes them instead.

This describes the past. It is no forecast: the midday means are only known
afterwards. And it is no experiment, so nothing here proves a cause.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from kaze.analysis import stats

BLOCK_DAYS = 14          # longer than a weather system, short enough to leave ~70 blocks
MIN_DAYS = 20            # fewer curtailed days than this: no boundary is fitted
WIDTH = 2 * np.log(9)    # from 10% to 90% on the logistic curve, in units of 1/|b|


def _draws(n: int, reps: int, seed: int):
    rng = np.random.default_rng(seed)
    for _ in range(reps):
        yield stats.block_indices(n, BLOCK_DAYS, rng)


def boundary(d: pd.DataFrame, reps: int = 500, seed: int = 7) -> dict:
    """The threshold for one area (rows of `frame.midday`, in date order)."""
    x, y = d["residual"].to_numpy() / 1000, d["material"].to_numpy()

    def fit(ix) -> tuple[float, float]:
        a, b = stats.logit(x[ix], y[ix])
        return -a / b, WIDTH / abs(b)

    t, w = fit(slice(None))
    boot = [fit(ix) if 0 < y[ix].sum() < len(ix) else (np.nan, np.nan) for ix in _draws(len(d), reps, seed)]
    (tl, th), (wl, wh) = (stats.interval([b[i] for b in boot]) for i in (0, 1))
    demand = d["demand"].mean() / 1000
    return {"days": len(d), "curtailed_days": int(y.sum()), "threshold_gw": t, "low": tl, "high": th,
            "width_gw": w, "width_low": wl, "width_high": wh, "auc": stats.auc(-x, y),
            "share_of_demand": t / demand, "share_low": tl / demand, "share_high": th / demand}


def exchange(d: pd.DataFrame, reps: int = 500, seed: int = 7) -> dict:
    """GW by which the threshold moves per GW of nuclear and of hydro, geothermal
    and biomass (`firm`), and on a day off with everything else equal."""
    Z = np.column_stack([d["residual"] / 1000, d["nuclear"] / 1000, d["firm"] / 1000, d["day_off"]])
    y = d["material"].to_numpy()

    def fit(ix):
        b = stats.logit(Z[ix], y[ix])
        return b[2:] / -b[1]

    def usable(ix) -> bool:
        return 0 < y[ix].sum() < len(ix) and (Z[ix].std(0) > 0).all()

    est = fit(slice(None))
    boot = np.array([fit(ix) if usable(ix) else [np.nan] * 3 for ix in _draws(len(d), reps, seed)])
    out = {}
    for i, name in enumerate(["nuclear", "firm", "day_off"]):
        out[name] = float(est[i])
        out[name + "_low"], out[name + "_high"] = stats.interval(boot[:, i])
    on = d["nuclear"].to_numpy()
    out["nuclear_min_mw"], out["nuclear_max_mw"] = float(on.min()), float(on.max())
    # how often it moved by about a reactor's worth. With one change or none,
    # nuclear can't be told apart from anything else that changed over time
    level = pd.Series(on).rolling(7, center=True, min_periods=1).median()
    big = (level - level.shift(7)).abs() > 400
    out["nuclear_changes"] = int((big & ~big.shift(1, fill_value=False)).sum())
    return out


def by_day_type(d: pd.DataFrame) -> dict:
    """Share of days curtailed, working days against days off, and how much lower demand is."""
    g = d.groupby("day_off")
    share, dem = g["material"].mean(), g["demand"].mean()
    return {"working": float(share[0.0]), "off": float(share[1.0]), "demand_drop": float(1 - dem[1.0] / dem[0.0])}


def responses(s: pd.DataFrame) -> dict:
    """What else was running while something was switched off (one area's rows of
    `frame.slots`), weighted by the energy switched off.

    The `_room` figures compare with the best this area has shown (99.5th
    percentile of pumping + charging, and of exports). They are *upper bounds* on
    the room left: a full reservoir, a pump or a line under maintenance, and a
    neighbour with too much solar of its own all lower the real limit, and none of
    them is in the files."""
    c = s[s["curtailed"] > 0]
    e = c["curtailed"].to_numpy()
    w = e / e.sum()
    top_store, top_export = s["storing"].quantile(0.995), s["export"].quantile(0.995)
    store = np.clip(top_store - c["storing"].to_numpy(), 0, None)
    export = np.clip(top_export - c["export"].to_numpy(), 0, None)
    noon = s[s["hour"].between(10, 13)]
    return {"slots": len(c), "curtailed_mw": float(e @ w),
            **{k: float(c[k].to_numpy() @ w) for k in ("demand", "potential", "nuclear", "firm", "thermal",
                                                      "storing", "export")},
            "thermal_noon": float(noon[noon["curtailed"] > 0]["thermal"].median()),
            "thermal_noon_other": float(noon[noon["curtailed"] == 0]["thermal"].median()),
            "top_storing": float(top_store), "top_export": float(top_export),
            "store_room": float(np.minimum(e, store).sum() / e.sum()),
            "export_room": float(np.minimum(e, export).sum() / e.sum()),
            "either_room": float(np.minimum(e, store + export).sum() / e.sum()),
            "importing": float(e[c["export"].to_numpy() < 0].sum() / e.sum())}


def study(s: pd.DataFrame, m: pd.DataFrame, reps: int = 500) -> dict:
    out = {}
    for a, d in m.groupby("area"):
        d = d.sort_values("date")
        r = {"curtailed_days": int(d["material"].sum()), "day_type": by_day_type(d),
             "responses": responses(s[s["area"] == a])}
        if d["material"].sum() >= MIN_DAYS:
            r["boundary"] = boundary(d, reps)
            if d["nuclear"].std() > 0:
                r["exchange"] = exchange(d, reps)
        out[a] = r
    return out
