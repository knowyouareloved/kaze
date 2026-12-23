"""Every number in notes/r1-anatomy-of-curtailment.md.

    python notes/r1-numbers.py             # recompute, write notes/r1-numbers.json and the figures
    python notes/r1-numbers.py --check     # recompute and compare with the committed file

Same shape as `01-numbers.py`: "numbers" (how each one is shown in the note, what
it is, where it comes from) and "claims" (sentences made in words, each checked;
the script fails if one is false). `python -m kaze.notes notes/r1-*.md` then
checks that every number written in the note is one of these.

Everything is computed from half hours before 2026-12-01 (`kaze.analysis.frame.CUTOFF`),
so later fetches only move a number if an operator revises a month already in.
The resampling uses fixed seeds: the same data gives the same intervals.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kaze import data
from kaze.analysis import concentration, figures, frame, hokuriku, nights, regime, trend
from kaze.grid.curtailment import MATERIAL_DAY_MWH
from kaze.grid.summary import AREA_NAMES_EN as NAME

NOTE = "notes/r1-anatomy-of-curtailment.md"
OUT = ROOT / "notes" / "r1-numbers.json"
FIGURES = ROOT / "notes" / "figures"
STORE = "data/grid/raw/ via kaze.data.load(), half hours before " + frame.CUTOFF
PUBLISHED = "data/grid/published_curtailment.json"


def study() -> dict:
    s = frame.slots()
    m = frame.midday(s)
    return {"s": s, "m": m, "kyushu": data.load("09", None, frame.CUTOFF, refresh=False),
            "chubu": nights.chubu_november(),
            "hokuriku": hokuriku.study(m), "regime": regime.study(s, m), "trend": trend.study(m),
            "concentration": concentration.study(s, m)}


def compute(r: dict, strict: bool = True) -> dict:
    nums: dict[str, dict] = {}
    claims: dict[str, bool] = {}
    intervals: dict[str, str] = {}

    def add(key: str, shown: str, what: str, how: str, source: str = STORE) -> None:
        if key in nums:
            raise SystemExit(f"{key} is defined twice")
        nums[key] = {"shown": shown, "what": what, "how": how, "source": source}

    def f(x: float, d: int = 0) -> str:
        """A number the way `kaze.notes` reads it: without its sign."""
        return f"{abs(x):,.{d}f}"

    def signed(x: float, d: int) -> str:
        return ("−" if round(x, d) < 0 else "") + f(x, d)

    def span(key: str, est: float, lo: float, hi: float, d: int, what: str, how: str) -> None:
        """An estimate with its 95% interval. `kaze.notes` ignores signs, so the
        interval is also kept as text; a test checks every "[a to b]" in the note."""
        add(key, f(est, d), what, how)
        add(key + "_low", f(lo, d), what + ", 95% interval, lower end", how)
        add(key + "_high", f(hi, d), what + ", 95% interval, upper end", how)
        intervals[key] = f"{signed(est, d)} [{signed(lo, d)} to {signed(hi, d)}]"

    m, s = r["m"], r["s"]
    add("half_hours", f(len(s)), "half hours in the study", "frame.slots")
    add("area_days", f(len(m)), "area-days in the study", "frame.midday")
    add("material_mwh", f"{MATERIAL_DAY_MWH:g}", "threshold for a curtailed day, MWh", "kaze.grid.curtailment")
    add("block_days", str(regime.BLOCK_DAYS), "length of a bootstrap block, days", "regime.BLOCK_DAYS")
    add("hac_lag", str(trend.HAC_LAG), "Newey-West lag, days", "trend.HAC_LAG")

    add("ci", "95%", "level of every interval", "stats.interval", "kaze/analysis/stats.py")

    # --- puzzle 1: Kyushu's nights ---
    k = r["kyushu"]
    w, dark, riv = nights.window(k), nights.dark_output(k), nights.rivals(k)
    fin = w[w["final"]]
    how = "nights.window"
    add("final_months", str(len(fin)), "final Kyushu months, 2024-03 to 2026-10", how)
    add("final_slots_outside", f(fin["slots_outside"].sum()), "half hours outside the daylight window in those months", how)
    claims["no_final_month_has_solar_outside_the_window"] = bool((fin["outside"] == 0).all())
    claims["november_2026_is_the_only_provisional_month_before_the_cutoff"] = w.index[~w["final"]].tolist() == ["2026-11"]
    add("nov_outside", f(w.loc["2026-11", "outside"]), "half hours outside the window with solar, november 2026", how)
    add("nov_slots_outside", f(w.loc["2026-11", "slots_outside"]), "half hours outside the window, november 2026", how)
    how = "nights.dark_output"
    for key, month in (("nov24", "2024-11"), ("nov25", "2025-11"), ("oct26", "2026-10"), ("nov26", "2026-11")):
        add(f"dark_{key}", f(dark.loc[month, "mean_mw"]),
            f"mean solar after dark, inside the window, {month}, MW ({dark.loc[month, 'slots']} half hours)", how)
    how = "nights.rivals"
    add("night_negative", str(riv["negative"]), "half hours below 0 outside the window, november 2026", how)
    add("night_positive", str(riv["positive"]), "half hours above 0 outside the window, november 2026", how)
    add("night_evening_share", f"{riv['evening_share'] * 100:.0f}%", "share of that energy between 18:30 and midnight", how)
    add("night_corr_gap", f(riv["corr_gap"], 2), "correlation with supply minus demand, clock time removed", how)
    add("night_corr_wind", f(riv["corr_wind"], 2), "correlation with wind (negative), clock time removed", how)
    add("night_corr_battery", f(riv["corr_battery"], 2), "correlation with the battery column, clock time removed", how)
    claims["night_solar_does_not_follow_the_balance_or_wind"] = abs(riv["corr_gap"]) < 0.2 and abs(riv["corr_wind"]) < 0.2
    add("dark_oct26_slots", str(dark.loc["2026-10", "slots"]), "fully dark half hours inside the window, october 2026", "nights.dark_output")
    noon = nights.noon(k)
    shift = abs(noon["2026-11"] - noon[["2024-11", "2025-11"]].mean()) * 60
    add("noon_shift_min", f(shift, 0), "minutes the centre of the solar day moved, november 2026 against 2024 and 2025", "nights.noon")
    claims["dark_output_grew_in_final_files_before_november_2026"] = bool(
        dark.loc["2024-11", "mean_mw"] < 2 and dark.loc["2025-11", "mean_mw"] > 8 and dark.loc["2026-10", "mean_mw"] > 40)

    ch = r["chubu"]
    how, src = "nights.chubu_november", "data/grid/raw/04/ (eria_jukyu_2026.zip and eria_jukyu_202611_04.csv)"
    add("chubu_dark", f(ch["dark_slots"]), "Chubu, november 2026: half hours dark over the whole area", how, src)
    add("chubu_dark_solar", f(ch["new_nonzero"]), "of those, with solar in today's csv", how, src)
    add("chubu_dark_max", f(ch["max_mw"]), "largest of them, MW", how, src)
    claims["chubus_earlier_copy_had_no_solar_in_the_dark"] = ch["old_nonzero"] == 0
    claims["chubus_dark_solar_was_all_moved_out_of_other"] = ch["all_from_other"]
    claims["chubu_reports_it_every_night_of_november"] = ch["nights"] == 30

    # --- puzzle 2: Hokuriku ---
    h = r["hokuriku"]
    sp = h["split"]
    how = "hokuriku.split_year"
    add("hok_early_ours", f(sp["early_ours"], 1), "Hokuriku april to july 2024, ours, GWh", how)
    add("hok_early_pub", f(sp["early_published"], 1), "the operator's own figure for the same months, GWh", how, PUBLISHED)
    add("hok_late_ours", f(sp["late_ours"], 2), "Hokuriku august 2024 to march 2025, ours, GWh", how)
    add("hok_late_pub", f(sp["late_published"], 2), "published year minus the operator's april to july, GWh", how, PUBLISHED)
    add("hok_gap", f(sp["gap_early"], 1), "april to july gap, GWh", how)
    add("hok_year_ours", f(sp["early_ours"] + sp["late_ours"], 1), "Hokuriku FY2024, ours, GWh", how)
    add("hok_year_pub", f(sp["early_published"] + sp["late_published"], 1), "Hokuriku FY2024, published, GWh", how, PUBLISHED)
    add("hok_other_basis", f(sp["early_other_basis"], 1), "april to july on the operator's other basis, scaled like the year, GWh", how, PUBLISHED)
    claims["the_other_basis_is_still_below_ours"] = sp["early_other_basis"] < sp["early_ours"]
    d24, d25 = h["days"]
    add("hok_days_24", str(d24["ours"]), "Hokuriku curtailed days, FY2024", "hokuriku.days")
    add("hok_days_25", str(d25["ours"]), "Hokuriku curtailed days, FY2025", "hokuriku.days")
    claims["hokuriku_days_match_occto_every_month_both_years"] = all(
        d["months_equal"] == 12 and d["ours"] == d["published"] for d in (d24, d25))
    part = {(p["area"], p["from"]): p for p in h["part_year"]}
    toh = part["02", "2024-04"]
    add("toh_early_ours", f(toh["ours_gwh"], 2), "Tohoku april to july 2024, ours, GWh", "hokuriku.part_year")
    add("toh_early_pub", f(toh["published_gwh"], 2), "Tohoku april to july 2024, the operator's, GWh", "hokuriku.part_year", PUBLISHED)
    p25 = part["05", "2025-04"]
    add("hok_25_ours", f(p25["ours_gwh"], 2), "Hokuriku april to july 2025, ours, GWh", "hokuriku.part_year")
    add("hok_25_pub", f(p25["published_gwh"], 2), "Hokuriku april to july 2025, the operator's, GWh", "hokuriku.part_year", PUBLISHED)
    add("hok_ratio", f(hokuriku.PUBLISHED_RATIO, 2), "april to july 2024: published ÷ ours", "hokuriku.PUBLISHED_RATIO")
    claims["the_ratio_constant_is_current"] = abs(1 / part["05", "2024-04"]["ratio"] - hokuriku.PUBLISHED_RATIO) < 1e-3
    rng = {x["area"]: x for x in h["addback_range"]}
    how = "hokuriku.addback_range"
    add("addback_fits", str(rng["05"]["fits"]), "versions of the add-back regression", how)
    add("addback_hok_low", f(rng["05"]["lowest"], 2), "Hokuriku, lowest estimate", how)
    add("addback_hok_high", f(rng["05"]["highest"], 2), "Hokuriku, highest estimate", how)
    others = [v for a, v in rng.items() if a != "05"]
    add("addback_other_low", f(min(o["lowest"] for o in others), 2), "Tohoku, Kansai, Chugoku, Shikoku: lowest", how)
    add("addback_other_high", f(max(o["highest"] for o in others), 2), "the same four: highest", how)
    add("addback_excludes", str(rng["05"]["excludes_ratio"]), "versions whose 95% interval leaves out the published ratio", how)

    # the 20 MWh rule on a second year
    kd = {d["fiscal_year"]: d for d in hokuriku.days(m, hokuriku.published(), "09")}
    add("occto_kyushu_25", str(kd[2025]["published"]), "OCCTO's Kyushu curtailment days, FY2025", "hokuriku.days", PUBLISHED)
    add("months_in_year", "12", "months compared", "hokuriku.days", PUBLISHED)
    add("occto_months_equal", str(kd[2025]["months_equal"]), "months of FY2025 in which our count equals OCCTO's", "hokuriku.days")
    claims["kyushu_fy2025_total_equals_occto"] = kd[2025]["ours"] == kd[2025]["published"]
    claims["kyushu_fy2024_matches_every_month"] = kd[2024]["months_equal"] == 12

    # --- when ---
    reg = r["regime"]
    b = reg["09"]["boundary"]
    span("kyu_threshold", b["threshold_gw"], b["low"], b["high"], 1, "Kyushu: residual load at which a day is as likely as not curtailed, GW", "regime.boundary")
    span("kyu_width", b["width_gw"], b["width_low"], b["width_high"], 1, "Kyushu: GW of residual load from a 10% to a 90% chance", "regime.boundary")
    add("width_from", "10%", "lower end of that range of chances", "regime.WIDTH", "kaze/analysis/regime.py")
    add("width_to", "90%", "upper end of that range of chances", "regime.WIDTH", "kaze/analysis/regime.py")
    for a in reg:
        q = reg[a].get("boundary")
        if q:
            span(f"thr_{a}", q["threshold_gw"], q["low"], q["high"], 1, f"{NAME[a]}: threshold, GW", "regime.boundary")
            add(f"thr_share_{a}", f"{q['share_of_demand'] * 100:.0f}%", f"{NAME[a]}: threshold as a share of mean midday demand", "regime.boundary")
            add(f"auc_{a}", f(q["auc"], 2), f"{NAME[a]}: how well residual load alone sorts the days (0.5 coin, 1 perfect)", "regime.boundary")
            add(f"days_{a}", str(q["curtailed_days"]), f"{NAME[a]}: curtailed days", "regime.boundary")
    aucs = [reg[a]["boundary"]["auc"] for a in reg if "boundary" in reg[a]]
    add("auc_min", f(min(aucs), 2), "lowest of the areas' scores", "regime.boundary")
    add("auc_max", f(max(aucs), 2), "highest of the areas' scores", "regime.boundary")
    x = reg["09"]["exchange"]
    span("kyu_nuclear", x["nuclear"], x["nuclear_low"], x["nuclear_high"], 1, "Kyushu: GW the threshold moves per GW of nuclear", "regime.exchange")
    add("kyu_nuc_min", f(x["nuclear_min_mw"] / 1000, 1), "Kyushu nuclear, lowest midday, GW", "regime.exchange")
    add("kyu_nuc_max", f(x["nuclear_max_mw"] / 1000, 1), "Kyushu nuclear, highest midday, GW", "regime.exchange")
    add("kyu_off", f(x["day_off"], 1), "Kyushu: GW the threshold is lower on a day off, all else equal", "regime.exchange")
    claims["kyushu_nuclear_interval_holds_one_and_not_zero"] = 0 < x["nuclear_low"] < 1 < x["nuclear_high"]
    claims["a_day_off_does_not_raise_kyushus_threshold"] = x["day_off_high"] < 0
    n6 = reg["06"]["exchange"]
    n7 = reg["07"]["exchange"]
    claims["kansai_and_chugoku_nuclear_intervals_hold_zero"] = all(
        n["nuclear_low"] < 0 < n["nuclear_high"] for n in (n6, n7))
    dt = reg["09"]["day_type"]
    add("kyu_working", f"{dt['working'] * 100:.0f}%", "Kyushu: share of working days curtailed", "regime.by_day_type")
    add("kyu_dayoff", f"{dt['off'] * 100:.0f}%", "Kyushu: share of days off curtailed", "regime.by_day_type")
    c = reg["09"]["responses"]
    how = "regime.responses (weighted by curtailed energy)"
    for key, what in (("curtailed_mw", "switched off"), ("demand", "demand"), ("potential", "potential solar and wind"),
                      ("nuclear", "nuclear"), ("firm", "hydro, geothermal and biomass"), ("thermal", "thermal"),
                      ("storing", "pumped hydro and batteries storing"), ("export", "exports")):
        add(f"kyu_during_{key}", f(c[key] / 1000, 1), f"Kyushu while curtailing: {what}, GW", how)
    add("kyu_store_room", f"{c['store_room'] * 100:.0f}%", "upper bound: curtailed energy that would fit under the best storing rate seen", how)
    add("kyu_export_room", f"{c['export_room'] * 100:.0f}%", "upper bound: the same for the best export seen", how)
    add("kyu_either_room", f"{c['either_room'] * 100:.0f}%", "upper bound: both together", how)
    for a in ("03", "04", "06"):
        add(f"importing_{a}", f"{reg[a]['responses']['importing'] * 100:.0f}%", f"{NAME[a]}: share of curtailed energy switched off while the area was a net importer", how)

    # --- rising? ---
    t = r["trend"]
    how = "trend.season"
    for a, v in t["season"].items():
        for y, q in v["rate"].items():
            add(f"rate_{a}_{y}", f"{q:.1f}%", f"{NAME[a]}: solar + wind curtailment rate, FY{y}, 1 april to {'31 october' if a == '02' else '30 november'}", how)
        q = v["change_2024_2026"]
        span(f"change_{a}", q["points"], q["low"], q["high"], 1, f"{NAME[a]}: change FY2024 to FY2026, points", how)
    up = [a for a, v in t["season"].items() if v["change_2024_2026"]["low"] > 0]
    claims["four_areas_rose_over_the_same_days"] = up == ["01", "02", "03", "09"]
    claims["no_area_fell_clearly"] = all(v["change_2024_2026"]["high"] > 0 for v in t["season"].values())
    q = t["season"]["09"]["change_2025_2026"]
    span("kyu_change_25_26", q["points"], q["low"], q["high"], 1, "Kyushu: change FY2025 to FY2026, points", how)
    km = t["kyushu_month"]
    add("kyu_may_share", f"{km['share'] * 100:.0f}%", "share of Kyushu's FY2025 to FY2026 increase that is may alone", "trend.month_driving")
    claims["the_driving_month_is_may"] = km["month"] == 5
    sl, sc = t["slope"], t["slope_given_conditions"]
    for a in ("01", "02", "09"):
        span(f"slope_{a}", sl[a]["per_year"], sl[a]["low"], sl[a]["high"], 1,
             f"{NAME[a]}: points per year, season removed", "trend.slope")
        add(f"slope_{a}_p", f(sl[a]["p"], 2) if sl[a]["p"] >= 0.01 else f(sl[a]["p"], 3), f"{NAME[a]}: p-value alone", "trend.slope")
        add(f"slope_{a}_holm", f(sl[a]["p_holm"], 2) if sl[a]["p_holm"] >= 0.01 else "0.01", f"{NAME[a]}: p-value after Holm (0.01 = below 0.01)", "trend.slopes")
        span(f"slope_cond_{a}", sc[a]["per_year"], sc[a]["low"], sc[a]["high"], 1,
             f"{NAME[a]}: points per year with sun, demand and nuclear held fixed", "trend.slope")
    claims["after_holm_only_hokkaido_and_tohoku_rise"] = [a for a in sl if sl[a]["p_holm"] < 0.05] == ["01", "02"]
    claims["given_conditions_only_hokkaido_rises"] = [a for a in sc if sc[a]["p_holm"] < 0.05] == ["01"]
    claims["no_area_has_a_yearly_interval_without_zero"] = all(v["low"] < 0 < v["high"] for v in t["yearly"].values())
    y9 = t["yearly"]["09"]
    span("yearly_09", y9["per_year"], y9["low"], y9["high"], 1, "Kyushu: points per year from three yearly rates, 1 degree of freedom", "trend.yearly")
    e = t["explained"]["09"]["2024_2026"]["residual_after_nuclear"]
    how = "trend.explained"
    add("kyu_exp_change", f(e["change_mw"]), "Kyushu: change in midday curtailed MW, FY2024 to FY2026", how)
    span("kyu_exp_often", e["often"], e["often_low"], e["often_high"], 0, "part from how often room was short (after nuclear), MW", how)
    span("kyu_exp_much", e["much"], e["much_low"], e["much_high"], 0, "part from more curtailed at the same room, MW", how)
    claims["kyushus_same_room_part_holds_zero"] = e["much_low"] < 0 < e["much_high"]
    n = m[(m["area"] == "09") & m["month"].isin([4, 5])].groupby("fy")["nuclear"].mean() / 1000
    for fy in (2024, 2025, 2026):
        add(f"kyu_spring_nuclear_{fy}", f(n[fy], 1), f"Kyushu: mean midday nuclear, april and may {fy}, GW", "frame.midday")
    v = t["season"]["09"]["means"]["potential"]
    add("kyu_potential_25", f(v["2025"] / 1000, 1), "Kyushu: mean midday potential solar + wind, april to november 2025, GW", "trend.season")
    add("kyu_potential_26", f(v["2026"] / 1000, 1), "the same, 2026, GW", "trend.season")
    kh = t["kyushu_history"]
    for y, q in kh["rates"].items():
        add(f"history_{y}", f"{q:.1f}%", f"Kyushu, whole fiscal year {y}, solar + wind", "trend.kyushu_history",
            STORE if y == "2025" else PUBLISHED)
    add("history_step", f(kh["typical_step"], 1), "typical (root mean square) change from one year to the next, points", "trend.kyushu_history", PUBLISHED)
    add("history_ups", str(kh["ups"]), "years in which it rose", "trend.kyushu_history", PUBLISHED)
    add("history_downs", str(kh["downs"]), "years in which it fell", "trend.kyushu_history", PUBLISHED)
    claims["fy2025_is_below_fy2023"] = kh["rates"]["2025"] < kh["rates"]["2023"]

    # --- few days, many areas ---
    co = r["concentration"]
    for a in ("02", "05", "06", "09"):
        for y in ("2024", "2025"):
            q = co["days"][a][y]
            add(f"top10_{a}_{y}", f"{q['top_share'] * 100:.0f}%", f"{NAME[a]} FY{y}: share of curtailed energy on the 10 biggest days", "concentration.days")
            add(f"half_{a}_{y}", str(q["days_for_half"]), f"{NAME[a]} FY{y}: days that hold half of it", "concentration.days")
    add("top_n", "10", "days counted in the top share", "concentration.days", "kaze/analysis/concentration.py")
    pairs = co["together"]
    solid = [p for p in pairs if p["p_holm"] < 0.05]
    add("pairs", str(len(pairs)), "pairs of areas", "concentration.together")
    add("pairs_solid", str(len(solid)), "pairs sharing more days than season and calendar explain, after Holm", "concentration.together")
    claims["every_solid_pair_has_a_lift_above_one"] = all(p["low"] > 1 for p in solid)
    west = [p for p in solid if p["a"] in concentration.HZ60 and p["b"] in concentration.HZ60]
    add("pairs_solid_west", str(len(west)), "of those, both on 60 Hz", "concentration.together")
    add("hz_west", "60", "frequency of the western grid, Hz", "constant", "public knowledge")
    add("lift_low", f(min(p["lift"] for p in solid), 1), "smallest lift among those pairs", "concentration.together")
    add("lift_high", f(max(p["lift"] for p in solid), 1), "largest lift among those pairs", "concentration.together")
    ky = co["company"]["09"]
    add("kyu_company", f"{ky['with_any'] * 100:.0f}%", "Kyushu: share of curtailed energy while another 60 Hz area was curtailing", "concentration.company")
    add("kyu_company_most", f"{ky['with_most'] * 100:.0f}%", "Kyushu: the same with at least 3 of the 5 others", "concentration.company")
    add("others_most", "3", "how many others that means", "concentration.company", "kaze/analysis/concentration.py")
    add("others_all", str(ky["others"]), "other 60 Hz areas", "concentration.company")

    bad = [c for c, ok in claims.items() if not ok]
    if bad and strict:
        raise SystemExit("false claims: " + ", ".join(bad))
    return {"note": NOTE, "cutoff": frame.CUTOFF, "numbers": nums, "intervals": intervals, "claims": claims}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed file, don't write")
    a = ap.parse_args(argv)
    r = study()
    new = compute(r, strict=not a.check)
    if a.check:
        old = json.loads(OUT.read_text(encoding="utf-8"))["numbers"]
        moved = [k for k, v in new["numbers"].items() if old.get(k, {}).get("shown") != v["shown"]]
        for key in moved:
            print(f"{key}: note has {old.get(key, {}).get('shown')}, data now gives {new['numbers'][key]['shown']}")
        false = [c for c, ok in new["claims"].items() if not ok]
        for c in false:
            print(f"no longer true: {c}")
        print(f"{len(moved)} numbers moved since the note was written" if moved else "numbers unchanged")
        return 1 if moved or false else 0
    OUT.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(new['numbers'])} numbers, {len(new['claims'])} claims, all true")
    for p in figures.write(r, FIGURES):
        print(f"wrote {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
