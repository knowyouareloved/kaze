"""Puzzle: Hokuriku's FY2024 curtailment is 21.9 GWh in kaze's ledger and
16.5 GWh in the government's table. Why?

Four explanations, and what each one predicts:

| explanation | prediction | test |
|---|---|---|
| kaze reads or adds it up wrongly | other areas are off too | `part_year()`: same months, operators' own totals |
| the area file also counts another kind of curtailment (grid congestion) | more curtailed days than OCCTO, which counts only the supply-demand kind | `days()` |
| the two use different bases all year | every season is off by the same factor | `split_year()` |
| the file overstates what was switched off | adding it back gives more solar than the weather allowed | `addback()` |

The published figures are in `data/grid/published_curtailment.json`.

    python -m kaze.analysis.hokuriku
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.analysis import frame, stats
from kaze.grid.curtailment import PUBLISHED, parse_kwh

AREA = "05"
# neighbours whose sun says something about each area's sun that day
NEIGHBOURS = {"02": ["01", "03", "05"], "05": ["02", "04", "06", "07"], "06": ["04", "05", "07", "08"],
              "07": ["05", "06", "08", "09"], "08": ["06", "07", "09"]}
MIN_DAY_GWH = 0.02                # the ledger's 20 MWh
PUBLISHED_RATIO = 15.50 / 20.825  # april to july 2024: the operator's total ÷ ours


def published(path: Path = PUBLISHED) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def gwh(text: str) -> float:
    return parse_kwh(text)[0] / 1e6


def part_year(m: pd.DataFrame, pub: dict) -> list[dict]:
    """Our curtailed GWh against the operators' own totals for part of a year."""
    out = []
    for p in pub["part_year"]:
        ym = m["date"].dt.strftime("%Y-%m")
        ours = m[(m["area"] == p["area"]) & (ym >= p["from"]) & (ym <= p["to"])]["curtailed_mwh"].sum() / 1000
        kwh, last_digit = parse_kwh(p["curtailed"])
        out.append({"area": p["area"], "from": p["from"], "to": p["to"], "ours_gwh": float(ours),
                    "published_gwh": kwh / 1e6, "ratio": float(ours / (kwh / 1e6)),
                    "agrees": bool(abs(ours * 1e6 - kwh) <= last_digit / 2 + 500)})     # 500 kWh: float dust
    return out


def days(m: pd.DataFrame, pub: dict, area: str = AREA) -> list[dict]:
    """Material days per month against each published count for the area."""
    out = []
    for p in pub["days"]:
        if p["area"] != area:
            continue
        ym = m["date"].dt.strftime("%Y-%m")
        ours = m[(m["area"] == area) & (m["material"] == 1)].groupby(ym).size()
        got = {k: int(ours.get(k, 0)) for k in p["by_month"]}
        out.append({"fiscal_year": p["fiscal_year"], "ours": sum(got.values()),
                    "published": sum(p["by_month"].values()),
                    "months_equal": sum(got[k] == n for k, n in p["by_month"].items())})
    return out


def split_year(m: pd.DataFrame, pub: dict) -> dict:
    """FY2024 in two parts. The full year minus april to july leaves the rest."""
    full = next(gwh(p["curtailed"]) for p in pub["fiscal_year"] if p["areas"] == [AREA] and p["fiscal_year"] == 2024)
    early = next(gwh(p["curtailed"]) for p in pub["part_year"] if p["area"] == AREA and p["from"] == "2024-04")
    h = m[(m["area"] == AREA) & (m["fy"] == 2024)]
    is_early = h["month"].between(4, 7)
    ours_early = float(h[is_early]["curtailed_mwh"].sum() / 1000)
    ours_late = float(h[~is_early]["curtailed_mwh"].sum() / 1000)
    b = pub["two_bases"]
    return {"early_ours": ours_early, "early_published": early, "late_ours": ours_late,
            "late_published": full - early, "gap_early": ours_early - early, "gap_late": ours_late - (full - early),
            # how much larger the operator's other basis is, if april to july scales like the year
            "early_other_basis": early * gwh(b["制御対象設備計"]) / gwh(b["全設備"])}


def addback(m: pd.DataFrame, area: str, end: str = "2024-08-01", harmonics: int = 1,
            neighbours: list[str] | None = None) -> dict:
    """How many MWh of delivered solar go missing per MWh the file says was
    switched off, from 1 April 2024 to `end`?

    Delivered solar is regressed on the neighbours' potential solar that day
    (their weather is similar), a drift, the season, and the curtailed energy.
    If the file is right, each curtailed MWh lowers delivered output by one MWh
    and `beta` is 1. If the government's figure is right and the file overstates,
    beta is about 0.74, the published figure divided by ours.

    Two known weaknesses. Curtailment is more likely when the area itself is
    sunnier than its neighbours, which pulls beta below 1 even when the file is
    right; so the same regression is run on areas whose totals agree with the
    published ones, to see what "right" looks like. And the answer moves a little
    with the choice of season terms and neighbours; `addback_range()` shows how much."""
    near = neighbours or NEIGHBOURS[area]
    pot = m.assign(p=m["solar_mwh"] + m["solar_curtailed_mwh"]).pivot(index="date", columns="area", values="p")
    cur = m.pivot(index="date", columns="area", values="solar_curtailed_mwh")
    use = pot.loc[(pot.index >= "2024-04-01") & (pot.index < end), [area, *near]].dropna() / 1000
    c = cur.loc[use.index, area].to_numpy() / 1000
    y = use[area].to_numpy() - c
    w = 2 * np.pi * use.index.day_of_year.to_numpy() / 365.25
    season = [f(k * w) for k in range(1, harmonics + 1) for f in (np.sin, np.cos)]
    X = np.column_stack([np.ones(len(use)), use[near], np.arange(len(use)) / 365.25, *season, -c])
    b, se = stats.ols_hac(X, y, lag=14)
    return {"area": area, "beta": float(b[-1]), "se": float(se[-1]), "low": float(b[-1] - 1.96 * se[-1]),
            "high": float(b[-1] + 1.96 * se[-1]), "days": len(use), "curtailed_days": int((c >= MIN_DAY_GWH).sum()),
            "r2": float(1 - np.var(y - X @ b) / np.var(y))}


def addback_range(m: pd.DataFrame, area: str) -> dict:
    """`addback` for every combination of period (to july 2024 or the whole
    fiscal year), season terms (1 or 2) and neighbours (the nearest or all)."""
    every = sorted(set(m["area"]) - {area})
    fits = [addback(m, area, end, h, near) for end in ("2024-08-01", "2025-04-01") for h in (1, 2)
            for near in (NEIGHBOURS[area], every)]
    betas = [f["beta"] for f in fits]
    return {"area": area, "fits": len(fits), "lowest": min(betas), "highest": max(betas),
            "excludes_ratio": sum(f["low"] > PUBLISHED_RATIO for f in fits)}


def study(m: pd.DataFrame, pub: dict | None = None) -> dict:
    pub = pub or published()
    return {"part_year": part_year(m, pub), "days": days(m, pub), "split": split_year(m, pub),
            "addback": [addback(m, a) for a in NEIGHBOURS], "addback_range": [addback_range(m, a) for a in NEIGHBOURS]}


def main() -> int:
    r = study(frame.midday(frame.slots(), day_off=False))
    for k in ("part_year", "days", "addback", "addback_range"):
        print(pd.DataFrame(r[k]).round(3).to_string(index=False))
    print({k: round(v, 2) for k, v in r["split"].items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
