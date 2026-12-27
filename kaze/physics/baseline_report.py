"""`data/baselines/PHYSICS.md`: the physics baseline scored on the committed data (day 20).

Everything comes from files in the repo: the grid's area files (through the
store), the observed and archived-forecast weather, the capacity table and the
delays in `data/grid/revisions.json`. The text has no date of its own, so a
rebuild with nothing new changes nothing. Numbers also go to
`data/baselines/physics.json` for later days (day 26 compares against them).
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.physics import baseline as bl
from kaze.physics import clearsky as cs
from kaze.physics import pv
from kaze.weather import forecast as fc
from kaze.weather import index as wi
from kaze.weather import parse as wpp
from kaze.weather import points as wp

ROOT = Path(__file__).resolve().parents[2]
OUT_MD = ROOT / "data" / "baselines" / "PHYSICS.md"
OUT_JSON = ROOT / "data" / "baselines" / "physics.json"
AREA_CSV = ROOT / "data" / "capacity" / "area.csv"
COLUMNS = ["physics", "physics_obs", "persistence", "mean7"]
WORST = 10


def _name(a: str) -> str:
    from kaze.weather.report import AREA_NAMES
    return AREA_NAMES.get(a, a)


def median_dcac(points=None, rows=None) -> float:
    """The median over the weather points' prefectures of operating solar panels kW ÷ output kW."""
    points = points if points is not None else wp.load_points()
    rows = rows if rows is not None else wi.read_prefecture_csv()
    out = wi.capacity_weights(points, rows, measure="output_kw").set_index("point")["capacity_kw"]
    dc = wi.capacity_weights(points, rows, measure="pv_kw").set_index("point")["capacity_kw"]
    r = (dc / out).replace([np.inf, -np.inf], np.nan).dropna()
    return float(np.median(r))


def area_pv(weather: pd.DataFrame, w: pd.DataFrame, setup: pv.Setup, geo: dict, where: dict) -> pd.DataFrame:
    cols = [c for c in ["time", "area", "point", *wpp.VALUE_COLUMNS] if c in weather.columns]
    pts = pv.point_output(weather[cols], setup, where=where, geo=geo)
    return pv.area_output(pts, w)


def build_tables(grid: pd.DataFrame, obs: pd.DataFrame, fcst: pd.DataFrame, w: pd.DataFrame,
                 delay: dict[str, float], setup: pv.Setup = pv.DEFAULT, where: dict | None = None,
                 variants: dict[str, pv.Setup] | None = None) -> dict:
    """Every number the report shows. `grid` from `bl.grid_hours()`, `obs` the
    observed weather (long), `fcst` the archived forecasts (long, raw: the
    day-ahead cut-off is applied here)."""
    where = where if where is not None else cs.cells()
    geo: dict = {}
    po = bl.forecast(area_pv(obs, w, setup, geo, where), grid, delay=delay)
    da = bl.day_ahead(fcst)
    pf = bl.forecast(area_pv(da, w, setup, geo, where), grid, delay=delay)
    m = pf.merge(po[["time", "area", "physics"]].rename(columns={"physics": "physics_obs"}), on=["time", "area"],
                 how="left")
    m = m.merge(bl.naive(grid, m, delay=delay), on=["area", "day", "hour"], how="left")
    m = m.merge(grid[["time", "area", "curtailed_mw"]], on=["time", "area"], how="left")
    c = bl.common_days(m, COLUMNS)
    c["season"] = [bl.season(d) for d in c["day"]]

    def scores(df: pd.DataFrame, col: str) -> dict:
        return asdict(bl.score(df, col))

    areas = sorted(c["area"].unique())
    main = {}
    for a in [*areas, "all"]:
        d = c if a == "all" else c[c["area"] == a]
        main[a] = {"first": str(d["day"].min()), "last": str(d["day"].max()),
                   **{col: scores(d, col) for col in COLUMNS}}
    seasons = {a: {s: scores(c[(c["area"] == a) & (c["season"] == s)], "physics") for s in ["DJF", "MAM", "JJA", "SON"]}
               for a in areas}
    # observed weather on every day it can be scored (from 2024)
    po_all = bl.common_days(po, ["physics"])
    observed_all = {a: {"first": str(po_all.loc[po_all["area"] == a, "day"].min()),
                        "last": str(po_all.loc[po_all["area"] == a, "day"].max()),
                        **scores(po_all[po_all["area"] == a], "physics")} for a in sorted(po_all["area"].unique())}
    # the effective capacity on the last scored day vs the certified list
    cert = certified_gw()
    k = {}
    for a in areas:
        last = pf[pf["area"] == a].sort_values("day").iloc[-1]
        k[a] = {"day": str(last["day"]), "k_gw": float(last["k"]) / 1000, "window_end": str(last["window_end"]),
                "certified_gw": cert.get(a)}
    # sensitivity: other assumptions, observed weather, on the same days as the main table
    sens = {}
    for name, s in (variants or {}).items():
        pv_s = bl.forecast(area_pv(obs, w, s, geo, where), grid, delay=delay)
        j = c[["time", "area", "day", "actual_mw"]].merge(pv_s[["time", "area", "physics"]], on=["time", "area"],
                                                           how="left")
        sens[name] = {"setup": s.describe(),
                      **{a: asdict(bl.score(j if a == "all" else j[j["area"] == a], "physics"))["nmae"]
                         for a in [*areas, "all"]}}
    sens = {"default (observed)": {"setup": setup.describe(),
                                   **{a: main[a]["physics_obs"]["nmae"] for a in [*areas, "all"]}}, **sens}
    # worst day-ahead days: the day's energy error as a share of the area's mean day
    day = c.groupby(["area", "day"]).agg(actual=("actual_mw", "sum"), physics=("physics", "sum"),
                                         physics_obs=("physics_obs", "sum"), curtailed=("curtailed_mw", "sum"))
    day["err"] = day["physics"] - day["actual"]
    day["rel"] = day["err"] / day.groupby(level="area")["actual"].transform("mean")
    worst = day.reindex(day["rel"].abs().sort_values(ascending=False, kind="stable").index).head(WORST).reset_index()
    return {"setup": setup.describe(), "window_days": bl.WINDOW_DAYS, "min_days": bl.MIN_DAYS,
            "issue_hour_jst": int(fc.load_config()["issue_hour_jst"]), "delay_hours": delay,
            "main": main, "seasons": seasons, "observed_all": observed_all, "k": k, "sensitivity": sens,
            "worst": [{"area": r.area, "day": str(r.day), "actual_gwh": r.actual / 1000, "physics_gwh": r.physics / 1000,
                       "physics_obs_gwh": r.physics_obs / 1000, "curtailed_gwh": r.curtailed / 1000,
                       "error_of_mean_day": r.rel}
                      for r in worst.itertuples()]}


