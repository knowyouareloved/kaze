"""Every number in notes/01-when-japan-throws-away-sunshine.md (roadmap day 13).

    python notes/01-numbers.py           # recompute and write notes/01-numbers.json
    python notes/01-numbers.py --check   # recompute and compare with the committed file

Two kinds of entry:
- computed: from the grid store (`kaze.data.load`, i.e. `data/grid/raw/`) and the
  calendar (`kaze.calendar`), using only half hours that start before CUTOFF, so
  later fetches don't move them unless an operator revises a month that's
  already in. The fiscal-year figures are also checked against the committed
  ledger (`data/grid/curtailment.json`).
- quoted: a figure an earlier day already wrote into a committed report. The
  script checks the exact text still appears in that file.

Claims the note makes in words ("every one was a weekend or holiday") are
checked too, under "claims"; the script fails if any is false.

`python -m kaze.notes notes/01-*.md` then checks that every number written in
the note is one of these.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kaze import calendar as kc
from kaze import data
from kaze.data import contract

CUTOFF = "2026-12-01"          # exclusive, JST: everything computed ends with november 2026
OUT = ROOT / "notes" / "01-numbers.json"
NOTE = "notes/01-when-japan-throws-away-sunshine.md"
MATERIAL_MWH = 20.0            # day 07's threshold (data/grid/curtailment.json: material_day_mwh)
STORE_SRC = "data/grid/raw/ via kaze.data.load(), slots before " + CUTOFF


def fmt_int(x: float) -> str:
    return f"{round(x):,}"


def pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%"


def rate(curtailed: float, delivered: float) -> float:
    """Day 07's definition: curtailed / (delivered + curtailed)."""
    return curtailed / (delivered + curtailed)


def daily(df: pd.DataFrame) -> pd.DataFrame:
    """MWh per day: solar delivered, solar curtailed, solar + wind curtailed."""
    g = df.assign(vre_c=df["solar_curtailed_mw"] + df["wind_curtailed_mw"]).groupby("date")
    return g[["solar_mw", "solar_curtailed_mw", "vre_c"]].sum() * 0.5


def full_fiscal_year(df: pd.DataFrame, fy: int) -> pd.DataFrame | None:
    """The fiscal year's rows if every day has all 48 slots, else None."""
    s = df[(df["start"] >= pd.Timestamp(f"{fy}-04-01", tz="Asia/Tokyo"))
           & (df["start"] < pd.Timestamp(f"{fy + 1}-04-01", tz="Asia/Tokyo"))]
    n_days = pd.date_range(f"{fy}-04-01", f"{fy + 1}-03-31", freq="D").size
    return s if len(s) == n_days * 48 else None


