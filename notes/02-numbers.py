"""Every number in notes/02-weather-physics-and-the-panels.md (roadmap day 23).

    python notes/02-numbers.py           # recompute and write notes/02-numbers.json
    python notes/02-numbers.py --check   # recompute and compare with the committed file

The physics numbers are recomputed here, not quoted from
`data/baselines/PHYSICS.md` or `SLOTS.md`: those two are rebuilt after every
weather fetch, so the figures in them move as new days arrive. This script
runs the same code (`kaze.physics.baseline_report.build_tables` and
`kaze.physics.slots.build_tables`) on the committed files cut at CUTOFF:
grid half hours that start before it, and weather up to the hour labelled
CUTOFF 00:00 (that hour ends at midnight, so it is still 30 november). Later
fetches then only move a number if an operator revises a month that's
already in, or if the capacity list gets a new release (the weights and the
capacity figures come from the newest one, as in day 20).

Claims the note makes in words ("in each of the three, winter is the worst
season") are checked too, under "claims"; the script fails if any is false.

`python -m kaze.notes notes/02-*.md` then checks that every number written in
the note is one of these. Takes about three minutes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kaze.data import load  # noqa: E402
from kaze.physics import baseline as bl  # noqa: E402
from kaze.physics import baseline_report as br  # noqa: E402
from kaze.physics import pv  # noqa: E402
from kaze.physics import slots as ps  # noqa: E402
from kaze.weather import forecast as fc  # noqa: E402
from kaze.weather import index as wi  # noqa: E402
from kaze.weather import parse as wpp  # noqa: E402
from kaze.weather import points as wp  # noqa: E402

CUTOFF = "2026-12-01"                 # exclusive, JST: target days up to 30 november 2026
WEATHER_END = "2026-12-01 01:00"      # exclusive: keeps the hour labelled 12-01 00:00 (23:00-24:00 on the 30th)
OUT = ROOT / "notes" / "02-numbers.json"
NOTE = "notes/02-weather-physics-and-the-panels.md"
SNOWY = ("01", "02", "05")            # Hokkaido, Tohoku, Hokuriku
SEASONS = ("DJF", "MAM", "JJA", "SON")
PHYS_SRC = ("kaze.physics.baseline_report.build_tables on data/grid/raw/ (slots before " + CUTOFF
            + "), data/weather/raw/ (to " + WEATHER_END + "), data/capacity/prefecture.csv")
SLOT_SRC = PHYS_SRC.replace("baseline_report", "slots")


def pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%"


def inputs():
    grid = load(None, None, CUTOFF)
    obs = wpp.load_observed(end=WEATHER_END)
    fcst = fc.load_forecast(end=WEATHER_END)
    return grid, obs, fcst


def physics_tables(grid, obs, fcst, w) -> dict:
    """The same call as `baseline_report.write_report`, on the cut inputs, without
    the sensitivity variants (the note doesn't use them)."""
    return br.build_tables(bl.grid_hours(grid), obs, fcst, w, bl.delays(), pv.DEFAULT)


def compute() -> dict:
    nums: dict[str, dict] = {}
    claims: dict[str, bool] = {}

    def add(key: str, shown: str, what: str, source: str = PHYS_SRC) -> None:
        nums[key] = {"shown": shown, "what": what, "source": source}

    grid, obs, fcst = inputs()
    w = wi.load_weights()
    t = physics_tables(grid, obs, fcst, w)
    m = t["main"]
    allm = m["all"]

    # --- the ingredients ---
    pts = wp.load_points()
    add("weather_points", str(len(pts)), "weather points (one per prefectural office, areas 01-09)",
        "data/weather/sources.json (points)")
    man = json.loads((ROOT / "data/capacity/manifest.json").read_text(encoding="utf-8"))
    add("capacity_files", str(len(man["files"])), "prefecture files in the capacity release",
        "data/capacity/manifest.json (files)")
    area = pd.read_csv(ROOT / "data/capacity/area.csv", dtype={"area": str})
    add("capacity_facilities", f"{int(area['facilities'].sum()):,}", "facilities of every kind in those files",
        "data/capacity/area.csv (sum of facilities)")
    add("capacity_unmatched", str(len(man["unmatched"])), "addresses not matched to a municipality",
        "data/capacity/manifest.json (unmatched)")
    sol = area[(area["kind"] == "solar") & (area["status"] == "operating") & (area["area"] != "10")]
    add("solar_output_gw", f"{sol['output_kw'].sum() / 1e6:.1f}",
        "operating certified solar output, areas 01-09, GW (facilities >= 20 kW)", "data/capacity/area.csv")
    add("window_days", str(t["window_days"]), "days in the window the scale k is fitted on", "kaze/physics/baseline.py")
    add("min_days", str(t["min_days"]), "fewest complete days the scale may be fitted on", "kaze/physics/baseline.py")

    # --- what it gets right ---
    add("days_scored", f"{allm['physics']['days']:,}", "area-days in the day-ahead table, all nine areas")
    add("nmae_all", pct(allm["physics"]["nmae"]), "day-ahead physics nMAE, all nine areas pooled")
    add("nmae_persistence", pct(allm["persistence"]["nmae"]), "persistence nMAE, same hours")
    add("nmae_mean7", pct(allm["mean7"]["nmae"]), "7-day slot mean nMAE, same hours")
    add("bias_all", pct(allm["physics"]["bias"]).lstrip("-"), "day-ahead bias, all nine (minus sign dropped: the note says 'low by')")
    add("daily_all", pct(allm["physics"]["daily_nmae"]), "nMAE of each day's energy, all nine")
    claims["physics_less_than_half_of_persistence"] = allm["physics"]["nmae"] < allm["persistence"]["nmae"] / 2
    claims["physics_beats_both_naive_in_every_area"] = all(
        m[a]["physics"]["nmae"] < min(m[a]["persistence"]["nmae"], m[a]["mean7"]["nmae"]) for a in m if a != "all")
    areas = [a for a in m if a != "all"]
    best = min(areas, key=lambda a: m[a]["physics"]["nmae"])
    worst = max(areas, key=lambda a: m[a]["physics"]["nmae"])
    claims["best_area_is_kyushu"] = best == "09"
    claims["worst_area_is_hokkaido"] = worst == "01"
    add("nmae_kyushu", pct(m["09"]["physics"]["nmae"]), "day-ahead nMAE, Kyushu")
    add("nmae_hokkaido", pct(m["01"]["physics"]["nmae"]), "day-ahead nMAE, Hokkaido")
    ratios = {a: v["k_gw"] / v["certified_gw"] for a, v in t["k"].items() if v.get("certified_gw")}
    add("k_ratio_min", f"{min(ratios.values()):.2f}", "smallest k / certified output on the last scored day")
    add("k_ratio_max", f"{max(ratios.values()):.2f}", "largest k / certified output on the last scored day")
    claims["k_ratio_max_is_hokkaido"] = max(ratios, key=ratios.get) == "01"

    # --- weather vs model ---
    add("nmae_observed", pct(allm["physics_obs"]["nmae"]), "the physics on observed weather (ERA5), same hours, all nine")
    share = 1 - allm["physics_obs"]["nmae"] / allm["physics"]["nmae"]
    add("share_removed_by_perfect_weather", pct(share, 0),
        "1 - observed nMAE / day-ahead nMAE: the part of the error a perfect weather forecast would remove")
    wl = t["worst"]
    weather_missed = sum(abs(r["physics_obs_gwh"] - r["actual_gwh"]) < abs(r["physics_gwh"] - r["actual_gwh"]) for r in wl)
    add("worst_days", str(len(wl)), "worst day-ahead days listed")
    add("worst_days_weather_missed", str(weather_missed),
        "of those, days where the physics on observed weather was closer to the actual than the day-ahead")
    hk = next(r for r in wl if r["area"] == "05" and r["day"] == "2025-05-30")
    add("hokuriku_0530_forecast_gwh", f"{hk['physics_gwh']:.1f}", "Hokuriku 2025-05-30, day-ahead forecast, GWh")
    add("hokuriku_0530_actual_gwh", f"{hk['actual_gwh']:.1f}", "Hokuriku 2025-05-30, actual (generated + curtailed), GWh")
    add("hokuriku_0530_observed_gwh", f"{hk['physics_obs_gwh']:.1f}", "Hokuriku 2025-05-30, physics on observed weather, GWh")
    claims["hokuriku_0530_is_the_worst_day"] = wl[0]["area"] == "05" and wl[0]["day"] == "2025-05-30"
    th = next(r for r in wl if r["area"] == "02" and r["day"] == "2026-03-14")
    add("tohoku_0314_forecast_gwh", f"{th['physics_gwh']:.1f}", "Tohoku 2026-03-14, day-ahead forecast, GWh")
    add("tohoku_0314_actual_gwh", f"{th['actual_gwh']:.1f}", "Tohoku 2026-03-14, actual, GWh")
    add("tohoku_0314_observed_gwh", f"{th['physics_obs_gwh']:.1f}", "Tohoku 2026-03-14, physics on observed weather, GWh")
    claims["tohoku_0314_observed_is_also_low"] = th["physics_obs_gwh"] < th["actual_gwh"] / 1.5

    # --- winter in the snowy areas ---
    s = t["seasons"]
    for a, name in (("01", "hokkaido"), ("02", "tohoku"), ("05", "hokuriku"), ("03", "tokyo")):
        add(f"djf_{name}", pct(s[a]["DJF"]["nmae"]), f"day-ahead nMAE in winter (DJF), area {a}")
    claims["winter_is_the_worst_season_in_each_snowy_area"] = all(
        max(SEASONS, key=lambda x: s[a][x]["nmae"]) == "DJF" for a in SNOWY)
    claims["winter_is_tokyos_best_season"] = min(SEASONS, key=lambda x: s["03"][x]["nmae"]) == "DJF"
    claims["hokuriku_winter_is_the_worst_area_season"] = max(
        ((a, x) for a in s for x in SEASONS), key=lambda ax: s[ax[0]][ax[1]]["nmae"]) == ("05", "DJF")

    # --- Tohoku's old scale ---
    delay = t["delay_hours"]["02"]
    add("tohoku_delay_days", str(int(delay // 24)), "Tohoku's longest publishing delay, whole days (revisions.json hours / 24)",
        "data/grid/revisions.json via kaze.physics.baseline.delays()")
    add("tohoku_bias", pct(m["02"]["physics"]["bias"]).lstrip("-"), "Tohoku day-ahead bias (minus sign dropped: 'low by')")
    add("tohoku_bias_observed", pct(m["02"]["physics_obs"]["bias"]).lstrip("-"), "Tohoku bias on observed weather ('low by')")
    claims["tohoku_has_the_most_negative_bias"] = min(areas, key=lambda a: m[a]["physics"]["bias"]) == "02"
    claims["tohoku_bias_is_negative_both_ways"] = m["02"]["physics"]["bias"] < 0 and m["02"]["physics_obs"]["bias"] < 0
    claims["every_other_area_within_1pct"] = all(abs(m[a]["physics"]["bias"]) < 0.01 for a in areas if a != "02")

    # --- the hour label ---
    st = ps.build_tables(grid, obs, fcst, w, bl.delays())
    da = st["weather"]["day-ahead"]["all"]
    add("slots_default_nmae", pct(da["clearsky"]["nmae"]), "day-ahead on 30-minute slots, clear-sky split, all nine",
        SLOT_SRC)
    add("slots_label_start_nmae", pct(da["label_start"]["nmae"]),
        "the same with the weather's hour label read as the start (wrong on purpose)", SLOT_SRC)
    claims["a_one_hour_slip_costs_more_than_the_weather_forecast"] = (
        da["label_start"]["nmae"] - da["clearsky"]["nmae"] > allm["physics"]["nmae"] - allm["physics_obs"]["nmae"])

    if not all(claims.values()):
        raise SystemExit("false claims: " + ", ".join(c for c, ok in claims.items() if not ok))
    return {"note": NOTE, "cutoff": CUTOFF, "numbers": nums, "claims": claims}


def dump(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed file, don't write")
    a = ap.parse_args(argv)
    new = compute()
    if a.check:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        diff = [k for k in new["numbers"] if old["numbers"].get(k, {}).get("shown") != new["numbers"][k]["shown"]]
        for key in diff:
            print(f"{key}: note has {old['numbers'].get(key, {}).get('shown')}, data now gives {new['numbers'][key]['shown']}")
        print("numbers unchanged" if not diff else f"{len(diff)} numbers moved since the note was written")
        return 1 if diff else 0
    OUT.write_text(dump(new), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(new['numbers'])} numbers, {len(new['claims'])} claims, all true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
