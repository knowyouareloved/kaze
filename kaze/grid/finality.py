"""When can a published value be treated as final?

`kaze.grid.revisions` counts which values changed. This module turns the same
history into an answer with an uncertainty: *if a value is k days old today,
how likely is it that the operator still changes it in the next week?*

Why it needs more than a share of changed values: we have watched for a couple
of weeks. A value from yesterday has been watched for one day, so "it hasn't
changed" says little about it, and counting it as unchanged would make the data
look more final than it is. In statistics that value is **censored**: we know it
survived at least one day, not how long it survives. The standard tool is the
Kaplan-Meier estimator (Kaplan and Meier 1958, "Nonparametric Estimation from
Incomplete Observations", JASA 53(282), 457-481; named as the origin of the method,
the paper wasn't opened for this). It goes through the days one
at a time and only divides by the values still being watched on that day:

    100 values are 0 days old. next day: all looked at again, 10 of them changed -> 10% changed
    day after: only 50 of the unchanged 90 have been watched that long, 5 changed -> 10% again
    survival after two days = 0.9 × 0.9 = 0.81, although only 15 of 100 were *seen* to change

Definitions
- **look**: a fetch that brought at least one new file for that area, so we know
  its server answered. A day without new bytes for an area is not a look: it may
  have been an outage.
- a yearly zip is a look at the moment the operator packed it (`Version.packed_at`).
  A month that exists only in a zip has been looked at once, so it says nothing
  about finality and isn't counted as "unchanged".
- **age k**: JST days between the slot's date and the look, D+k.
- **age group, next H days**: the values we looked at when they were, say, 15 to 30
  days old. Each age in the group is its own start ("it's day 15, what happens in the next
  week?", "it's day 16, ..."), and the group pools them. Starting only once per group would miss a
  correction of day 33 for a value first seen on day 20. The event is the first later look with another
  number. All we know is that it happened between two looks (**interval
  censoring**), so it's spread evenly over that gap: of a change somewhere in a
  9-day gap, 7/9 counts as "within 7 days". Dating it at the later look instead
  would hide it from the 7-day answer altogether.
- only half hours where the column isn't 0 at every look count. Solar at midnight
  is 0 for ever, and counting it would make solar look twice as final as it is.
- **material**: a change larger than `MATERIAL_SHARE` of the column's mean size in
  that area (over those half hours), and larger than `MATERIAL_MW`. A 1 MW rounding correction to a
  5,000 MW demand is a change, but no model or total notices it.

The 95% intervals resample whole days, not half hours (a cluster bootstrap): one
correction usually rewrites a whole day, so its 48 half hours are one piece of
evidence, not 48. With no change seen at all the bootstrap can only say 0, so the
upper limit is then 1 − 0.05^(1/days), the "rule of three" (about 3 ÷ days).
Both still treat days as independent, and one fetch can correct five days at
once, so the true uncertainty is larger than the interval.

    python -m kaze.grid.finality     # data/grid/finality.json, FINALITY.md, finality.svg
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.grid import parse as gp
from kaze.grid import revisions as gr
from kaze.grid.fetch import AREAS

OUT_JSON = gr.ROOT / "data" / "grid" / "finality.json"
OUT_MD = gr.ROOT / "data" / "grid" / "FINALITY.md"
OUT_SVG = gr.ROOT / "data" / "grid" / "finality.svg"

MATERIAL_SHARE = 0.01
MATERIAL_MW = 2.0
HORIZON = 7              # days ahead the report asks about
STEPS_PER_DAY = 4        # time after the start look is counted in steps of 6 hours
# age groups, first and last day
STARTS = {"D+0": (0, 0), "D+1": (1, 1), "D+2": (2, 2), "D+3 to 4": (3, 4), "D+5 to 7": (5, 7),
          "D+8 to 14": (8, 14), "D+15 to 30": (15, 30), "D+31 to 60": (31, 60)}
FINAL_BELOW = 0.01       # "final": less than a 1% chance of a material change in the next HORIZON days
MIN_DAYS = 5             # fewer days than this behind an estimate: printed in brackets, never used for a rule
BOOTSTRAP = 500
OLD_DAYS = 45            # months that ended this long ago are watched as whole files, not value by value


# ---------------------------------------------------------------- looks

def looks_of(area: str, hist: dict) -> list[pd.Timestamp]:
    """The fetches that brought something new for `area` as a csv (UTC, oldest first)."""
    return sorted({v.seen_at for (a, _), vs in hist.items() if a == area for v in vs if v.archive is None})


def file_looks(versions: list[gr.Version], area_looks: list[pd.Timestamp]) -> list[tuple[pd.Timestamp, int]]:
    """(moment, index of the version in force) for one monthly file, oldest first.

    A csv is looked at on every look of its area from its first download on; a copy in
    a zip once, when it was packed."""
    csvs = [i for i, v in enumerate(versions) if v.archive is None]
    out = [(v.packed_at, i) for i, v in enumerate(versions) if v.packed_at is not None]
    for t in area_looks:
        known = [i for i in csvs if versions[i].seen_at <= t]
        if known:
            out.append((t, known[-1]))
    return sorted(out)


def paths(versions: list[gr.Version], looks: list[tuple[pd.Timestamp, int]],
          raw: Path = gr.RAW) -> tuple[pd.DataFrame, np.ndarray]:
    """The value of every (slot, column) at every look: an index (date, start,
    column) and an array with one column per look, NaN where there was no number."""
    tables = {i: gr.read_version(versions[i], raw).melt(["date", "start"], gp.VALUE_COLUMNS, "column", "value")
              .dropna(subset="value").set_index(["date", "start", "column"])["value"]
              for i in sorted({i for _, i in looks})}
    index = pd.MultiIndex.from_arrays([[], [], []], names=["date", "start", "column"])
    for t in tables.values():
        index = t.index if not len(index) else index.union(t.index)
    v = np.column_stack([tables[i].reindex(index).to_numpy(float) for _, i in looks])
    return index.to_frame(index=False), v


# ---------------------------------------------------------------- estimating

Tally = list[tuple[int, int, int, int]]


def tally(ages: np.ndarray, values: np.ndarray, start: int, tol: float = 0.0) -> Tally:
    """Follow the values of one day and column from the first look at age `start`:
    a list of (from step, to step, still at risk, changed in between), one per later
    look, in steps of 1/STEPS_PER_DAY days after the start look.
    `values` is slots × looks; `ages` is each look's age in days, with a fraction.
    [] without a look at that age."""
    at = np.flatnonzero(np.floor(ages) == start)
    if not len(at):
        return []
    i = int(at[0])
    base = values[:, i]
    alive = ~np.isnan(base)
    out, before = [], 0
    for j in range(i + 1, len(ages)):
        now = values[:, j]
        alive = alive & ~np.isnan(now)  # a slot or number that went missing: not watched any more
        if not alive.any():
            break
        hit = alive & (np.abs(now - base) > tol)
        step = max(1, round((ages[j] - ages[i]) * STEPS_PER_DAY))
        out.append((min(before, step - 1), step, int(alive.sum()), int(hit.sum())))
        alive = alive & ~hit
        before = step
    return out


def follow(ages: np.ndarray, values: np.ndarray, group: tuple[int, int], tol: float = 0.0) -> list[Tally]:
    """One day's tallies, one for every age in `group` it was looked at."""
    starts = sorted({int(a) for a in np.floor(ages) if group[0] <= a <= group[1]})
    return [t for k in starts if (t := tally(ages, values, k, tol))]


