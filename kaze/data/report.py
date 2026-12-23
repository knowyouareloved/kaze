"""`data/STORE.md`: what's in the store, how big it is, how long things take.

    python -m kaze.data --report data/STORE.md

Everything is measured on a fresh store in a temporary folder, so the real
store isn't touched. Timings are the median of three runs on whatever machine
runs the command; they move from run to run and machine to machine, so the
file says where they were taken. Sizes and row counts don't move.
"""
from __future__ import annotations

import json
import os
import platform
import statistics
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

import duckdb
import pandas as pd
import pyarrow as pa

from kaze.data import contract
from kaze.data import sql as dsql
from kaze.data import store as ds
from kaze.grid import curtailment as gc
from kaze.grid import parse as gp

LEDGER = ds.ROOT / "data" / "grid" / "curtailment.json"


T = TypeVar("T")


def _median(fn: Callable[[], T], n: int = 3) -> tuple[float, T]:
    times = []
    for _ in range(n):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return statistics.median(times), out


def _check_ledger(q: pd.DataFrame, ledger_path: Path = LEDGER) -> dict:
    """SQL ledger (area × fiscal year) vs the committed day 07 ledger."""
    if not ledger_path.exists():
        return {"compared": 0}
    led = json.loads(ledger_path.read_text(encoding="utf-8"))
    n, worst_mwh, worst_rate, day_mismatch = 0, 0.0, 0.0, 0
    for r in q.to_dict("records"):
        rows = [x for x in led["areas"].get(r["area"], {}).get("by_fiscal_year", [])
                if x["fiscal_year"] == r["period"]]
        if not rows:
            continue
        j = rows[0]
        n += 1
        for f in ("solar_mwh", "solar_curtailed_mwh", "wind_mwh", "wind_curtailed_mwh"):
            worst_mwh = max(worst_mwh, abs(round(r[f]) - j[f]))
        for f in ("solar_rate", "wind_rate", "vre_rate"):
            if j[f] is not None:
                worst_rate = max(worst_rate, abs(r[f] - j[f]))
        day_mismatch += sum(r[f] != j[f] for f in ("days", "curtailed_days", "material_days", "curtailed_hours"))
    total = sum(len(b["by_fiscal_year"]) for b in led["areas"].values())
    return {"compared": n, "in_ledger": total, "max_mwh_diff": worst_mwh,
            "max_rate_diff": worst_rate, "count_mismatches": day_mismatch}


def measure(raw: Path = ds.RAW) -> dict:
    raw = Path(raw)
    area_dirs = [p for p in sorted(raw.iterdir()) if p.is_dir() and any(p.glob("eria_jukyu_*.csv"))]
    with tempfile.TemporaryDirectory() as tmp:
        stores = iter(Path(tmp) / f"s{i}" for i in range(10))
        cold, res = _median(lambda: ds.build(raw, next(stores)))
        store = Path(tmp) / "s2"  # the last cold build
        warm, warm_res = _median(lambda: ds.build(raw, store))
        newest = sorted(ds.load_state(store)["partitions"])[-1]

        def one_month():
            (store / newest / ds.PART).unlink()
            return ds.build(raw, store)

        one, one_res = _median(one_month)
        csv_all, _ = _median(lambda: [gp.parse_dir(d) for d in area_dirs])
        # timed without the day 09 contract, which gets its own row below
        load_all, df_all = _median(lambda: ds.load(store=store, raw=raw, refresh=False, check=False))
        load_one, df_one = _median(lambda: ds.load("09", store=store, raw=raw, refresh=False, check=False))
        load_month, df_month = _median(lambda: ds.load("09", "2026-05-01", "2026-06-01",
                                                       store=store, raw=raw, refresh=False, check=False))
        contract_all, crep = _median(lambda: contract.check(df_all))
        sql_fy, q = _median(lambda: dsql.ledger("fiscal_year", store=store, raw=raw, refresh=False))
        pandas_fy, _ = _median(lambda: [gc.ledger(g) for _, g in df_all.groupby("area")])
        stats = ds.stats(store)
        check = _check_ledger(q)
    return {
        "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} cpus, "
                   f"python {platform.python_version()}, pandas {pd.__version__}, "
                   f"duckdb {duckdb.__version__}, pyarrow {pa.__version__}",
        "stats": stats,
        "not_read": res.not_read,
        "errors": res.errors,
        "partitions": len(res.written),
        "rows_all": len(df_all), "rows_one": len(df_one), "rows_month": len(df_month),
        "timings": [
            ("cold build: parse every raw csv, write every partition", cold, f"{len(res.written)} written"),
            ("refresh, nothing changed (read manifests, compare checksums)", warm,
             f"{len(warm_res.written)} written, {len(warm_res.unchanged)} unchanged"),
            ("refresh, one month changed (one partition deleted, then refreshed)", one,
             f"{len(one_res.written)} written: {', '.join(one_res.written)}"),
            ("day 06/07 way: parse every raw csv with pandas, no store", csv_all, f"{len(area_dirs)} areas"),
            ("`load()` all areas from the store (contract off)", load_all, f"{len(df_all):,} rows"),
            ("`load(\"09\")` one area (contract off)", load_one, f"{len(df_one):,} rows"),
            ("`load(\"09\", \"2026-05-01\", \"2026-06-01\")` one month (contract off)", load_month,
             f"{len(df_month):,} rows"),
            ("data contract on every loaded row (day 09; `load()` runs it by default)", contract_all,
             f"{len(crep.errors)} rules broken, {len(crep.warnings)} warnings"),
            ("ledger by area × fiscal year, one DuckDB query", sql_fy, f"{len(q)} rows"),
            ("ledger by area × fiscal year, pandas on the loaded table", pandas_fy,
             "day 07's code; also builds by-month, by-hour and peak times, so not like for like"),
        ],
        "check": check,
    }


