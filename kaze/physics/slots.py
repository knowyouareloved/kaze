"""The physics baseline on the grid's 30-minute slots (day 21).

Day 20 scored the physics forecast by hour, because the weather is hourly and an
hour is the mean of two grid slots. The forecast kaze publishes has to be per
slot (the grid's own resolution, and the one curtailment is decided at), so the
hourly forecast (MW, labelled by the hour's end) goes onto slots with
`kaze.align.mean_to_slots()`:

- **clearsky** (the default, fixed before anything was scored): each hour's MW
  shared between its two slots in proportion to the area's clear-sky GHI in each
  slot (`kaze.physics.clearsky.area_slots`, weighted like day 18's index). The
  two slots average back to the hour.
- **step**: both slots get the hour's MW.
- **centre**: the hour's MW read as the value at the middle of the hour and
  interpolated to the middle of each slot.
- **label = start** (a deliberate mistake, only to show what one costs): the
  same step, but with the label read as the hour's *start*, so every slot gets
  the hour before it.

The actual per slot is the grid's own: solar generated + solar curtailed, in MW
averaged over the slot (`grid_slots()`). Every method is scored on the same
slots: the (area, day)s where all of them and the actual have all 48 slots.
`data/baselines/SLOTS.md` is the report; numbers also go to `slots.json`.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from kaze import align
from kaze.physics import baseline as bl
from kaze.physics import clearsky as cs

ROOT = Path(__file__).resolve().parents[2]
OUT_MD = ROOT / "data" / "baselines" / "SLOTS.md"
OUT_JSON = ROOT / "data" / "baselines" / "slots.json"
SLOTS = 48
METHODS = ["clearsky", "step", "centre", "label_start"]
LABELS = {"clearsky": "clear-sky split", "step": "step", "centre": "centre interpolation",
          "label_start": "label read as start (wrong)"}


# ------------------------------------------------------------------ the grid side

def grid_slots(grid: pd.DataFrame) -> pd.DataFrame:
    """The store's 30-minute rows → start, area, day, slot, actual_mw (= solar +
    curtailed), solar_mw, curtailed_mw. A slot with no solar value has no actual."""
    cols = ["start", "area", "day", "slot", "actual_mw", "solar_mw", "curtailed_mw"]
    if grid.empty:
        return pd.DataFrame(columns=cols)
    g = grid[["start", "area", "solar_mw", "solar_curtailed_mw"]].copy()
    g["start"] = align.jst(g["start"], "grid starts")
    g["day"] = align.slot_day(g["start"])
    g["slot"] = align.slot_of_day(g["start"])
    g["curtailed_mw"] = g["solar_curtailed_mw"].fillna(0.0)
    g["actual_mw"] = g["solar_mw"] + g["curtailed_mw"]
    return g[cols].sort_values(["area", "start"]).reset_index(drop=True)


# ------------------------------------------------------------------ the shape

def area_shape(days: pd.DataFrame, weights: pd.DataFrame, where: dict | None = None,
               step=cs.STEP) -> pd.DataFrame:
    """The area's clear-sky GHI per slot for every (area, day) in `days`:
    start, area, cs_ghi_wm2. One clear-sky run per area over its days' 48 slots."""
    where = cs.cells() if where is None else where
    parts = []
    for area, g in days[["area", "day"]].drop_duplicates().groupby("area", sort=True):
        d0 = pd.DatetimeIndex(pd.to_datetime(sorted(g["day"]))).tz_localize(align.JST).as_unit("ns")
        starts = (d0.asi8[:, None] + (np.arange(SLOTS) * align.SLOT.value)[None, :]).ravel()
        starts = pd.DatetimeIndex(starts.astype("datetime64[ns]")).tz_localize("UTC").tz_convert(align.JST)
        s = cs.area_slots(starts, str(area), weights, where, step=step)
        parts.append(s[["start", "area", "cs_ghi_wm2"]])
    if not parts:
        return pd.DataFrame(columns=["start", "area", "cs_ghi_wm2"])
    return pd.concat(parts, ignore_index=True)