def certified_gw(path: Path = AREA_CSV) -> dict[str, float]:
    if not Path(path).exists():
        return {}
    a = pd.read_csv(path, dtype={"area": str})
    a = a[(a["kind"] == "solar") & (a["status"] == "operating")]
    return {str(r.area): float(r.output_kw) / 1e6 for r in a.itertuples()}


def _pct(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.1f}%"


def _signed(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:+.1f}%"


def render(t: dict) -> str:
    areas = [a for a in t["main"] if a != "all"]
    lab = {a: f"{a} {_name(a)}" for a in areas} | {"all": "**all nine**"}
    L = ["# the physics baseline: tomorrow's solar without machine learning", "",
         "_generated by `python -m kaze.physics --baseline data/baselines/PHYSICS.md` from the committed grid, "
         "weather and capacity files; don't edit by hand. full numbers in `data/baselines/physics.json`. "
         "the model: `kaze/physics/pv.py`, the scale and the scoring: `kaze/physics/baseline.py`._", "",
         "**forecast** = k × pv_pu. pv_pu is what one kW of panels gives in the hour, from the weather at each "
         "point (sun position, plane of array, cell temperature), weighted by the solar capacity of each point's "
         "prefecture like day 18's index. k is the area's **effective capacity** in MW, refitted for every day: "
         f"Σ actual ÷ Σ pv_pu over the complete days of the last {t['window_days']} days known at the issue time "
         f"(at least {t['min_days']}). **actual** = solar generated + solar curtailed (the potential output). "
         f"issue time {t['issue_hour_jst']}:00 JST the evening before.", "",
         f"assumptions: {t['setup']}. none of these is measured; the sensitivity table below shows two others.", "",
         "**known at the issue time:** a day counts as truth from D+2, and an area's data can't be newer than "
         "its longest publishing delay (hours, `data/grid/revisions.json`): "
         + ", ".join(f"{a} {t['delay_hours'].get(a, 0):.0f} h" for a in areas)
         + ". so Tohoku's scale comes from almost two months back, as it would live.", "",
         "every column is scored on the same hours: the days where all four have all 24 hours. "
         "**nMAE** = Σ|forecast − actual| ÷ Σ actual over every hour (night included); "
         "**bias** = Σ(forecast − actual) ÷ Σ actual; **daily** = the nMAE of each day's energy. "
         "the pooled row is dominated by the big areas.", "",
         "## day-ahead: the first forecast", "",
         "physics on JMA MSM's archived forecasts as known at 18:00 the day before (day 16's cut-off), "
         "next to two naive forecasts known at the same time (**persistence**: each hour as on the newest known "
         "day; **7-day**: the mean of each hour over the newest 7 known days), and the same physics on the "
         "weather as it turned out (**observed**, ERA5: not a forecast, because ERA5 isn't out at the issue "
         "time; it shows what's left of the error with a perfect weather forecast).", "",
         "| area | days | first → last | mean MW | MAE MW | **nMAE** | bias | daily | persistence | 7-day | observed |",
         "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for a in [*areas, "all"]:
        r = t["main"][a]
        p = r["physics"]
        L.append(f"| {lab[a]} | {p['days']:,} | {r['first']} → {r['last']} | {p['mean_mw']:,.0f} | {p['mae_mw']:,.0f} "
                 f"| **{_pct(p['nmae'])}** | {_signed(p['bias'])} | {_pct(p['daily_nmae'])} "
                 f"| {_pct(r['persistence']['nmae'])} | {_pct(r['mean7']['nmae'])} | {_pct(r['physics_obs']['nmae'])} |")
    L += ["", "## by season (day-ahead nMAE)", "", "| area | DJF | MAM | JJA | SON |", "|---|---:|---:|---:|---:|"]
    for a in areas:
        s = t["seasons"][a]
        L.append(f"| {lab[a]} | " + " | ".join(f"{_pct(s[x]['nmae'])} ({s[x]['days']})" for x in
                                               ["DJF", "MAM", "JJA", "SON"]) + " |")
    L += ["", "(days in brackets.)", "", "## the physics on observed weather, every day it can be scored", "",
          "| area | days | first → last | nMAE | bias | daily |", "|---|---:|---|---:|---:|---:|"]
    for a, r in t["observed_all"].items():
        L.append(f"| {lab.get(a, a)} | {r['days']:,} | {r['first']} → {r['last']} | {_pct(r['nmae'])} "
                 f"| {_signed(r['bias'])} | {_pct(r['daily_nmae'])} |")
    L += ["", "## effective capacity vs the certified list", "",
          "k on the last scored day, against the operating solar output (≥ 20 kW only) in "
          "`data/capacity/area.csv`. k includes the rooftops the list doesn't have and every loss the model "
          "doesn't, so it isn't expected to match; it is a sanity check on the order of size.", "",
          "| area | day | window ends | k GW | certified GW | k ÷ certified |", "|---|---|---|---:|---:|---:|"]
    for a in areas:
        r = t["k"][a]
        c = r["certified_gw"]
        cert = "–" if c is None else f"{c:.2f}"
        ratio = "–" if not c else f"{r['k_gw'] / c:.2f}"
        L.append(f"| {lab[a]} | {r['day']} | {r['window_end']} | {r['k_gw']:.2f} | {cert} | {ratio} |")
    L += ["", "## sensitivity: other assumptions", "",
          "nMAE of the physics on observed weather, same days as the first table. the default was fixed before "
          "this table was made; picking the best row here would be fitting on the test days.", "",
          "| setup | " + " | ".join(areas) + " | all |", "|---|" + "---:|" * (len(areas) + 1)]
    for name, r in t["sensitivity"].items():
        L.append(f"| {name} | " + " | ".join(_pct(r[a]) for a in [*areas, "all"]) + " |")
    L += [""] + [f"- **{n}:** {r['setup']}" for n, r in t["sensitivity"].items()]
    L += ["", "## the worst day-ahead days", "",
          "by the day's energy error as a share of the area's mean day (so a big area doesn't fill the list). "
          "the observed column says whether the weather forecast or the PV model missed.", "",
          "| area | day | actual GWh | day-ahead GWh | error, share of a mean day | observed GWh | curtailed GWh |",
          "|---|---|---:|---:|---:|---:|---:|"]
    for r in t["worst"]:
        L.append(f"| {lab.get(r['area'], r['area'])} | {r['day']} | {r['actual_gwh']:.1f} | {r['physics_gwh']:.1f} "
                 f"| {_signed(r['error_of_mean_day'])} | {r['physics_obs_gwh']:.1f} | {r['curtailed_gwh']:.1f} |")
    L += ["", "## limits", "",
          "- hours, not slots: an hour here is the mean of its two 30-minute slots. the same forecast on the "
          "slots themselves is in `data/baselines/SLOTS.md` (day 21).",
          "- one scale per area and day: the model has no idea of growth inside the window, of panels that "
          "face east or west, or of snow on panels (the scale only catches up after a few weeks).",
          "- the observed column uses ERA5 reanalysis, itself a model; its sunshine isn't a measurement.",
          "- before 2026-12 only the newest version of each grid file exists, so the actuals the scale learns "
          "from are revised values (rule 3 in `data/grid/REVISIONS.md`); that can flatter the scores a little.",
          "- the weights are non-residential solar only (day 17), and a prefecture split between two operators "
          "counts whole in one area.",
          "- the weights come from one release of the capacity list (the newest), also for 2025: the shares "
          "between prefectures are a little from the future. the scale k itself only uses the past.", ""]
    return "\n".join(L)


def load_inputs():
    from kaze.data import load
    grid = bl.grid_hours(load())
    return grid, wpp.load_observed(), fc.load_forecast()


def write_report(md: Path = OUT_MD, js: Path = OUT_JSON) -> str:
    grid, obs, fcst = load_inputs()
    w = wi.load_weights()
    setup = pv.DEFAULT
    r = median_dcac()
    variants = {"flat panels": replace(setup, tilt_deg=0.0),
                f"inverter limit, DC/AC {r:.2f}": replace(setup, dcac=round(r, 2))}
    t = build_tables(grid, obs, fcst, w, bl.delays(), setup, variants=variants)
    text = render(t)
    md, js = Path(md), Path(js)
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(text, encoding="utf-8")
    js.write_text(json.dumps(t, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return text