def compute() -> dict:
    nums: dict[str, dict] = {}
    claims: dict[str, bool] = {}

    def add(key: str, shown: str, what: str, source: str = STORE_SRC) -> None:
        nums[key] = {"shown": shown, "what": what, "source": source}

    def quote(key: str, shown: str, what: str, path: str) -> None:
        text = (ROOT / path).read_text(encoding="utf-8")
        if shown not in text:
            raise SystemExit(f"{key}: {shown!r} is no longer in {path}")
        add(key, shown, what, path + " (quoted)")

    areas = sorted(a for a, why in data.areas().items() if why is None)
    grid = {a: data.load(a, None, CUTOFF) for a in areas}

    # --- the opening day: Kyushu, 17 may 2026 ---
    k = grid["09"]
    kd = daily(k)
    day = kd.loc[pd.Timestamp("2026-05-17").date()]
    add("kyushu_0517_delivered_gwh", f"{day.solar_mw / 1000:.1f}", "Kyushu solar delivered on 2026-05-17, GWh")
    add("kyushu_0517_curtailed_gwh", f"{day.solar_curtailed_mw / 1000:.1f}", "Kyushu solar curtailed on 2026-05-17, GWh")
    slot = k[k["start"] == pd.Timestamp("2026-05-17 10:30", tz="Asia/Tokyo")].iloc[0]
    add("kyushu_0517_1030_demand_mw", fmt_int(slot.demand_mw), "Kyushu demand, slot 10:30-11:00 on 2026-05-17, MW")
    add("kyushu_0517_1030_solar_mw", fmt_int(slot.solar_mw), "Kyushu solar delivered in that slot, MW")
    add("kyushu_0517_1030_curtailed_mw", fmt_int(slot.solar_curtailed_mw), "Kyushu solar curtailed in that slot, MW")
    add("kyushu_0517_1030_nuclear_mw", fmt_int(slot.nuclear_mw), "Kyushu nuclear in that slot, MW")
    add("kyushu_0517_1030_pumping_mw", fmt_int(-slot.pumped_hydro_mw), "Kyushu pumped hydro storing in that slot (minus the negative value), MW")
    add("kyushu_0517_1030_export_mw", fmt_int(slot.interconnector_mw), "Kyushu interconnector in that slot, MW (positive = export)")
    claims["kyushu_0517_1030_is_its_biggest_slot_of_the_day"] = bool(
        slot.solar_curtailed_mw == k[k["date"] == slot.date]["solar_curtailed_mw"].max())

    over = {a: daily(df).query("solar_curtailed_mw > solar_mw").index.tolist() for a, df in grid.items()}
    n_over = sum(len(v) for v in over.values())
    add("days_curtailed_more_than_delivered", str(n_over),
        "days on which an area's solar curtailed > solar delivered, all areas, MWh per day")
    add("days_curtailed_more_than_delivered_kyushu", str(len(over["09"])), "those days in Kyushu")
    claims["the_other_one_is_hokuriku_2026_05_02"] = (
        {a: [str(d) for d in v] for a, v in over.items() if v and a != "09"} == {"05": ["2026-05-02"]})
    claims["2026_05_17_is_one_of_them"] = pd.Timestamp("2026-05-17").date() in over["09"]

    # --- fiscal years, areas with every slot of the year ---
    ledger = json.loads((ROOT / "data/grid/curtailment.json").read_text(encoding="utf-8"))
    for fy in (2024, 2025):
        tot_c = tot_s = 0.0
        full = []
        for a, df in grid.items():
            s = full_fiscal_year(df, fy)
            if s is None:
                continue
            full.append(a)
            c, d = s["solar_curtailed_mw"].sum() * 0.5, s["solar_mw"].sum() * 0.5
            tot_c += c
            tot_s += d
            led = next(r for r in ledger["areas"][a]["by_fiscal_year"] if r["fiscal_year"] == fy)
            claims[f"fy{fy}_{a}_matches_ledger"] = bool(
                abs(led["solar_curtailed_mwh"] - c) < 1 and abs(led["solar_mwh"] - d) < 1)
            if a == "09":
                kc_ = c
                add(f"kyushu_fy{fy}_solar_rate", pct(rate(c, d), 2), f"Kyushu solar curtailment rate, FY{fy}")
        add(f"fy{fy}_areas_full_year", str(len(full)), f"areas with every slot of FY{fy}: {', '.join(full)}")
        add(f"fy{fy}_solar_curtailed_gwh", fmt_int(tot_c / 1000), f"solar curtailed in FY{fy}, those areas, GWh")
        add(f"fy{fy}_solar_rate", pct(rate(tot_c, tot_s), 2), f"solar curtailment rate in FY{fy}, those areas together")
        add(f"fy{fy}_kyushu_share", pct(kc_ / tot_c), f"Kyushu's share of the solar curtailed in FY{fy}, those areas")

    k26 = k[k["start"] >= pd.Timestamp("2026-04-01", tz="Asia/Tokyo")]
    add("kyushu_2026_apr_nov_solar_rate",
        pct(rate(k26.solar_curtailed_mw.sum(), k26.solar_mw.sum()), 2),
        "Kyushu solar curtailment rate, 2026-04-01 to 2026-11-30")
    may = k[(k["start"] >= pd.Timestamp("2026-05-01", tz="Asia/Tokyo"))
            & (k["start"] < pd.Timestamp("2026-06-01", tz="Asia/Tokyo"))]
    add("kyushu_2026_05_solar_rate", pct(rate(may.solar_curtailed_mw.sum(), may.solar_mw.sum())),
        "Kyushu solar curtailment rate, may 2026")
    aug = k[k["start"].dt.month == 8]
    claims["kyushu_no_august_curtailment"] = bool((aug.solar_curtailed_mw == 0).all())
    claims["kyushu_three_augusts"] = sorted(aug["start"].dt.year.unique().tolist()) == [2024, 2025, 2026]

    midday = k[k["start"].dt.hour.between(10, 13)].solar_curtailed_mw.sum() / k.solar_curtailed_mw.sum()
    add("kyushu_share_10_14", pct(midday, 0), "share of Kyushu's curtailed solar energy in slots starting 10:00-13:30, march 2024 to november 2026")

    # --- Tokyo and the calendar ---
    t = grid["03"]
    td = daily(t)
    mat = td[td.solar_curtailed_mw >= MATERIAL_MWH]
    add("tokyo_material_days", str(len(mat)), "Tokyo days with >= 20 MWh of solar curtailed, to november 2026")
    first = min(mat.index)
    claims["tokyo_first_material_day_2026_03_01"] = str(first) == "2026-03-01"
    claims["tokyo_nothing_curtailed_before"] = bool(td[td.index < first].solar_curtailed_mw.sum() == 0)
    cal = kc.days(str(first), CUTOFF, area="03")      # [start, end)
    off = set(pd.to_datetime(cal.loc[cal["day_off"], "date"]).dt.date)
    claims["tokyo_every_material_day_is_a_day_off"] = all(d in off for d in mat.index)
    claims["tokyo_has_never_curtailed_on_a_working_day"] = bool(
        td[[d not in off and d >= first for d in td.index]].solar_curtailed_mw.sum() == 0)
    peak = max(((a, df.loc[df.solar_curtailed_mw.idxmax()]) for a, df in grid.items()),
               key=lambda x: x[1].solar_curtailed_mw)
    add("biggest_slot_any_area_mw", fmt_int(peak[1].solar_curtailed_mw), "largest solar curtailed in one slot, any area, MW")
    claims["biggest_slot_is_tokyo_2026_05_05_1030"] = (
        peak[0] == "03" and peak[1].start == pd.Timestamp("2026-05-05 10:30", tz="Asia/Tokyo"))
    quote("kyushu_spring_working_days", "63%", "Kyushu: share of spring working days with >= 20 MWh solar curtailed", "data/CALENDAR.md")
    quote("kyushu_spring_days_off", "76%", "Kyushu: share of spring days off with >= 20 MWh solar curtailed", "data/CALENDAR.md")

    # --- the checks ---
    quote("kyushu_fy2024_vre_rate_ours", "4.76%", "Kyushu FY2024 solar + wind rate, ours", "data/grid/CURTAILMENT.md")
    quote("kyushu_fy2024_vre_rate_published", "4.8%", "Kyushu FY2024 rate in the government's table", "data/grid/CURTAILMENT.md")
    quote("occto_days", "128", "OCCTO's Kyushu curtailment days, FY2024", "data/grid/CURTAILMENT.md")
    quote("any_curtailment_days", "148", "Kyushu FY2024 days with any curtailed slot, ours", "data/grid/CURTAILMENT.md")
    add("material_day_mwh", f"{ledger['material_day_mwh']:g}", "day 07's threshold for a curtailment day, MWh",
        "data/grid/curtailment.json (material_day_mwh)")
    add("contract_rules", str(len(contract.RULES)), "rules in the data contract", "kaze/data/contract.py (RULES)")
    quote("store_months", "270", "monthly partitions in the store when measured", "data/STORE.md")
    quote("store_rows", "387,022", "rows in the store when measured", "data/STORE.md")
    quote("night_slots_nonzero", "495", "Kyushu night slots with solar != 0, 2026-11-01 to 2026-12-17", "data/grid/FORMAT.md")
    quote("night_slots_total", "744", "Kyushu night slots in that period", "data/grid/FORMAT.md")
    quote("night_max_mw", "74 MW", "largest night solar value in that period", "data/grid/FORMAT.md")
    nums["night_max_mw"]["shown"] = "74"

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