def report_md(m: dict) -> str:
    mb = lambda b: f"{b / 1e6:.2f}"  # noqa: E731
    L = ["# the grid store", "",
         "_generated by `python -m kaze.data --report data/STORE.md`; "
         "rerun it rather than editing by hand._", "",
         "Every area's tidy half-hour table as Parquet (zstd), one file per raw monthly CSV, "
         "partitioned `data/grid/store/area=NN/year=YYYY/month=MM/part-0.parquet`, queried "
         "through DuckDB. The store is rebuilt from `data/grid/raw/` and is not in git; "
         "see `kaze/data/store.py` for the rules.", "",
         "## what's in it", "",
         "| area | months | first | last | rows | parquet MB | raw csv MB |",
         "|---|---:|---|---|---:|---:|---:|"]
    tot = {"partitions": 0, "rows": 0, "parquet_bytes": 0, "raw_bytes": 0}
    for a in m["stats"]:
        L.append(f"| {a['area']} | {a['partitions']} | {a['first']} | {a['last']} | {a['rows']:,} "
                 f"| {mb(a['parquet_bytes'])} | {mb(a['raw_bytes'])} |")
        for k in tot:
            tot[k] += a[k]
    L.append(f"| **all** | **{tot['partitions']}** | | | **{tot['rows']:,}** | **{mb(tot['parquet_bytes'])}** "
             f"| **{mb(tot['raw_bytes'])}** |")
    if tot["raw_bytes"]:
        L += ["", f"Parquet is {tot['parquet_bytes'] / tot['raw_bytes']:.0%} of the raw CSV size."]
    if m["not_read"]:
        L += ["", "Not read (not a monthly CSV; history backfill is day 14): "
              + ", ".join(f"`{x}`" for x in m["not_read"]) + "."]
    if m["errors"]:
        L += ["", "Failed to parse:"] + [f"- `{k}`: {v}" for k, v in sorted(m["errors"].items())]
    L += ["", "## how long things take", "",
          f"Measured {m['measured_at']} on {m['machine']}. Median of three runs; "
          "timings move between runs and machines, sizes don't.", "",
          "| what | seconds | result |", "|---|---:|---|"]
    for what, sec, note in m["timings"]:
        L.append(f"| {what} | {sec:.3f} | {note} |")
    c = m["check"]
    if c.get("compared"):
        L += ["", "## check: the SQL ledger vs day 07's ledger", "",
              f"`kaze.data.sql.LEDGER_SQL` (one query, all areas) against `data/grid/curtailment.json` "
              f"(pandas, area by area): {c['compared']} of {c['in_ledger']} area × fiscal-year rows compared, "
              f"largest energy difference {c['max_mwh_diff']:g} MWh after rounding, largest rate difference "
              f"{c['max_rate_diff']:.1e} (the JSON rounds rates to 5 places), "
              f"{c['count_mismatches']} mismatched day or hour counts."]
    return "\n".join(L) + "\n"


def write_report(raw: Path = ds.RAW, store: Path | None = None, out: Path = ds.ROOT / "data" / "STORE.md") -> str:
    """Measure on a temporary store, write the markdown, and also refresh the
    real store so it's ready to use. Returns a one-line summary."""
    m = measure(raw)
    Path(out).write_text(report_md(m), encoding="utf-8")
    ds.build(raw, store)
    return f"wrote {out}: {sum(a['rows'] for a in m['stats']):,} rows in {m['partitions']} partitions"
