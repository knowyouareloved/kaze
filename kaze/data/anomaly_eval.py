"""How often are the data-quality checks right? Hide known faults in copies of the
real data and count what `kaze.data.anomaly` finds.

A check that never speaks up looks perfect on clean data, and one that always does
finds every fault. Only planted faults show both sides, because then we know the answer:

- **recall**: the share of planted faults that some check pointed at.
- **precision**: the share of alarms that point at a planted fault. It depends on how
  many faults there are to find, so it's given for the rate planted here
  (`SHORT_FAULTS` + 1 per area and year), next to the false alarms per area and year,
  which don't depend on it.

What an alarm on the untouched data means is unknown: some are real mistakes in the
published files (that's what the checks are for). So precision is given twice, without
the alarms that were there before we planted anything (too kind) and counting all of
those as false (too harsh). The truth is in between.

Two years, two jobs, so the checks aren't graded on the data they were tuned on:
fiscal year 2024 picks the limits (`choose_limits`), fiscal year 2025 measures them.
Everything happens on copies in memory; no file under `data/grid/` is touched.

Most faults are planted **consistently**: when a column changes, supply total and demand
change with it, as they would if the operator's own system summed a wrong reading. Such a
fault passes the data contract. `one cell` is the opposite, a single wrong cell; the sum
gives it away at once.

    python -m kaze.data.anomaly_eval      # data/quality_eval.json and data/QUALITY_EVAL.md
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.data import anomaly as an
from kaze.grid import parse as gp

OUT_JSON = an.ROOT / "data" / "quality_eval.json"
OUT_MD = an.ROOT / "data" / "QUALITY_EVAL.md"

TUNE = ("2024-04-01", "2025-04-01")
TEST = ("2025-04-01", "2026-04-01")
SHORT_FAULTS = 8        # per area and year, plus one long one
ROUNDS = 12
SEED = 1223             # of the final run. while the checks were being written, seed 0 was used
GRID = [0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0]
BUDGET = 2.0            # alarms per area and year a tuned check may raise on untouched data
TUNED = ["spike", "jump", "level_shift", "interconnector_sum"]
DAY = gp.SLOTS_PER_DAY


@dataclass
class Fault:
    kind: str
    area: str
    first: pd.Timestamp
    last: pd.Timestamp
    size: str


# ---------------------------------------------------------------- planting

def _add(d: pd.DataFrame, i: int, j: int, column: str, delta: np.ndarray, consistent: bool = True) -> None:
    """Add `delta` MW to rows i..j of a column, and (if consistent) to the totals it feeds."""
    rows = slice(i, j + 1)
    d.loc[d.index[rows], column] += delta
    if consistent and column != "demand_mw":
        sign = -1 if column == "interconnector_mw" else 1
        d.loc[d.index[rows], ["supply_total_mw"]] += (sign * delta).reshape(-1, 1)
        d.loc[d.index[rows], ["demand_mw"]] += (sign * delta).reshape(-1, 1)
    elif consistent:  # demand itself is wrong: the operator's balance puts the difference on gas
        d.loc[d.index[rows], ["supply_total_mw"]] += np.asarray(delta).reshape(-1, 1)
        d.loc[d.index[rows], ["thermal_lng_mw"]] += np.asarray(delta).reshape(-1, 1)


def _level(d: pd.DataFrame, column: str) -> float:
    return float(d[column].abs().mean())


def one_cell(d, i, rng):
    c = rng.choice(["demand_mw", "thermal_coal_mw", "solar_mw", "interconnector_mw", "supply_total_mw"])
    share = rng.choice([0.05, 0.2])
    _add(d, i, i, c, np.array([rng.choice([-1, 1]) * max(5.0, share * _level(d, c))]).round(), consistent=False)
    return i, i, f"{share:.0%} of the mean"


def demand_reading(d, i, rng):
    share = rng.choice([0.05, 0.1, 0.2])
    _add(d, i, i, "demand_mw", np.array([rng.choice([-1, 1]) * share * d["demand_mw"].iat[i]]).round())
    return i, i, f"{share:.0%}"


def solar_reading(d, i, rng):
    i = i - i % DAY + 23 + int(rng.integers(0, 3))  # around noon
    share = rng.choice([0.25, 0.5, 1.0])
    _add(d, i, i, "solar_mw", np.array([-share * d["solar_mw"].iat[i]]).round())
    return i, i, f"−{share:.0%}"


def wrong_half_hour(d, i, rng):
    share = rng.choice([0.25, 0.5, 1.0])
    x = round(share * _level(d, "interconnector_mw"))
    _add(d, i, i + 1, "interconnector_mw", np.array([-x, x], float))
    return i, i + 1, f"{share:.0%} of the mean flow"


def frozen_feed(d, i, rng):
    n = int(rng.choice([2, 4, 8]))
    cols = gp.VALUE_COLUMNS
    d.loc[d.index[i + 1: i + n + 1], cols] = np.repeat(d[cols].to_numpy()[i: i + 1], n, axis=0)
    return i + 1, i + n, f"{n} half hours"


def stuck_meter(d, i, rng):
    i = i - i % DAY + 19
    n = int(rng.choice([3, 6]))
    c = rng.choice(["solar_mw", "wind_mw"])
    x = d[c].to_numpy(float)
    _add(d, i + 1, i + n, c, x[i] - x[i + 1: i + n + 1])
    return i, i + n, f"{n + 1} equal values"


def missing_feeder(d, i, rng):
    n = int(rng.choice([6, 24]))
    share = rng.choice([0.1, 0.2])
    _add(d, i, i + n - 1, "demand_mw", (-share * d["demand_mw"].to_numpy()[i: i + n]).round())
    return i, i + n - 1, f"−{share:.0%} for {n // 2} h"


def night_offset(d, i, rng):
    i -= i % DAY
    share = rng.choice([0.002, 0.01])
    x = max(1.0, round(share * float(d["solar_mw"].quantile(0.999))))
    d.loc[d.index[i: i + 3 * DAY], "solar_mw"] += x
    d.loc[d.index[i: i + 3 * DAY], "thermal_other_mw"] -= x
    return i, i + 3 * DAY - 1, f"{share:.1%} of the peak"


def shifted_clock(d, i, rng):
    i -= i % DAY
    days = int(rng.choice([7, 30]))
    j = min(i + days * DAY, len(d) - 1)
    d.loc[d.index[i + 1: j], gp.VALUE_COLUMNS] = d[gp.VALUE_COLUMNS].to_numpy()[i: j - 1]
    return i, j - 1, f"{days} days"


def relabelled(d, i, rng):
    i -= i % DAY
    share = rng.choice([0.1, 0.3])
    j = min(i + 30 * DAY, len(d))
    x = (share * d["hydro_mw"].to_numpy()[i:j]).round()
    d.loc[d.index[i:j], "hydro_mw"] -= x
    d.loc[d.index[i:j], "other_mw"] = d["other_mw"].fillna(0).to_numpy()[i:j] + x
    return i, j - 1, f"{share:.0%} of hydro"


def demand_step(d, i, rng):
    i -= i % DAY
    share = rng.choice([0.05, 0.15])
    j = min(i + 30 * DAY, len(d))
    _add(d, i, j - 1, "demand_mw", (share * d["demand_mw"].to_numpy()[i:j]).round())
    return i, j - 1, f"+{share:.0%}"


SHORT: dict[str, Callable] = {
    "one cell": one_cell, "wrong demand reading": demand_reading, "wrong solar reading": solar_reading,
    "flow in the wrong half hour": wrong_half_hour, "frozen feed": frozen_feed, "stuck meter": stuck_meter,
    "missing feeder": missing_feeder, "solar at night": night_offset}
LONG: dict[str, Callable] = {"shifted clock": shifted_clock, "relabelled column": relabelled, "demand step": demand_step}
WHAT = {
    "one cell": "one column wrong in one half hour, totals not adjusted",
    "wrong demand reading": "demand wrong in one half hour, totals consistent",
    "wrong solar reading": "part of the solar missing in one half hour near noon, totals consistent",
    "flow in the wrong half hour": "interconnector too low in one half hour, too high in the next (like Tohoku, 2026-02-25)",
    "frozen feed": "every column repeats the last row",
    "stuck meter": "solar or wind keeps one value in the morning, totals consistent",
    "missing feeder": "part of the demand missing for hours, totals consistent",
    "solar at night": "a constant offset on solar for 3 days, taken from other thermal",
    "shifted clock": "all values one half hour late, for days",
    "relabelled column": "part of hydro booked as other for 30 days, totals unchanged",
    "demand step": "demand too high for 30 days, totals consistent",
}


def plant(df: pd.DataFrame, rng: np.random.Generator, round_no: int = 0) -> tuple[pd.DataFrame, list[Fault]]:
    """A copy of `df` with SHORT_FAULTS short faults and one long one per area, far enough
    apart not to overlap. Kinds take turns, so each gets the same number of tries."""
    out, faults = [], []
    short, long = list(SHORT.items()), list(LONG.items())
    for a, (area, d) in enumerate(df.groupby("area", sort=True)):
        d = d.sort_values("start").reset_index(drop=True).copy()
        # the year in equal pieces: one for the long fault (three wide), one for each short one
        width = len(d) // (SHORT_FAULTS + 4)
        order = rng.permutation(SHORT_FAULTS + 2)
        at = 0
        for slot in order:
            if slot == 0:
                name, make = long[(a + round_no) % len(long)]
                i = at + int(rng.integers(8 * DAY, max(8 * DAY + 1, 3 * width - 38 * DAY)))
                at += 3 * width
            elif slot <= SHORT_FAULTS:
                name, make = short[(slot - 1 + a) % len(short)]
                i = at + int(rng.integers(DAY, width - 5 * DAY))
                at += width
            else:
                at += width
                continue
            first, last, size = make(d, i, rng)
            faults.append(Fault(name, str(area), d["start"].iat[first], d["start"].iat[last], str(size)))
        out.append(d)
    return pd.concat(out, ignore_index=True), faults


# ---------------------------------------------------------------- scoring

# how far from a fault an alarm may lie and still mean it: the checks that look at weeks react days around it
SLACK = {"solar_clock": pd.Timedelta(days=4), "level_shift": pd.Timedelta(days=4)}  # both use whole weeks
SLACK_DEFAULT = pd.Timedelta(hours=1)


MOVES_FLOW = ("one cell", "flow in the wrong half hour", "frozen feed", "shifted clock")


def hits(alarm: an.Alarm, fault: Fault) -> bool:
    """Does the alarm point at this fault? Same area (or a check on all areas at once) and touching in time."""
    if alarm.check == "interconnector_sum":  # speaks about all areas at once: the moment counts, not the area it names
        if fault.kind not in MOVES_FLOW:
            return False
    elif alarm.area != fault.area:
        return False
    slack = SLACK.get(alarm.check, SLACK_DEFAULT)
    a = pd.Timestamp(alarm.start, tz=gp.JST), pd.Timestamp(alarm.end, tz=gp.JST)
    if fault.kind in LONG and alarm.check not in ("solar_clock", "interconnector_sum"):  # these see edges: the first or the last half hour of the fault
        return any(a[0] - slack <= t <= a[1] + slack for t in (fault.first, fault.last))
    return a[0] <= fault.last + slack and a[1] >= fault.first - slack


def one_round(df: pd.DataFrame, before: set, rng: np.random.Generator, round_no: int, elevations: dict) -> dict:
    planted, faults = plant(df, rng, round_no)
    alarms = [a for a in an.scan(planted, elevations) if a.severity != "low" or a.check in ("level_shift", "night_solar")]
    found: list[set] = [set() for _ in faults]
    true: dict[str, int] = defaultdict(int)
    fresh: dict[str, int] = defaultdict(int)
    there: dict[str, int] = defaultdict(int)
    for a in alarms:
        if (a.check, a.area, a.column, a.start[:10]) in before:
            there[a.check] += 1  # raised without our help, so it can't take credit for a fault it happens to touch
            continue
        mine = [k for k, f in enumerate(faults) if hits(a, f)]
        for k in mine:
            found[k].add(a.check)
        if mine:
            true[a.check] += 1
        else:
            fresh[a.check] += 1
    return {"faults": [(f.kind, f.size, sorted(s)) for f, s in zip(faults, found)],
            "true": dict(true), "fresh": dict(fresh), "there": dict(there)}


def _window(df: pd.DataFrame, window: tuple[str, str]) -> pd.DataFrame:
    lo, hi = (pd.Timestamp(x, tz=gp.JST) for x in window)
    d = df[(df["start"] >= lo) & (df["start"] < hi)]
    full = d.groupby("area")["start"].count() >= 364 * DAY  # areas without the whole year sit out
    return d[d["area"].isin(full[full].index)].reset_index(drop=True)


def _elevations(df: pd.DataFrame) -> dict[str, np.ndarray]:
    return {str(a): an.highest_sun(d.sort_values("start")) for a, d in df.groupby("area")}


def _key(alarms: list[an.Alarm]) -> set:
    return {(a.check, a.area, a.column, a.start[:10]) for a in alarms}


def choose_limits(df: pd.DataFrame, seed: int = 1) -> dict:
    """On the tuning year: for every tuned check and every limit in GRID, the alarms per
    area and year on untouched data and the share of planted faults it finds by itself.
    The choice is the lowest limit that stays within BUDGET."""
    up = _elevations(df)
    areas = df["area"].nunique()
    saved = dict(an.LIMITS)
    table: dict[str, list[dict]] = {c: [] for c in TUNED}
    try:
        for limit in GRID:
            an.LIMITS.update({c: limit for c in TUNED})
            quiet = an.scan(df, up)
            rng = np.random.default_rng(seed)  # the same faults for every limit
            rounds = [one_round(df, _key(quiet), rng, k, up) for k in range(3)]
            seen = [f for r in rounds for f in r["faults"]]
            for c in TUNED:
                aimed = [f for f in seen if c in AIMED.get(f[0], ())]
                table[c].append({"limit": limit, "alarms_per_area_year": round(sum(a.check == c for a in quiet) / areas, 2),
                                 "recall": round(sum(c in f[2] for f in aimed) / len(aimed), 3) if aimed else None})
    finally:
        an.LIMITS.clear()
        an.LIMITS.update(saved)
    chosen = {c: next((r["limit"] for r in rows if r["alarms_per_area_year"] <= BUDGET), GRID[-1])
              for c, rows in table.items()}
    return {"table": table, "chosen": chosen}


# which check is meant to find which fault (used to judge a check on its own; the headline recall counts any check)
AIMED = {
    "wrong demand reading": ("spike", "jump"), "wrong solar reading": ("spike",),
    "flow in the wrong half hour": ("interconnector_sum", "spike"), "missing feeder": ("jump",),
    "shifted clock": ("solar_clock",), "relabelled column": ("level_shift",), "demand step": ("level_shift", "jump"),
}


def evaluate(df: pd.DataFrame, rounds: int = ROUNDS, seed: int = SEED) -> dict:
    """On the test year, with the limits as they are in `anomaly.LIMITS`."""
    up = _elevations(df)
    quiet = [a for a in an.scan(df, up) if a.severity != "low" or a.check in ("level_shift", "night_solar")]
    rng = np.random.default_rng(seed)
    res = [one_round(df, _key(quiet), rng, k, up) for k in range(rounds)]
    areas = df["area"].nunique()
    faults = [f for r in res for f in r["faults"]]
    kinds = {}
    for kind in WHAT:
        mine = [f for f in faults if f[0] == kind]
        by: dict[str, int] = defaultdict(int)
        for f in mine:
            for c in f[2]:
                by[c] += 1
        sizes = {}
        for size in dict.fromkeys(f[1] for f in mine):
            s = [f for f in mine if f[1] == size]
            sizes[size] = {"planted": len(s), "found": sum(bool(f[2]) for f in s)}
        kinds[kind] = {"planted": len(mine), "found": sum(bool(f[2]) for f in mine),
                       "sizes": dict(sorted(sizes.items(), key=lambda kv: (len(kv[0]), kv[0]))), "by_check": dict(by)}

    def total(key: str, check: str | None = None) -> int:
        return sum(v for r in res for c, v in r[key].items() if check in (None, c))

    def row(check: str | None) -> dict:
        t, f, b = (total(k, check) for k in ("true", "fresh", "there"))
        already = sum(check in (None, a.check) for a in quiet)
        return {"alarms_on_planted": t, "new_false": f, "already_there": b,
                "precision_kind": round(t / (t + f), 3) if t + f else None,
                "precision_harsh": round(t / (t + f + b), 3) if t + f + b else None,
                "false_per_area_year": round(f / rounds / areas, 2),
                "untouched_per_area_year": round(already / areas, 2)}
    recall_95 = _wilson(sum(bool(f[2]) for f in faults), len(faults))
    return {"rounds": rounds, "areas": int(areas), "faults": len(faults), "found": sum(bool(f[2]) for f in faults),
            "recall": round(sum(bool(f[2]) for f in faults) / len(faults), 3), "recall_95": recall_95,
            "all": row(None), "checks": {c: row(c) for c in an.CHECKS}, "kinds": kinds}


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a share k of n (Wilson's score interval; unlike p ± 2 s it stays inside 0..1)."""
    if not n:
        return 0.0, 1.0
    p, w = k / n, z * z / n
    mid, half = (p + w / 2) / (1 + w), z / (1 + w) * float(np.sqrt(p * (1 - p) / n + w / (4 * n)))
    return round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)


