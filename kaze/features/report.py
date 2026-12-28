"""`data/features/FEATURES.md`: the feature table on the committed data, how long
it takes to build, and two checks of the SQL against the pandas code it replaces.

    python -m kaze.features --report data/features/FEATURES.md

Everything is built in temporary cache folders, so the real cache isn't
touched. Timings are the median of three runs on the machine that runs the
command (the file says which); sizes, row counts and the checks don't move.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from kaze.data import store as ds
from kaze.features import pipeline as fp
from kaze.features import sql as fs
from kaze.physics import baseline as bl
from kaze.weather import forecast as fc

OUT_MD = fp.ROOT / "data" / "features" / "FEATURES.md"
OUT_JSON = fp.ROOT / "data" / "features" / "features.json"
AREA_NAMES = {"01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
              "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa"}

MEANING = {
    "slot": "half hour of the day, 0 = 00:00–00:30 … 47 = 23:30–24:00 (JST)",
    "dow": "day of the week, 0 = Monday", "weekend": "Saturday or Sunday", "holiday": "national holiday (Cabinet Office list)",
    "new_year": "29 Dec – 3 Jan", "day_off": "weekend, holiday or new year", "golden_week": "golden week",
    "obon": "13–16 Aug", "bridge": "a working day between two days off", "prev_day_off": "the day before is off",
    "next_day_off": "the day after is off", "days_off_run": "length of the run of days off it is in (0 = working day)",
    "school_break": "share of the area's documented school break (day 11)", "month": "month 1–12",
    "day_of_year": "1–366",
    "lag_potential_mw": "solar generated + curtailed in this slot on the newest known day",
    "mean7_potential_mw": "… its mean over the 7 days ending on the newest known day (days with data)",
    "max7_potential_mw": "… its max over those 7 days",
    "lag_curtailed_mw": "solar curtailed in this slot on the newest known day",
    "mean7_curtailed_mw": "… its mean over 7 days",
    "lag_demand_mw": "area demand in this slot on the newest known day", "mean7_demand_mw": "… its mean over 7 days",
    "lag_day_slots": "slots the newest known day has (48 = complete)",
    "lag_potential_mwh": "potential solar energy on the newest known day (only if complete)",
    "lag_curtailed_mwh": "solar curtailed energy on the newest known day",
    "lag_curtailed_slots": "slots curtailed on the newest known day",
    "known_days_7d": "days with data in the 7 ending on the newest known day",
    "curtailed_mwh_7d": "solar curtailed energy over those 7 days",
    "curtailed_days_7d": "days with ≥ 20 MWh curtailed (day 07's threshold) in those 7",
    "curtailed_days_28d": "… in the 28 ending on the newest known day",
    "days_since_curtailed": "days from the last ≥ 20 MWh day to the newest known day (none yet: empty)",
    "wx_ghi_wm2": "forecast global irradiance for the slot's hour, capacity-weighted, known at the issue time",
    "wx_dni_wm2": "… direct normal", "wx_dhi_wm2": "… diffuse", "wx_temp_c": "… temperature at 2 m",
    "wx_cloud_pct": "… cloud cover", "wx_lead_days": "the oldest lead used for the hour (1 or 2 days)",
    "wx_points": "weather points with a value", "wx_coverage": "their share of the area's weight",
    "wx_day_ghi_wm2": "forecast GHI averaged over the target day's 24 hours (only if all 24)",
    "wx_day_cloud_pct": "… cloud cover", "wx_day_hours": "hours of the target day with a forecast",
}


def _median(fn, n: int = 3):
    times, out = [], None
    for _ in range(n):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return statistics.median(times), out


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------ checks against pandas

def check_weather(f: pd.DataFrame, fcst: pd.DataFrame, weights: pd.DataFrame) -> dict:
    """The SQL's weather columns against `area_index(day_ahead(...))`, the pandas path
    days 16, 18 and 20 use, put on slots by the same hour label."""
    from kaze.weather import index as wi
    ref = wi.area_index(bl.day_ahead(fcst), weights)
    ref["label"] = pd.DatetimeIndex(ref["time"]).tz_convert(fc.JST).tz_localize(None)
    ref = ref.rename(columns={c: f"ref_{c}" for c in ("ghi_wm2", "dni_wm2", "dhi_wm2", "temp_c", "cloud_pct")})
    x = f[["area", "start", "wx_ghi_wm2", "wx_dni_wm2", "wx_dhi_wm2", "wx_temp_c", "wx_cloud_pct"]].copy()
    x["label"] = pd.to_datetime(x["start"]).dt.floor("h") + pd.Timedelta(hours=1)
    m = x.merge(ref[["area", "label", *[c for c in ref.columns if c.startswith("ref_")]]],
                on=["area", "label"], how="left")
    out = {"slots": int(len(m)), "max_abs_diff": 0.0, "one_side_missing": 0}
    for c in ("ghi_wm2", "dni_wm2", "dhi_wm2", "temp_c", "cloud_pct"):
        a, b = m[f"wx_{c}"], m[f"ref_{c}"]
        out["one_side_missing"] += int((a.isna() != b.isna()).sum())
        both = a.notna() & b.notna()
        if both.any():
            out["max_abs_diff"] = max(out["max_abs_diff"], float((a[both] - b[both]).abs().max()))
    out["slots_with_weather"] = int(m["wx_ghi_wm2"].notna().sum())
    return out


def check_grid(f: pd.DataFrame, grid: pd.DataFrame, delay: dict[str, float]) -> dict:
    """The SQL's per-slot history against pandas: a merge for the newest known day,
    a 7-day rolling mean by date, and `last_known_day` for the cut-off."""
    g = grid[["area", "date", "slot", "solar_mw", "solar_curtailed_mw"]].copy()
    g["date"] = pd.to_datetime(g["date"])
    g["potential"] = g["solar_mw"] + g["solar_curtailed_mw"].fillna(0.0)
    g = g.sort_values(["area", "slot", "date"])
    g["mean7"] = (g.set_index("date").groupby(["area", "slot"])["potential"]
                  .rolling("7D").mean().reset_index(level=[0, 1], drop=True).to_numpy())
    x = f[["area", "date", "slot", "known_through", "lag_potential_mw", "mean7_potential_mw"]].copy()
    x["known_through"] = pd.to_datetime(x["known_through"])
    m = x.merge(g[["area", "date", "slot", "potential", "mean7"]].rename(columns={"date": "known_through"}),
                on=["area", "known_through", "slot"], how="left")
    out = {"slots": int(len(m)), "one_side_missing": 0, "max_abs_diff_mw": 0.0}
    for a, b in (("lag_potential_mw", "potential"), ("mean7_potential_mw", "mean7")):
        out["one_side_missing"] += int((m[a].isna() != m[b].isna()).sum())
        both = m[a].notna() & m[b].notna()
        if both.any():
            out["max_abs_diff_mw"] = max(out["max_abs_diff_mw"], float((m[a][both] - m[b][both]).abs().max()))
    days = f[["area", "date", "known_through"]].drop_duplicates()
    want = [bl.last_known_day(d, delay.get(a, 0.0)) for a, d in zip(days["area"], days["date"])]
    out["cutoff_days"] = int(len(days))
    out["cutoff_mismatch"] = int(sum(pd.Timestamp(w) != pd.Timestamp(k) for w, k in zip(want, days["known_through"])))
    return out


# ------------------------------------------------------------------ the tables

def build_tables(raw: Path = ds.RAW, weather_raw: Path = fc.RAW, n: int = 3) -> dict:
    from kaze.weather import index as wi
    store = ds.store_for(raw)
    ds.build(raw, store)
    weights = wi.load_weights()
    delay = bl.delays()
    out: dict = {
        "measured": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} cpus, "
                   f"python {platform.python_version()}, " + ", ".join(f"{k} {v}" for k, v in fp.versions().items()
                                                                     if k != "kaze"),
        "threads": fp.THREADS,
    }
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # the weather input from the raw json, cold each time
        def wx_cold():
            c = tmp / f"wx-{time.perf_counter_ns()}"
            return fp.forecast_parquet(weather_raw, c)
        t_wx, wx_path = _median(wx_cold, n)
        cache = tmp / "cache"
        t_cold, b = _median(lambda: fp.build(raw=raw, store=store, refresh=False, forecast=wx_path,
                                             weights=weights, delay=delay, cache=cache, use_cache=False), n)
        t_hit, hit = _median(lambda: fp.build(raw=raw, store=store, refresh=False, forecast=wx_path,
                                              weights=weights, delay=delay, cache=cache), n)
        # same inputs, a second empty cache: the same bytes?
        b2 = fp.build(raw=raw, store=store, refresh=False, forecast=wx_path, weights=weights, delay=delay,
                      cache=tmp / "cache2")
        t_one, one = _median(lambda: fp.build("09", "2026-05-01", "2026-06-01", raw=raw, store=store,
                                              refresh=False, forecast=wx_path, weights=weights, delay=delay,
                                              cache=tmp / "cache3", use_cache=False), n)
        # what one thread buys: the same build on every cpu, three times
        many = max(2, os.cpu_count() or 2)
        old = fp.THREADS
        fp.THREADS = many
        try:
            hashes, times, many_paths = set(), [], []
            for i in range(n):
                t = time.perf_counter()
                bm = fp.build(raw=raw, store=store, refresh=False, forecast=wx_path, weights=weights,
                              delay=delay, cache=tmp / f"many{i}", use_cache=False)
                times.append(time.perf_counter() - t)
                hashes.add(_sha(bm.path))
                many_paths.append(bm.path)
        finally:
            fp.THREADS = old
        f = fp.read(b)
        cols, rel = set(), 0.0
        for p in many_paths:
            g = fp.read(p)
            for c in f.columns:
                if f[c].dtype.kind != "f":
                    if not f[c].equals(g[c]):
                        cols.add(c)
                    continue
                differ = (f[c] != g[c]) & ~(f[c].isna() & g[c].isna())
                if differ.any():
                    cols.add(c)
                    rel = max(rel, float(((f[c] - g[c]).abs() / f[c].abs())[differ].max()))
        out["size"] = {"rows": b.rows, "columns": len(fs.COLUMNS), "features": len(fs.FEATURES),
                       "areas": list(b.areas), "first": b.start, "last": str(pd.Timestamp(b.end).date() - pd.Timedelta(days=1)),
                       "parquet_mb": round(b.path.stat().st_size / 1e6, 2),
                       "weather_parquet_mb": round(Path(wx_path).stat().st_size / 1e6, 2),
                       "grid_rows_read": int(ds.query("SELECT count(*) AS n FROM grid", store=store)["n"].iloc[0])}
        out["timings"] = {"weather_parquet_from_raw": round(t_wx, 3), "features_all_cold": round(t_cold, 3),
                          "features_all_cache_hit": round(t_hit, 3), "features_one_area_month_cold": round(t_one, 3),
                          "features_all_cold_many_threads": round(statistics.median(times), 3)}
        out["one_area_month_rows"] = one.rows
        out["same_bytes"] = {"two_empty_caches": _sha(b.path) == _sha(b2.path), "hit_is_hit": bool(hit.hit),
                             "threads_1_sha256": _sha(b.path)[:16],
                             "many_threads": many, "many_threads_distinct_files": len(hashes),
                             "many_threads_columns": sorted(cols), "many_threads_max_rel_diff": rel}
        # missing share per feature, per area
        miss = {}
        for a, d in f.groupby("area"):
            miss[a] = {c: round(float(d[c].isna().mean()), 4) for c in fs.FEATURES}
        miss["all"] = {c: round(float(f[c].isna().mean()), 4) for c in fs.FEATURES}
        out["missing"] = miss
        out["lags"] = {a: fp.lag_days(a, float(delay.get(a, 0.0))) for a in b.areas}
        out["weather_span"] = [str(f.loc[f["wx_ghi_wm2"].notna(), "date"].min()),
                               str(f.loc[f["wx_ghi_wm2"].notna(), "date"].max())]
        grid = ds.load(raw=raw, store=store, refresh=False)
        out["check_grid"] = check_grid(f, grid, delay)
        out["check_weather"] = check_weather(f, fc.load_forecast(raw=weather_raw), weights)
    return out


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def render(t: dict) -> str:
    s, tm, sb = t["size"], t["timings"], t["same_bytes"]
    L = ["# the feature table", "",
         "_generated by `python -m kaze.features --report data/features/FEATURES.md`; rerun it rather than editing by hand._",
         "",
         "One row per area × day × half hour: what a day-ahead forecast issued at 18:00 JST the evening before could "
         "know, plus what then happened (`target_*`, labels, never features). Built by one DuckDB query "
         "(`kaze/features/sql.py`) over the grid store's Parquet partitions and the archived weather forecasts as "
         "Parquet, cached by the sha256 of every input (`kaze/features/pipeline.py`). The cache is not in git.",
         "",
         "    from kaze.features import features, FEATURES",
         "    f = features(\"09\", \"2026-05-01\", \"2026-06-01\")",
         "",
         "## size", "",
         f"- {s['rows']:,} rows: {len(s['areas'])} areas × the days {s['first']} → {s['last']} × 48 slots; "
         f"{s['columns']} columns, {s['features']} of them features.",
         f"- built from {s['grid_rows_read']:,} grid rows and a {s['weather_parquet_mb']} MB weather file; the "
         f"table is {s['parquet_mb']} MB of Parquet (zstd).",
         f"- forecast weather covers {t['weather_span'][0]} → {t['weather_span'][1]} (the archive committed so far); "
         "outside it the `wx_` columns are empty, not filled.",
         "",
         "## how long it takes", "",
         f"Measured {t['measured']} on {t['machine']}. DuckDB on {t['threads']} thread. Median of three runs; "
         "timings move between runs and machines, sizes don't.", "",
         "| what | seconds |", "|---|---:|",
         f"| weather: read every raw forecast json (tested parser) into one Parquet file | {tm['weather_parquet_from_raw']:.2f} |",
         f"| **features, all areas × all days, nothing cached** (hash inputs, run the query, write) | **{tm['features_all_cold']:.2f}** |",
         f"| features, all areas × all days, cache hit (hash inputs, find the file) | {tm['features_all_cache_hit']:.2f} |",
         f"| features, Kyushu, May 2026 ({t['one_area_month_rows']:,} rows), nothing cached | {tm['features_one_area_month_cold']:.2f} |",
         f"| features, all areas × all days, on {sb['many_threads']} threads | {tm['features_all_cold_many_threads']:.2f} |",
         "",
         "The weather json is read once per change of the raw files; after that a full rebuild is the query alone.",
         "",
         "## same inputs, same bytes", "",
         f"- built twice into two empty caches: {'the same file, byte for byte' if sb['two_empty_caches'] else 'DIFFERENT files'} "
         f"(sha256 `{sb['threads_1_sha256']}…`); the second call with a warm cache was a "
         f"{'hit' if sb['hit_is_hit'] else 'miss'}.",
         f"- the same build on {sb['many_threads']} threads, three times: {sb['many_threads_distinct_files']} different "
         f"file(s); against the one-thread file they differ in {len(sb['many_threads_columns'])} column(s) "
         f"({', '.join(f'`{c}`' for c in sb['many_threads_columns']) or 'none'}), by at most "
         f"{sb['many_threads_max_rel_diff']:.0e} relative. With more than one thread DuckDB can add the floats of a "
         "sum in another order, so an average comes out apart in its last digits. That is why the build runs on one "
         "thread: a cache keyed by inputs is only honest if equal inputs give equal bytes.",
         "",
         "## what a row may know", "",
         "- grid history only up to `known_through`, the newest day that is settled by the issue time (D+2 rule) and "
         "already published (each area's longest delay, `data/grid/revisions.json`). Days back from the target day:",
         "",
         "| area | lag (days) |", "|---|---:|",
         *[f"| {a} {AREA_NAMES.get(a, '')} | {n} |" for a, n in t["lags"].items()],
         "",
         "- weather only forecast values available by the issue time, freshest lead per point and hour, weighted "
         "over the area's points (a value only if every weighted point has one); each slot gets the hour it lies in "
         "(`kaze.align`: floor(start) + 1 h).",
         "- a missing day or hour stays missing. Nothing is filled.",
         "",
         "## checks: the SQL against the pandas code", "",
         f"- weather: {t['check_weather']['slots']:,} slots against `area_index(day_ahead(...))` (days 16, 18, 20): "
         f"largest difference {t['check_weather']['max_abs_diff']:.1e}, {t['check_weather']['one_side_missing']} "
         f"values missing on one side only; {t['check_weather']['slots_with_weather']:,} slots have weather.",
         f"- grid: `lag_potential_mw` and `mean7_potential_mw` on {t['check_grid']['slots']:,} slots against a pandas "
         f"merge and a 7-day rolling mean: largest difference {t['check_grid']['max_abs_diff_mw']:.1e} MW, "
         f"{t['check_grid']['one_side_missing']} missing on one side only; `known_through` against "
         f"`last_known_day()` on {t['check_grid']['cutoff_days']:,} area-days: {t['check_grid']['cutoff_mismatch']} mismatches.",
         "",
         "## the columns", "",
         "Missing share over all rows, and the area with the most missing.", "",
         "| column | meaning | missing | most missing |", "|---|---|---:|---|",
    ]
    miss = t["missing"]
    for c in fs.FEATURES:
        worst = max((a for a in miss if a != "all"), key=lambda a: miss[a][c])
        w = f"{worst} ({_pct(miss[worst][c])})" if miss[worst][c] > 0 else ""
        L.append(f"| `{c}` | {MEANING.get(c, '')} | {_pct(miss['all'][c])} | {w} |")
    L += ["", "Targets (labels, not features): `target_potential_mw` (solar generated + curtailed), "
          "`target_solar_mw`, `target_solar_curtailed_mw`, `target_final` (the operator's figure is final).",
          "", "Not in the table yet: the physics forecast and clear-sky values per slot (pvlib, day 19–21) and the older "
          "hourly history (day 14); the model days add what they need.", ""]
    return "\n".join(L)


def write_report(md: Path = OUT_MD, js: Path = OUT_JSON) -> str:
    t = build_tables()
    text = render(t)
    md, js = Path(md), Path(js)
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(text, encoding="utf-8")
    js.write_text(json.dumps(t, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return text


__all__ = ["check_weather", "check_grid", "build_tables", "render", "write_report"]