def _steps(days: list[list[Tally]], horizon: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per day (row) and time step (column): values at risk and changes, plus whether
    the day was watched to the end of the horizon."""
    end = horizon * STEPS_PER_DAY
    at_risk, hits = np.zeros((len(days), end)), np.zeros((len(days), end))
    reached = np.zeros(len(days), dtype=bool)
    for i, starts in enumerate(days):
        for t in starts:
            for lo, hi, n, d in t:
                for b in range(lo, min(hi, end)):
                    at_risk[i, b] += n - d * (b - lo) / (hi - lo)  # those that changed earlier in the gap are gone
                    hits[i, b] += d / (hi - lo)
                if hi >= end:
                    reached[i] = True
                    break
    return at_risk, hits, reached


def _km(at_risk: np.ndarray, hits: np.ndarray) -> np.ndarray:
    """Kaplan-Meier from counts per step (last axis): the product of 1 − changed ÷ at risk."""
    share = np.divide(hits, at_risk, out=np.zeros_like(hits), where=at_risk > 0)
    return np.prod(1 - share, axis=-1)


def survival(days: list[list[Tally]], horizon: int) -> float | None:
    """P(no change within `horizon` days of the start look), pooling days (each a
    `follow`). None if nothing was watched that long."""
    at_risk, hits, reached = _steps(days, horizon)
    return float(_km(at_risk.sum(axis=0), hits.sum(axis=0))) if reached.any() else None


def estimate(watched: list[list[Tally]], horizon: int, rng: np.random.Generator) -> dict | None:
    """The chance of a change in the next `horizon` days, with a 95% interval over days."""
    used = [starts for starts in watched if starts]
    s = survival(used, horizon)
    if s is None:
        return None
    days = len(used)
    changed = sum(any(d and lo < horizon * STEPS_PER_DAY for t in starts for lo, _, _, d in t) for starts in used)
    if changed == 0:
        lo, hi = 0.0, 1 - 0.05 ** (1 / days)
    else:
        at_risk, hits, reached = _steps(used, horizon)
        # draw days with replacement; a draw is how often each day was picked, so pooling is a matrix product
        draws = rng.multinomial(days, np.full(days, 1 / days), size=BOOTSTRAP).astype(float)
        boot = 1 - _km(draws @ at_risk, draws @ hits)[draws @ reached > 0]
        lo, hi = (float(q) for q in np.quantile(boot, [0.025, 0.975]))
    return {"p": round(1 - s, 4), "low": round(lo, 4), "high": round(hi, 4), "days": days, "days_changed": changed}


def _tolerance(level: float) -> float:
    return max(MATERIAL_MW, MATERIAL_SHARE * level)


def _quantiles(x: np.ndarray) -> dict:
    q = np.quantile(x, [0.5, 0.9, 0.99])
    return {"p50": round(float(q[0]), 1), "p90": round(float(q[1]), 1), "p99": round(float(q[2]), 1),
            "max": round(float(np.max(x)), 1)}


def poisson_upper(events: int, exposure: float) -> float:
    """Exact one-sided 95% upper limit for a rate: `events` seen in `exposure`.
    Solves P(N <= events | mu) = 0.05 by bisection; 0 events gives 3.0 ÷ exposure."""
    def tail(mu: float) -> float:
        return sum(math.exp(-mu + n * math.log(mu) - math.lgamma(n + 1)) for n in range(events + 1))
    lo, hi = 1e-9, 10.0 + 5 * events
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if tail(mid) > 0.05 else (lo, mid)
    return hi / exposure


def closed_month_corrections(hist: dict, raw: Path = gr.RAW) -> list[dict]:
    """Every change to a month after it was over, with what it did to the month's switched-off energy.

    The age curves speak about single values. This is the same news month by month, because
    operators seem to go back over a whole month at once some weeks after its end."""
    out = []
    for (area, name), vs in sorted(hist.items()):
        month_end = pd.Period("{}-{:02d}".format(*gr.month_of(name)), "M").end_time.date()
        for a, b in zip(vs, vs[1:]):
            told, before = b.packed_at or b.seen_at, a.packed_at or a.seen_at
            if gr._jst_day(before) <= month_end:
                continue  # the older copy was still filling in
            # the old numbers were still there at the area's last look before the new ones
            before = max([before, *(t for t in looks_of(area, hist) if t < told)])
            old, new = gr.read_version(a, raw), gr.read_version(b, raw)
            diff = gr.compare(old, new)
            diff = diff[diff["kind"] == "changed"]
            if diff.empty:
                continue
            top = diff.loc[diff["delta"].abs().idxmax()]
            cut = [round(float(t[["solar_curtailed_mw", "wind_curtailed_mw"]].fillna(0).to_numpy().sum()) / 2, 1)
                   for t in (old, new)]
            out.append({"area": area, "file": name, "after": before.isoformat(), "by": told.isoformat(),
                        "days_after_month_end": [(gr._jst_day(before) - month_end).days, (gr._jst_day(told) - month_end).days],
                        "slots": len(new), "slots_changed": int(diff["start"].nunique()),
                        "columns_changed": int(diff["column"].nunique()), "max_abs_mw": round(abs(float(top["delta"])), 1),
                        "max_column": top["column"], "curtailed_mwh_before": cut[0], "curtailed_mwh_after": cut[1]})
    return out


def _final_from(ages: dict) -> dict:
    """The first age group from which the estimate stays below FINAL_BELOW, and the first
    from which even its upper limit does, as days (None: not shown yet)."""
    known = [(STARTS[k][0], e) for k, e in ages.items() if e["days"] >= MIN_DAYS]

    def first(key: str) -> int | None:
        good = None
        for k, e in reversed(known):
            if e[key] >= FINAL_BELOW:
                break
            good = k
        return good
    return {"best_guess": first("p"), "with_95_confidence": first("high")}


# ---------------------------------------------------------------- the report

def build(raw: Path = gr.RAW, seen_at=None, seed: int = 0) -> dict:
    """The whole report as one dict. The bootstrap is seeded, so the same history
    gives the same file."""
    hist = gr.readable_history(raw, seen_at)
    rng = np.random.default_rng(seed)
    cells: dict[tuple[str, str, str, str], list[list[Tally]]] = defaultdict(list)
    sizes: dict[tuple[str, str], list[tuple[float, int]]] = defaultdict(list)
    levels: dict[tuple[str, str], float] = {}
    old: dict = {"files": 0, "file_days": 0, "files_changed": 0, "zip_only_files": 0, "changed": []}
    areas: dict[str, dict] = {}

    collected: dict[str, list] = defaultdict(list)
    for (area, name), vs in sorted(hist.items()):
        area_looks = looks_of(area, hist)
        looks = file_looks(vs, area_looks)
        areas.setdefault(area, {"name": AREAS[area].name if area in AREAS else area,
                                "look_days": len({gr._jst_day(t) for t in area_looks})})
        month_end = pd.Period("{}-{:02d}".format(*gr.month_of(name)), "M").end_time.date()
        if len(looks) < 2:
            old["zip_only_files"] += int(vs[-1].archive is not None)
            continue
        if (gr._jst_day(looks[0][0]) - month_end).days >= OLD_DAYS:
            old["files"] += 1
            old["file_days"] += (gr._jst_day(looks[-1][0]) - gr._jst_day(looks[0][0])).days
            if len({i for _, i in looks}) > 1:
                old["files_changed"] += 1
                old["changed"].append(f"{area}/{name}")
            continue
        collected[area].append((looks, *paths(vs, looks, raw)))

    for area, files in collected.items():
        # the column's size in the newest version decides what "material" means, so it comes first
        for col in gp.VALUE_COLUMNS:
            newest = np.concatenate([v[(idx["column"] == col).to_numpy(), -1] for _, idx, v in files])
            newest = newest[~np.isnan(newest) & (newest != 0)]
            if len(newest):
                levels[(area, col)] = float(np.abs(newest).mean())
        for looks, idx, v in files:
            moments = [t.tz_convert(gp.JST).tz_localize(None) for t, _ in looks]
            for (day, col), where in idx.groupby(["date", "column"], sort=True).indices.items():
                if (area, col) not in levels:
                    continue  # a column that is 0 or blank throughout can't be revised in a way we'd learn from
                ages = np.array([(t - pd.Timestamp(day)) / pd.Timedelta(days=1) for t in moments])
                vals, ages = v[where][:, ages >= 0], ages[ages >= 0]
                vals = vals[(np.nan_to_num(vals) != 0).any(axis=1)]
                if len(ages) < 2 or not len(vals):
                    continue
                with np.errstate(invalid="ignore"):
                    step = np.abs(np.diff(vals, axis=1))
                    rows, cols = np.nonzero(step > 0)
                sizes[(area, col)] += [(float(step[r, c]), int(ages[c + 1])) for r, c in zip(rows, cols)]
                for k, days in STARTS.items():
                    cells[(area, col, k, "any")].append(follow(ages, vals, days))
                    cells[(area, col, k, "material")].append(follow(ages, vals, days, _tolerance(levels[(area, col)])))

    for area, info in areas.items():
        info["columns"] = {}
        for col in gp.VALUE_COLUMNS:
            if (area, col) not in levels:
                continue
            tol = _tolerance(levels[(area, col)])
            row: dict = {"mean_size_mw": round(levels[(area, col)], 1), "material_over_mw": round(tol, 1),
                         "changes": len(sizes[(area, col)])}
            if row["changes"]:
                size, lag = (np.array(x) for x in zip(*sizes[(area, col)]))
                row |= {"material_changes": int((size > tol).sum()), "size_mw": _quantiles(size),
                        "lag_days": _quantiles(lag)}
            for kind in ("any", "material"):
                row[kind] = {k: e for k in STARTS
                             if (e := estimate(cells[(area, col, k, kind)], HORIZON, rng))}
            row["final_from"] = _final_from(row["material"])
            info["columns"][col] = row

    pooled: dict[str, dict] = {}
    for col in gr.TARGETS:
        pooled[col] = {kind: {k: e for k in STARTS
                              if (e := estimate([t for a in areas for t in cells.get((a, col, k, kind), [])],
                                                HORIZON, rng))} for kind in ("any", "material")}
        pooled[col]["final_from"] = _final_from(pooled[col]["material"])
    if old["file_days"]:
        old["rate_upper_per_file_year"] = round(poisson_upper(old["files_changed"], old["file_days"]) * 365.25, 3)
    return {"horizon_days": HORIZON, "final_below": FINAL_BELOW, "material_share": MATERIAL_SHARE,
            "material_mw": MATERIAL_MW, "settle_days": gr.SETTLE_DAYS,
            "last_look": max(v.seen_at for vs in hist.values() for v in vs).isoformat(),
            "pooled": pooled, "areas": areas, "closed_months": closed_month_corrections(hist, raw), "older_files": old}


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%" if x < 0.0995 else f"{x * 100:.0f}%"


def _cell(e: dict | None) -> str:
    if e is None:
        return "–"
    if e["days"] < MIN_DAYS:
        return f"[{_pct(e['p'])}, only {e['days']} days]"
    return f"{_pct(e['p'])} ({_pct(e['low'])}–{_pct(e['high'])})"


def _age(x: int | None) -> str:
    return "not shown yet" if x is None else f"D+{x}"


def report_md(rep: dict) -> str:
    """The report as markdown (generated; edit the code, not the file)."""
    h, areas, old = rep["horizon_days"], rep["areas"], rep["older_files"]
    starts = [k for k in STARTS if any(k in p[kind] for p in rep["pooled"].values() for kind in ("any", "material"))]
    L = ["# when is a published value final?", "",
         "_generated by `python -m kaze.grid.finality` from the git history of `data/grid/raw/`; don't edit by hand. "
         "all numbers: `data/grid/finality.json`. what the words mean and why it's done this way: the top of "
         "`kaze/grid/finality.py`. which values changed, fetch by fetch: [`REVISIONS.md`](REVISIONS.md)._", "",
         f"**the question:** a value is k days old. how likely is it that the operator still changes it in the next {h} "
         "days? estimated with Kaplan-Meier survival curves, so a value we've only watched for a day doesn't count as "
         f"one that stayed the same. last look: {gr._when(rep['last_look'])} JST.", "",
         f"**material** = more than {rep['material_share']:.0%} of the column's mean size in that area and more than "
         f"{rep['material_mw']:g} MW. half hours where a column is 0 at every look (solar at night) don't count. in brackets: "
         "95% interval, resampling whole days.", "",
         "![chance of a material change by age](finality.svg)", "",
         "## all areas together", ""]
    for kind, title in (("material", "a material change"), ("any", "any change, however small,")):
        L += [f"**{title} in the next {h} days**, by the value's age:", "",
              "| column | " + " | ".join(starts) + " |", "|---|" + "---:|" * len(starts)]
        L += [f"| `{c}` | " + " | ".join(_cell(p[kind].get(k)) for k in starts) + " |"
              for c, p in rep["pooled"].items()]
        L.append("")
    L += [f"## from when a value can be treated as final (under {rep['final_below']:.0%})", "",
          "first: *best guess*, the age from which the estimate stays under the limit. second: *with 95% confidence*, the "
          "age from which even the upper end of the interval does. the second needs about 300 watched days without a "
          "change, so for a while it will mostly say how little has been watched. only ages with at least "
          f"{MIN_DAYS} watched days count. both take every day as separate evidence. operators also correct a whole month in "
          "one go (below), and that has hardly been watched yet, so read even the second number as a first sign.", "",
          "| area | days with a look | " + " | ".join(f"`{c}`" for c in gr.TARGETS) + " |",
          "|---|---:|" + "---|" * len(gr.TARGETS)]

    def both(f: dict) -> str:
        return f"{_age(f['best_guess'])} / {_age(f['with_95_confidence'])}"
    for a, i in areas.items():
        L.append(f"| {a} {i['name']} | {i['look_days']} | " + " | ".join(
            both(i["columns"][c]["final_from"]) if c in i["columns"] else "nothing but 0, or seen only once"
            for c in gr.TARGETS) + " |")
    L.append("| **all together** | | " + " | ".join(both(rep["pooled"][c]["final_from"]) for c in gr.TARGETS) + " |")
    L += ["", f"kaze's rule today is D+{rep['settle_days']} (`revisions.SETTLE_DAYS`).", "",
          "## how big the changes are and how late they come", "",
          "one row per area and column that changed. a change = one half hour's number differing between two "
          "looks in a row. lag = the value's age at the look that showed the change.", "",
          "| area | column | changes | material | size MW p50 / p90 / p99 / max | lag days p50 / p90 / max |",
          "|---|---|---:|---:|---:|---:|"]
    quiet = []
    for a, i in areas.items():
        moved = {c: r for c, r in i["columns"].items() if r["changes"]}
        if not moved:
            quiet.append(f"{a} {i['name']}")
        for c, r in sorted(moved.items(), key=lambda kv: -kv[1]["size_mw"]["max"]):
            s, g = r["size_mw"], r["lag_days"]
            L.append(f"| {a} {i['name']} | `{c}` | {r['changes']:,} | {r['material_changes']:,} | "
                     f"{s['p50']:g} / {s['p90']:g} / {s['p99']:g} / {s['max']:g} | "
                     f"{g['p50']:g} / {g['p90']:g} / {g['max']:g} |")
    if quiet:
        L += ["", f"nothing changed, or nothing could be watched twice, in: {', '.join(quiet)}."]
    L += ["", "## months corrected after they were over", ""]
    if rep["closed_months"]:
        L += ["the operator went back over a month that had already ended. *when*: days after the month's end, between the "
              "last look with the old numbers and the first with the new ones. *switched off*: the month's solar and wind "
              "curtailment before and after, which is what the ledger adds up. a correction like this hits hundreds of half "
              "hours at once, so here months are the pieces of evidence, not days, and the intervals above are too narrow "
              "for ages past the end of the month.", "",
              "| area | month's file | when | half hours changed | columns | largest change | switched off, MWh |",
              "|---|---|---|---:|---:|---|---|"]
        for m in rep["closed_months"]:
            a, b = m["days_after_month_end"]
            L.append(f"| {m['area']} {areas[m['area']]['name']} | {m['file']} | {a} to {b} days | {m['slots_changed']:,} of "
                     f"{m['slots']:,} | {m['columns_changed']} | {m['max_abs_mw']:g} MW `{m['max_column']}` | "
                     f"{m['curtailed_mwh_before']:,.0f} → {m['curtailed_mwh_after']:,.0f} |")
    else:
        L.append("none so far.")
    L += ["", "## older months", "",
          f"{old['files']:,} monthly files were already {OLD_DAYS} or more days past their month's end when we first "
          f"looked. together they've been watched for {old['file_days']:,} file-days, and {old['files_changed']} changed"
          + (f" ({', '.join(old['changed'])})" if old["changed"] else "") + "."]
    if old.get("rate_upper_per_file_year"):
        L.append(f"with 95% confidence that means fewer than {old['rate_upper_per_file_year']:g} changes per file and year"
                 " if corrections come one by one. an operator that re-issues a whole year at once breaks that assumption.")
    L += [f"{old['zip_only_files']} months exist only inside Chubu's yearly zips and have been seen once: "
          "nothing is known about whether they still change.", "",
          "## what this can't tell", "",
          "- changes made before our first look, and changes later than anything we've watched "
          "(a provisional month going 確報 is the big one: none has yet).",
          "- a correction that was undone between two looks.",
          "- whether May behaves like December: every watched day so far is from one season, with little curtailment.", ""]
    return "\n".join(L)


# the four target columns in a fixed order, so a column always keeps its colour
SERIES = {"demand_mw": "#257de0", "solar_mw": "#f47230", "wind_mw": "#00b894", "solar_curtailed_mw": "#f2a600"}
INK, MUTED, GRID = "#1f2328", "#59636e", "#e3e6ea"


def chart_svg(rep: dict, width: int = 760, height: int = 330) -> str:
    """Chance of a material change in the next HORIZON days (y) by the value's age (x), all areas."""
    left, right, top, bottom = 48, 180, 48, 56
    curves = {c: [(STARTS[k][0], e) for k, e in rep["pooled"][c]["material"].items() if e["days"] >= MIN_DAYS]
              for c in SERIES}
    curves = {c: pts for c, pts in curves.items() if pts}
    xmax = max([k for pts in curves.values() for k, _ in pts], default=1) or 1
    peak = max([e["p"] for pts in curves.values() for _, e in pts], default=0.0)
    ymax = next(y for y in (0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.0) if y >= peak)

    def x(k: float) -> float:
        return left + (width - left - right) * math.sqrt(k / xmax)

    def y(p: float) -> float:
        return height - bottom - (height - top - bottom) * p / ymax
    title = f"chance of a material change in the next {rep['horizon_days']} days, by the value's age"
    t = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
         f'font-family="system-ui, sans-serif" font-size="12" role="img"><title>{title}</title>',
         f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
         f'<text x="{left}" y="22" fill="{INK}" font-size="14" font-weight="600">{title}</text>']
    for f in (0, 0.5, 1.0):
        at = y(f * ymax)
        t += [f'<line x1="{left}" x2="{width - right}" y1="{at:.1f}" y2="{at:.1f}" stroke="{GRID}"/>',
              f'<text x="{left - 8}" y="{at + 4:.1f}" text-anchor="end" fill="{MUTED}">{f * ymax * 100:g}%</text>']
    t += [f'<text x="{x(k):.1f}" y="{height - bottom + 20}" text-anchor="middle" fill="{MUTED}">D+{k}</text>'
          for k in sorted({k for pts in curves.values() for k, _ in pts})]
    for c, pts in curves.items():
        line = " ".join(f"{x(k):.1f},{y(e['p']):.1f}" for k, e in pts)
        t.append(f'<polyline fill="none" stroke="{SERIES[c]}" stroke-width="2" stroke-linejoin="round" points="{line}"/>')
        t += [f'<circle cx="{x(k):.1f}" cy="{y(e["p"]):.1f}" r="4.5" fill="{SERIES[c]}" stroke="#ffffff" stroke-width="2">'
              f'<title>{c} D+{k}: {_pct(e["p"])}, 95% interval {_pct(e["low"])} to {_pct(e["high"])}, '
              f'{e["days"]} days × areas</title></circle>' for k, e in pts]
    # a legend next to the plot, highest starting curve first
    for i, c in enumerate(sorted(curves, key=lambda c: -curves[c][0][1]["p"])):
        at = top + 10 + 20 * i
        t += [f'<line x1="{width - right + 16}" x2="{width - right + 32}" y1="{at}" y2="{at}" stroke="{SERIES[c]}" '
              'stroke-width="3"/>', f'<text x="{width - right + 40}" y="{at + 4}" fill="{INK}">{c}</text>']
    t.append(f'<text x="{left}" y="{height - 10}" fill="{MUTED}">all areas together. a point stands for its age group, drawn '
             "at the first day. intervals: FINALITY.md</text></svg>")
    return "\n".join(t) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="From what age a published grid value can be treated as final.")
    ap.add_argument("--raw", type=Path, default=gr.RAW)
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-md", type=Path, default=OUT_MD)
    ap.add_argument("--out-svg", type=Path, default=OUT_SVG)
    ap.add_argument("--seen-at", help="when uncommitted files were downloaded, ISO with timezone (default: now)")
    args = ap.parse_args(argv)
    rep = build(args.raw, args.seen_at)
    args.out_json.write_text(gr._dumps(rep) + "\n", encoding="utf-8")
    args.out_md.write_text(report_md(rep), encoding="utf-8")
    args.out_svg.write_text(chart_svg(rep), encoding="utf-8")
    print(f"wrote {args.out_json}\nwrote {args.out_md}\nwrote {args.out_svg}")
    for c, p in rep["pooled"].items():
        print(f"{c:<20} D+2: {_cell(p['material'].get('D+2'))} chance of a material change in the next "
              f"{rep['horizon_days']} days; final from {_age(p['final_from']['best_guess'])} (best guess), "
              f"{_age(p['final_from']['with_95_confidence'])} (95% confidence)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