def build(df: pd.DataFrame | None = None, rounds: int = ROUNDS) -> dict:
    if df is None:
        from kaze.data import store as ds
        df = ds.load([a for a, why in ds.areas().items() if why is None], TUNE[0], TEST[1])
    tuning = choose_limits(_window(df, TUNE))
    return {"tune": TUNE, "test": TEST, "budget": BUDGET, "seed": SEED, "limits_used": dict(an.LIMITS), "tuning": tuning,
            "result": evaluate(_window(df, TEST), rounds)}


# ---------------------------------------------------------------- report

def _p(x: float | None) -> str:
    return "–" if x is None else f"{x:.0%}"


def report_md(rep: dict) -> str:
    r, t = rep["result"], rep["tuning"]
    a = r["all"]
    L = ["# how good are the data-quality checks?", "",
         "_generated by `python -m kaze.data.anomaly_eval`; don't edit by hand. numbers: `data/quality_eval.json`. "
         "it's run by hand when a check changes, not every day._", "",
         f"{r['faults']:,} faults were planted in copies of the real {rep['test'][0][:4]}-{int(rep['test'][1][:4]) % 100} "
         f"fiscal-year data ({r['areas']} areas, {r['rounds']} rounds, {SHORT_FAULTS} short faults and one long one per area "
         "each time), and the checks were run on them without knowing. the limits were picked on the year before.", "",
         f"- **recall {_p(r['recall'])}** (95% interval {_p(r['recall_95'][0])}–{_p(r['recall_95'][1])}): "
         f"{r['found']:,} of {r['faults']:,} planted faults were pointed at by at least one check.",
         f"- **precision between {_p(a['precision_harsh'])} and {_p(a['precision_kind'])}**: the first counts every alarm "
         "the untouched data raises as false, the second leaves them out. some of them are real mistakes by the "
         "operators, so the truth is in between.",
         f"- **on untouched data**: {a['untouched_per_area_year']:g} alarms per area and year.", "",
         "these numbers are about the faults planted here, at the sizes in the table. a kind of mistake nobody thought "
         "of isn't in it. and one honest limit: the checks were changed a few times after looking at results on the test "
         f"year (with other planted faults, seed 0; this run uses seed {rep['seed']}), so on data nobody has looked at yet "
         "they may do a little worse.", "",
         "## what is found and what isn't", "",
         "| fault | what was planted | found | by size | found by |", "|---|---|---:|---|---|"]
    for k, v in r["kinds"].items():
        sizes = "; ".join(f"{s}: {x['found']}/{x['planted']}" for s, x in v["sizes"].items())
        by = ", ".join(f"`{c}` {n}" for c, n in sorted(v["by_check"].items(), key=lambda kv: -kv[1]))
        L.append(f"| {k} | {WHAT[k]} | **{_p(v['found'] / v['planted'])}** ({v['found']}/{v['planted']}) | {sizes} | {by or '–'} |")
    L += ["", "## each check on its own", "",
          "an alarm on a planted fault is right, whichever check raised it. *new false*: alarms that only appeared after "
          "planting but point at nothing planted.", "",
          "| check | limit | right alarms | new false | already on untouched data | precision, harsh – kind | untouched data, "
          "alarms per area and year |", "|---|---:|---:|---:|---:|---:|---:|"]
    for c, v in r["checks"].items():
        limit = f"{rep['limits_used'][c]:g}" if c in rep["limits_used"] else "fixed"
        L.append(f"| `{c}` | {limit} | {v['alarms_on_planted']:,} | {v['new_false']} | {v['already_there']} "
                 f"| {_p(v['precision_harsh'])} – {_p(v['precision_kind'])} | {v['untouched_per_area_year']:g} |")
    L += ["", f"## how the limits were picked ({rep['tune'][0]} → {rep['tune'][1]})", "",
          f"for each check the lowest limit that raises at most {rep['budget']:g} alarms per area and year on the untouched "
          "tuning year. each cell: alarms per area and year on untouched data / share of the faults it's meant for that it "
          "finds by itself.", "",
          "| check | " + " | ".join(f"{g:g}" for g in GRID) + " | picked | in use |", "|---|" + "---:|" * (len(GRID) + 2)]
    for c, rows in t["table"].items():
        L.append(f"| `{c}` | " + " | ".join(f"{x['alarms_per_area_year']:g} / {_p(x['recall'])}" for x in rows)
                 + f" | **{t['chosen'][c]:g}** | {rep['limits_used'][c]:g} |")
    L.append("")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Precision and recall of the data-quality checks on planted faults.")
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-md", type=Path, default=OUT_MD)
    ap.add_argument("--rounds", type=int, default=ROUNDS)
    args = ap.parse_args(argv)
    from kaze.grid.revisions import _dumps
    rep = build(rounds=args.rounds)
    args.out_json.write_text(_dumps(rep) + "\n", encoding="utf-8")
    json.loads(args.out_json.read_text(encoding="utf-8"))
    args.out_md.write_text(report_md(rep), encoding="utf-8")
    r = rep["result"]
    print(f"recall {_p(r['recall'])} of {r['faults']} planted faults, precision {_p(r['all']['precision_harsh'])} to "
          f"{_p(r['all']['precision_kind'])}, {r['all']['untouched_per_area_year']:g} alarms per area-year on untouched data")
    print("limits picked on the tuning year:", rep["tuning"]["chosen"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
