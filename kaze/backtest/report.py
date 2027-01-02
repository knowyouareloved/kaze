"""`data/baselines/BACKTEST.md`: the three baselines through the backtest harness (day 26).

    python -m kaze.backtest --report data/baselines/BACKTEST.md

Everything comes from committed files: the feature table (day 22, built from
the grid store and the archived forecasts), `phys_pu` per slot from the same
forecasts (`baselines.physics_slots()`), the capacity weights and the delays in
`data/grid/revisions.json`. It checks itself three ways: persistence must equal
the table's `lag_potential_mw`, the 7-day average its `mean7_potential_mw`, and
the physics scale k the one day 20's `kaze.physics.baseline.forecast()` fits on
the same hours. Numbers also go to `backtest.json` beside it.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.backtest import baselines as bb

ROOT = Path(__file__).resolve().parents[2]
OUT_MD = ROOT / "data" / "baselines" / "BACKTEST.md"
OUT_JSON = ROOT / "data" / "baselines" / "backtest.json"
SEASONS = ["DJF", "MAM", "JJA", "SON"]
KEYS = bb.KEYS


def _name(a: str) -> str:
    from kaze.features.report import AREA_NAMES
    return AREA_NAMES.get(a, a)


def _rec(df: pd.DataFrame, by: list[str]) -> dict:
    """scores() long → {key: {baseline: {rows, days, mae, nmae, bias, rmse}}}"""
    out: dict = {}
    for r in df.to_dict("records"):
        k = "all" if not by else " ".join(str(r[c]) for c in by)
        out.setdefault(k, {})[r["baseline"]] = {c: r[c] for c in ("rows", "days", "mae", "nmae", "bias", "rmse")}
    return out


def check_columns(results: dict, table: pd.DataFrame) -> dict:
    """Persistence vs `lag_potential_mw`, the 7-day average vs `mean7_potential_mw`."""
    out = {}
    for name, col in (("persistence", "lag_potential_mw"), ("mean7", "mean7_potential_mw")):
        p = results[name].predictions[[*KEYS, "pred"]].merge(table[[*KEYS, col]], on=KEYS, how="left")
        both = p.dropna(subset=["pred", col])
        diff = (both["pred"] - both[col]).abs()
        bad = both[diff > 1e-6]
        out[name] = {"column": col, "rows": len(p), "both": len(both),
                     "max_abs_mw": float(diff.max()) if len(both) else math.nan,
                     "mismatch_rows": len(bad),
                     "mismatch_last_day": str(bad["date"].max()) if len(bad) else None,
                     "only_harness": int((p["pred"].notna() & p[col].isna()).sum()),
                     "only_table": int((p["pred"].isna() & p[col].notna()).sum())}
    return out


def check_scale(results: dict, table: pd.DataFrame, hourly: pd.DataFrame, grid_hours: pd.DataFrame,
                delay: dict[str, float]) -> dict:
    """The harness's k (pred ÷ phys_pu) against day 20's k for the same (area, day)."""
    from kaze.physics import baseline as bl
    p = results["physics"].predictions[[*KEYS, "pred"]].merge(table[[*KEYS, bb.PHYS]], on=KEYS, how="left")
    p = p[(p[bb.PHYS] > 1e-6) & p["pred"].notna()]
    kh = (p["pred"] / p[bb.PHYS]).groupby([p["area"].astype(str), p["date"]]).median().rename("k_harness")
    f = bl.forecast(hourly[["time", "area", "pv_pu"]], grid_hours, delay=delay)
    k20 = f.groupby([f["area"].astype(str), f["day"]])["k"].first().rename("k_day20")
    k20.index = k20.index.set_names(["area", "date"])
    kh.index = kh.index.set_names(["area", "date"])
    j = pd.concat([kh, k20], axis=1, join="outer")
    both = j.dropna()
    rel = ((both["k_harness"] - both["k_day20"]).abs() / both["k_day20"])
    tol = 1e-6
    return {"area_days_both": len(both), "only_harness": int(j["k_day20"].isna().sum()),
            "only_day20": int(j["k_harness"].isna().sum()),
            "max_rel_diff": float(rel.max()) if len(both) else math.nan,
            "area_days_apart": int((rel > tol).sum()), "tolerance": tol,
            "median_rel_diff_apart": float(rel[rel > tol].median()) if (rel > tol).any() else 0.0,
            "k_range": {a: [float(g.min()), float(g.max())] for a, g in both["k_harness"].groupby(level="area")}}


def build_tables(table: pd.DataFrame, hourly: pd.DataFrame, phys: pd.DataFrame, grid_hours: pd.DataFrame,
                 delay: dict[str, float]) -> dict:
    """Every number the report shows."""
    t = bb.with_physics(table, phys)
    res = bb.run_all(t)
    cmp = bb.compare(res)
    cmp["season"] = [bb.season(d) for d in cmp["date"]]
    out: dict = {
        "table": {"rows": len(table), "areas": sorted(table["area"].astype(str).unique()),
                  "first": str(min(table["date"])), "last": str(max(table["date"])),
                  "phys_rows": int(t[bb.PHYS].notna().sum())},
        "runs": {n: {"forecast_rows": int(r.predictions["pred"].notna().sum()), "rows": len(r.predictions),
                     "skipped_area_days": len(r.skipped), "fits": len(r.fits),
                     "seconds": r.settings["seconds"], "window_days": r.settings["window_days"]}
                 for n, r in res.items()},
        "scored": {"rows": len(cmp), "area_days": int(cmp[["area", "date"]].drop_duplicates().shape[0]),
                   "first": str(cmp["date"].min()) if len(cmp) else None,
                   "last": str(cmp["date"].max()) if len(cmp) else None,
                   "days_by_area": {str(a): int(n) for a, n in
                                    cmp[["area", "date"]].drop_duplicates()["area"].value_counts().sort_index().items()}},
        "all": _rec(bb.scores(cmp), []),
        "area": _rec(bb.scores(cmp, by="area"), ["area"]),
        "season": _rec(bb.scores(cmp, by="season"), ["season"]),
        "area_season": _rec(bb.scores(cmp, by=["area", "season"]), ["area", "season"]),
        "checks": {"columns": check_columns(res, t),
                   "scale": check_scale(res, t, hourly, grid_hours, delay)},
    }
    # how often each baseline is the best one, per area × season cell
    best = {n: 0 for n in bb.NAMES}
    for cell in out["area_season"].values():
        best[min(bb.NAMES, key=lambda n: cell[n]["nmae"])] += 1
    out["best_cells"] = best
    return out


def _pct(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.1f}%"


def _signed(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:+.1f}%"


def _mw(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{x:,.0f}"


def render(t: dict) -> str:
    s, c = t["scored"], t["checks"]
    L = ["# the baselines in the backtest harness", "",
         "_generated by `python -m kaze.backtest --report data/baselines/BACKTEST.md` from the committed grid, "
         "weather and capacity files; don't edit by hand. full numbers in `data/baselines/backtest.json`. "
         "the harness: `kaze/backtest/harness.py`; the baselines: `kaze/backtest/baselines.py`._", "",
         "every model kaze trains from day 28 on is scored this way, against these three, on these rows. "
         "for each target day, oldest first, each area's model is refitted on the rows up to its `known_through` "
         "(settled and published by 18:00 the evening before: 3 days back, 9 for hokkaido, 56 for tohoku) and "
         "forecasts the day's 48 slots without seeing any `target_*` column.", "",
         "- **persistence**: each slot as on the newest known day.",
         "- **7-day slot average**: each slot's mean over the 7 days ending on the newest known day "
         "(days with a value).",
         "- **physics**: day 20's k × `phys_pu`, the PV model's output per kW from the weather forecast known at "
         "18:00 the day before, put on slots with day 21's clear-sky split; k = Σ actual ÷ Σ `phys_pu` over the "
         "complete days among the 28 newest known ones (at least 14).", "",
         "**actual** = solar generated + solar curtailed (`target_potential_mw`, MW averaged over the slot). "
         "**MAE** in MW over every slot (night included); **nMAE** = Σ|forecast − actual| ÷ Σ actual; "
         "**bias** = Σ error ÷ Σ actual. seasons: DJF, MAM, JJA, SON.", "",
         f"**the rows:** the same for all three: the {s['area_days']:,} area-days ({s['rows']:,} slots, "
         f"{s['first']} → {s['last']}) where every baseline and the actual have all 48 slots. the feature table "
         f"has {t['table']['rows']:,} rows ({t['table']['first']} → {t['table']['last']}); physics needs the "
         "archived forecasts, so it sets the range.", "",
         "## by area", "",
         "| area | days | persistence nMAE | 7-day nMAE | **physics nMAE** | persistence MAE | 7-day MAE "
         "| physics MAE | physics bias |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    rows = [*sorted(t["area"]), "all"]
    for a in rows:
        x = t["all"]["all"] if a == "all" else t["area"][a]
        lab = "**all nine**" if a == "all" else f"{a} {_name(a)}"
        L.append(f"| {lab} | {x['physics']['days']:,} | {_pct(x['persistence']['nmae'])} | "
                 f"{_pct(x['mean7']['nmae'])} | **{_pct(x['physics']['nmae'])}** | {_mw(x['persistence']['mae'])} | "
                 f"{_mw(x['mean7']['mae'])} | {_mw(x['physics']['mae'])} | {_signed(x['physics']['bias'])} |")
    L += ["", "MAE in MW per slot.", "", "## by area and season", "",
          "| area | season | days | persistence nMAE | 7-day nMAE | **physics nMAE** | persistence MAE "
          "| 7-day MAE | physics MAE |",
          "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for a in sorted(t["area"]):
        for se in SEASONS:
            x = t["area_season"].get(f"{a} {se}")
            if x is None:
                continue
            L.append(f"| {a} {_name(a)} | {se} | {x['physics']['days']:,} | {_pct(x['persistence']['nmae'])} | "
                     f"{_pct(x['mean7']['nmae'])} | **{_pct(x['physics']['nmae'])}** | "
                     f"{_mw(x['persistence']['mae'])} | {_mw(x['mean7']['mae'])} | {_mw(x['physics']['mae'])} |")
    for se in SEASONS:
        x = t["season"].get(se)
        if x is None:
            continue
        L.append(f"| **all nine** | {se} | {x['physics']['days']:,} | {_pct(x['persistence']['nmae'])} | "
                 f"{_pct(x['mean7']['nmae'])} | **{_pct(x['physics']['nmae'])}** | "
                 f"{_mw(x['persistence']['mae'])} | {_mw(x['mean7']['mae'])} | {_mw(x['physics']['mae'])} |")
    b = t["best_cells"]
    n = sum(b.values())
    L += ["", f"lowest nMAE in the {n} area × season cells: physics {b['physics']}, 7-day average {b['mean7']}, "
          f"persistence {b['persistence']}.", ""]
    cc, sc = c["columns"], c["scale"]
    L += ["## checks", ""]
    for name, lab in (("persistence", "persistence"), ("mean7", "the 7-day average")):
        x = cc[name]
        tail = (f" {x['mismatch_rows']:,} rows differ, all on or before {x['mismatch_last_day']}: the table's "
                "column also sees store days older than the table's first day, which the harness can't."
                if x["mismatch_rows"] else "")
        L.append(f"- {lab} through the harness against the table's own `{x['column']}`: {x['both']:,} slots with "
                 f"both, largest difference {x['max_abs_mw']:.2g} MW; a forecast only in the harness on "
                 f"{x['only_harness']:,}, only in the table on {x['only_table']:,}.{tail}")
    L.append(f"- the physics scale k the harness fits (forecast ÷ `phys_pu`) against day 20's "
             f"`baseline.forecast()` on the same hours: {sc['area_days_both']:,} area-days with both, "
             f"{sc['area_days_apart']:,} apart by more than {sc['tolerance']:g} (relative), largest "
             f"{_pct(sc['max_rel_diff'])}; k only in the harness on {sc['only_harness']:,} area-days, only in "
             f"day 20 on {sc['only_day20']:,}"
             + (" (not looked into yet; a day with all 24 hours but a slot without a clear-sky shape "
                "would be one way)." if sc["only_day20"] or sc["only_harness"] else "."))
    L.append("- time in the harness (one model per area, refitted every day, window = what the model needs): "
             + ", ".join(f"{bb.LABELS[k]} {v['seconds']:.0f} s ({v['fits']:,} fits)" for k, v in t["runs"].items())
             + ".")
    L += ["", "## limits", "",
          "- the actuals are today's figures in the store, revised by the operators after the fact (day 10), "
          "so they can flatter every baseline a little.",
          "- one scale per area and day, fitted on the last 28 known days: tohoku's is up to 56 days old, and "
          "growth or snow on the panels shows up weeks late.",
          "- the clear-sky split uses flat ground, the panels are tilted 20°.",
          "- this report is rebuilt by hand, not by a workflow, so it shows the data as of the commit that "
          "changed it.", ""]
    return "\n".join(L)


def write_report(md: Path = OUT_MD, js: Path = OUT_JSON) -> str:
    from kaze.data import load
    from kaze.features import features
    from kaze.physics import baseline as bl
    from kaze.physics import baseline_report as br
    from kaze.physics import clearsky as cs
    from kaze.physics import pv
    from kaze.weather import forecast as fc
    from kaze.weather import index as wi
    w, where = wi.load_weights(), cs.cells()
    hourly = br.area_pv(bl.day_ahead(fc.load_forecast()), w, pv.DEFAULT, {}, where)
    phys = bb.hourly_to_slots(hourly, w, where)
    t = build_tables(features(), hourly, phys, bl.grid_hours(load()), bl.delays())
    text = render(t)
    md, js = Path(md), Path(js)
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(text, encoding="utf-8")
    js.write_text(json.dumps(t, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return text


__all__ = ["build_tables", "check_columns", "check_scale", "render", "write_report"]