# ------------------------------------------------------------------ the forecast on slots

def to_slots(hourly: pd.DataFrame, method: str, shape: pd.DataFrame | None = None,
             column: str = "physics") -> pd.DataFrame:
    """An hourly forecast (time = the hour's end, area, `column`) → start, area, day, `column`."""
    h = hourly[["time", "area", column]]
    if method == "label_start":
        h = h.assign(time=pd.DatetimeIndex(h["time"]) + align.HOUR)
        out = align.mean_to_slots(h, [column], "area", method="step")
    else:
        out = align.mean_to_slots(h, [column], "area", method=method, shape=shape)
    out["day"] = align.slot_day(out["start"])
    return out[["start", "area", "day", column]]


def common_slots(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Only the (area, day)s where every column and the actual have all 48 slots."""
    ok = df.dropna(subset=[*columns, "actual_mw"]).groupby(["area", "day"]).size()
    keep = ok[ok == SLOTS].index
    idx = pd.MultiIndex.from_frame(df[["area", "day"]])
    return df[idx.isin(keep)].reset_index(drop=True)


def compare(hourly: pd.DataFrame, slots: pd.DataFrame, shape: pd.DataFrame, column: str = "physics",
            methods: list[str] | None = None) -> pd.DataFrame:
    """Every method's slot forecast next to the actual: start, area, day, actual_mw, <method>…,
    only on the (area, day)s where all have all 48 slots."""
    methods = methods or METHODS
    m = slots[["start", "area", "day", "actual_mw"]]
    for name in methods:
        f = to_slots(hourly, name, shape, column).rename(columns={column: name})
        m = m.merge(f[["start", "area", name]], on=["start", "area"], how="left")
    return common_slots(m, methods)


# ------------------------------------------------------------------ the report

def build_tables(grid: pd.DataFrame, obs: pd.DataFrame, fcst: pd.DataFrame, w: pd.DataFrame,
                 delay: dict[str, float], where: dict | None = None) -> dict:
    """Every number the report shows. `grid` is the store's slot table (`kaze.data.load()`)."""
    from kaze.physics import baseline_report as br
    from kaze.physics import pv
    where = cs.cells() if where is None else where
    hours = bl.grid_hours(grid)
    slots = grid_slots(grid)
    geo: dict = {}
    pf = bl.forecast(br.area_pv(bl.day_ahead(fcst), w, pv.DEFAULT, geo, where), hours, delay=delay)
    po = bl.forecast(br.area_pv(obs, w, pv.DEFAULT, geo, where), hours, delay=delay)
    # the same days for both: those the day-ahead forecast can be scored on
    days = bl.common_days(pf, ["physics"])[["area", "day"]].drop_duplicates()
    shape = area_shape(days, w, where)
    out: dict = {"methods": METHODS, "default": align.DEFAULT_METHOD, "weather": {}}
    scored = slots.merge(days, on=["area", "day"], how="inner")
    cmp = {name: compare(hourly, scored, shape) for name, hourly in (("day-ahead", pf), ("observed", po))}
    # day-ahead and observed on the same (area, day)s too
    keep = None
    for c in cmp.values():
        d = c[["area", "day"]].drop_duplicates()
        keep = d if keep is None else keep.merge(d, on=["area", "day"], how="inner")
    for name, hourly in (("day-ahead", pf), ("observed", po)):
        c = cmp[name].merge(keep, on=["area", "day"], how="inner")
        hc = hourly.merge(keep, on=["area", "day"], how="inner")
        areas = sorted(c["area"].unique())
        t = {}
        for a in [*areas, "all"]:
            d = c if a == "all" else c[c["area"] == a]
            dh = hc if a == "all" else hc[hc["area"] == a]
            t[a] = {"days": int(d[["area", "day"]].drop_duplicates().shape[0]), "slots": int(len(d)),
                    "first": str(d["day"].min()), "last": str(d["day"].max()),
                    "hourly_nmae": bl.score(dh, "physics").nmae,
                    **{m: {"nmae": bl.score(d, m).nmae, "bias": bl.score(d, m).bias} for m in METHODS}}
        out["weather"][name] = t
    out["checks"] = checks(grid, hours, slots, obs, shape)
    out["sunrise"] = sunrise(pf, scored.merge(keep, on=["area", "day"], how="inner"), shape)
    return out


def checks(grid: pd.DataFrame, hours: pd.DataFrame, slots: pd.DataFrame, obs: pd.DataFrame,
           shape: pd.DataFrame) -> dict:
    """Alignment checks on the real files."""
    back = align.slots_to_hours(slots, ["actual_mw"], "area")
    j = back.merge(hours[["time", "area", "actual_mw"]], on=["time", "area"], how="outer",
                   suffixes=("_align", "_grid"), indicator=True)
    both = j[j["_merge"] == "both"]
    end0 = slots[align.slot_of_day(slots["start"]) == SLOTS - 1]
    lab = align.hour_label(end0["start"])
    area = end0["area"].astype(str).to_numpy()
    have = set(zip(obs["area"].astype(str), pd.DatetimeIndex(obs["time"]).asi8)) if len(obs) else set()
    has_weather = np.array([(a, t) in have for a, t in zip(area, lab.asi8)], dtype=bool)
    span = obs.groupby("area")["time"].agg(["min", "max"]) if len(obs) else pd.DataFrame(columns=["min", "max"])
    lo = pd.DatetimeIndex([span["min"].get(a, pd.NaT) for a in area]).tz_convert(align.JST)
    hi = pd.DatetimeIndex([span["max"].get(a, pd.NaT) for a in area]).tz_convert(align.JST)
    inside = np.asarray((lab >= lo) & (lab <= hi), dtype=bool)
    after = np.asarray(lab > hi, dtype=bool)
    # the hour of a slot that ends at 0:00 on a month's last day is in the next month's weather file
    month_end = np.asarray(lab.day == 1, dtype=bool)
    gaps = sorted({f"{a} {d}" for a, d, ok, i in zip(area, align.slot_day(end0["start"]), has_weather, inside)
                   if i and not ok})
    return {"grid_slots": int(len(slots)), "grid_hours": int(len(hours)),
            "round_trip_hours": int(len(both)), "round_trip_only_one_side": int((j["_merge"] != "both").sum()),
            "round_trip_max_abs_mw": float((both["actual_mw_align"] - both["actual_mw_grid"]).abs().max())
            if len(both) else float("nan"),
            "slots_ending_0000": int(len(end0)),
            "slots_ending_0000_inside_weather": int(inside.sum()),
            "slots_ending_0000_inside_with_weather": int((inside & has_weather).sum()),
            "month_end_inside_weather": int((inside & month_end).sum()),
            "month_end_inside_with_weather": int((inside & month_end & has_weather).sum()),
            "slots_ending_0000_after_weather": int(after.sum()),
            "slots_ending_0000_before_weather": int((~inside & ~after).sum()),
            "gaps": gaps[:20],
            "newest_weather_label": str(pd.DatetimeIndex(obs["time"]).max()) if len(obs) else None,
            "shape_slots": int(len(shape))}


SUNRISE_METHODS = ["clearsky", "step", "centre"]


def sunrise(hourly: pd.DataFrame, slots: pd.DataFrame, shape: pd.DataFrame) -> dict:
    """In the first hour of each day with any clear-sky sunshine, the share of the hour's
    energy that falls in its first slot: in the actuals and in each method, pooled over the
    same area-days (those in `slots` where the actual and every method have both slots)."""
    s = shape.merge(slots[["area", "start"]], on=["area", "start"], how="inner")
    s["day"] = align.slot_day(s["start"])
    lit = s[s["cs_ghi_wm2"] > 0].sort_values("start").groupby(["area", "day"]).head(1)
    first, second = align.slot_starts(align.hour_label(lit["start"]))
    i1 = pd.MultiIndex.from_arrays([lit["area"].to_numpy(), first])
    i2 = pd.MultiIndex.from_arrays([lit["area"].to_numpy(), second])
    a = slots.set_index(["area", "start"])["actual_mw"]
    pairs = {"actual": (a.reindex(i1).to_numpy(dtype=float), a.reindex(i2).to_numpy(dtype=float))}
    for m in SUNRISE_METHODS:
        f = to_slots(hourly, m, shape).set_index(["area", "start"])["physics"]
        pairs[m] = (f.reindex(i1).to_numpy(dtype=float), f.reindex(i2).to_numpy(dtype=float))
    ok = np.ones(len(lit), dtype=bool)
    for f1, f2 in pairs.values():
        ok &= np.isfinite(f1) & np.isfinite(f2) & ((f1 + f2) > 0)
    return {m: {"hours": int(ok.sum()),
                "first_share": float(f1[ok].sum() / (f1[ok] + f2[ok]).sum()) if ok.any() else float("nan")}
            for m, (f1, f2) in pairs.items()}


def _pct(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:.1f}%"


def _signed(x) -> str:
    return "–" if x is None or not np.isfinite(x) else f"{100 * x:+.1f}%"


def render(t: dict) -> str:
    from kaze.physics.baseline_report import _name
    L = ["# the physics baseline on 30-minute slots", "",
         "_generated by `python -m kaze.physics --slots data/baselines/SLOTS.md` from the committed grid, "
         "weather and capacity files; don't edit by hand. full numbers in `data/baselines/slots.json`. "
         "the alignment rules: `kaze/align.py`; the forecast itself: `data/baselines/PHYSICS.md`._", "",
         "the weather is hourly and labelled by the hour's **end** (radiation is the mean over the hour before "
         "the label); the grid is per 30-minute slot, labelled by the slot's **start**. so the hour labelled "
         "13:00 holds the slots 12:00 and 12:30, and the slot 23:30–24:00 sits in the hour labelled 00:00 the "
         "next day. the hourly physics forecast (MW) goes onto slots in four ways, scored on the same slots:", "",
         "- **clear-sky split** (the default, chosen before scoring): the hour's MW shared between its two "
         "slots in proportion to the area's clear-sky sunshine in each; the two slots average back to the hour.",
         "- **step**: both slots get the hour's MW.",
         "- **centre interpolation**: the hour's MW read as the value at the middle of the hour, interpolated "
         "to the middle of each slot.",
         "- **label read as start** (wrong on purpose): the step, with the label taken as the start of the hour. "
         "it shows what a one-hour slip costs.", "",
         "**actual** = solar generated + solar curtailed per slot. **nMAE** = Σ|forecast − actual| ÷ Σ actual "
         "over every slot (night included); **hourly** = the same forecast scored by hour on the same days, as in "
         "PHYSICS.md. splitting an hour can't fix a wrong hour, so the hourly score is about the best a split can do.", "",
         "**the days:** both tables use the same (area, day)s: those where the actual, the day-ahead and the "
         "observed forecast have all 48 slots in every method (centre and the wrong label also need the hour "
         "after or before the day). that is more days than PHYSICS.md's main table, which also needs the two "
         "naive forecasts, so the hourly column differs a little from it.", ""]
    for name, title in (("day-ahead", "day-ahead (JMA MSM as known at 18:00 the day before)"),
                        ("observed", "observed weather (ERA5, not a forecast: what a perfect weather "
                                     "forecast would leave)")):
        r = t["weather"][name]
        areas = [a for a in r if a != "all"]
        L += [f"## {title}", "",
              "| area | days | first → last | hourly | **" + LABELS["clearsky"] + "** | step | centre "
              "| label = start | bias (clear-sky) |", "|---|---:|---|---:|---:|---:|---:|---:|---:|"]
        for a in [*areas, "all"]:
            x = r[a]
            lab = "**all nine**" if a == "all" else f"{a} {_name(a)}"
            L.append(f"| {lab} | {x['days']:,} | {x['first']} → {x['last']} | {_pct(x['hourly_nmae'])} | **{_pct(x['clearsky']['nmae'])}** "
                     f"| {_pct(x['step']['nmae'])} | {_pct(x['centre']['nmae'])} "
                     f"| {_pct(x['label_start']['nmae'])} | {_signed(x['clearsky']['bias'])} |")
        L.append("")
    s = t["sunrise"]
    L += ["## the sunrise hour", "",
          "the first hour of each day with any clear-sky sunshine: how much of that hour's energy falls in its "
          "**first** half hour, in the grid's actuals and in each method (day-ahead, pooled over the same "
          "area-days; the wrong label isn't shown, it puts the hour before sunrise here).", "",
          "| | hours | first slot's share |", "|---|---:|---:|"]
    for m in ["actual", *SUNRISE_METHODS]:
        lab = "actual" if m == "actual" else LABELS[m]
        L.append(f"| {lab} | {s[m]['hours']:,} | {_pct(s[m]['first_share'])} |")
    c = t["checks"]
    L += ["", "## checks on the real files", "",
          f"- grid slots → hours with `align.slots_to_hours()` against day 20's `grid_hours()`: "
          f"{c['round_trip_hours']:,} hours on both sides, {c['round_trip_only_one_side']:,} on one side only, "
          f"largest difference {c['round_trip_max_abs_mw']:.2g} MW.",
          f"- slots that end at 0:00 (start 23:30): {c['slots_ending_0000']:,}. "
          f"{c['slots_ending_0000_inside_weather']:,} of them fall inside their area's observed weather, and "
          f"{c['slots_ending_0000_inside_with_weather']:,} of those found their hour (labelled 00:00 the next "
          f"day). {c['month_end_inside_weather']:,} are on a month's last day, so their hour is in the **next** "
          f"month's raw file: {c['month_end_inside_with_weather']:,} found it. "
          f"{c['slots_ending_0000_after_weather']:,} are newer than the newest weather (label "
          f"{c['newest_weather_label']}: the grid runs ahead of ERA5) and "
          f"{c['slots_ending_0000_before_weather']:,} older than their area's first weather month; those have no "
          "weather and get no forecast."
          + (f" inside the weather but without it: {', '.join(c['gaps'])}." if c["gaps"] else ""),
          f"- clear-sky shape computed for {c['shape_slots']:,} area-slots (5-minute samples, day 19).", "",
          "## limits", "",
          "- the split uses the clear-sky GHI on flat ground, while the model's panels are tilted 20° south; "
          "near sunrise and sunset a tilted panel's shape is a little different.",
          "- splitting can only move energy inside an hour. a cloud that arrives at 12:40 is still smeared over "
          "12:00–13:00, because the weather says nothing finer.",
          "- one shape per area (its points weighted like day 18's index), not per point.", ""]
    return "\n".join(L)


def write_report(md: Path = OUT_MD, js: Path = OUT_JSON) -> str:
    from kaze.data import load
    from kaze.weather import forecast as fc
    from kaze.weather import index as wi
    from kaze.weather import parse as wpp
    t = build_tables(load(), wpp.load_observed(), fc.load_forecast(), wi.load_weights(), bl.delays())
    text = render(t)
    md, js = Path(md), Path(js)
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(text, encoding="utf-8")
    js.write_text(json.dumps(t, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return text


__all__ = ["SUNRISE_METHODS", "grid_slots", "area_shape", "to_slots", "common_slots", "compare", "build_tables", "checks", "sunrise",
           "render", "write_report"]
