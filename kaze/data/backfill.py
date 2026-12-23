"""What history the store holds, per area and year, and what it doesn't
(roadmap day 14, history backfill) -> `data/grid/BACKFILL.md`.

Everything here is read from the store (`_state.json` and the Parquet files,
through DuckDB) and from `data/grid/sources.json`; there is no timestamp in
the report, so it only changes when the data or the sources do.

    python -m kaze.data --backfill-report data/grid/BACKFILL.md
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb

from kaze.data import store as ds

SOURCES = ds.ROOT / "data" / "grid" / "sources.json"
NAMES = {"01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
         "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa"}


def _rows_by_year(base: Path) -> dict[tuple[str, int], int]:
    """(area, year) -> rows, from the partition files under `base`."""
    if not any(base.glob(f"area=*/year=*/month=*/{ds.PART}")):
        return {}
    glob = str(base / "area=*" / "year=*" / "month=*" / ds.PART).replace("'", "''")
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT area, year, count(*) FROM read_parquet('{glob}', hive_partitioning = true, "
            f"hive_types = {ds.HIVE_TYPES}) GROUP BY area, year ORDER BY area, year").fetchall()
    finally:
        con.close()
    return {(str(a), int(y)): int(n) for a, y, n in rows}


def _span(base: Path, area: str) -> tuple[str, str] | None:
    """First and last month ("YYYY-MM") with a partition for `area` under `base`."""
    months = sorted((int(p.parent.parent.name[5:]), int(p.parent.name[6:]))
                    for p in base.glob(f"area={area}/year=*/month=*/{ds.PART}"))
    if not months:
        return None
    return f"{months[0][0]}-{months[0][1]:02d}", f"{months[-1][0]}-{months[-1][1]:02d}"


def missing_months(store: Path, area: str) -> list[str]:
    """Months ("YYYY-MM") with neither half-hour nor hourly rows, between the first and the last that have some."""
    have = set()
    for base in (store, store / ds.HOURLY):
        have |= {int(p.parent.parent.name[5:]) * 12 + int(p.parent.name[6:]) - 1
                 for p in base.glob(f"area={area}/year=*/month=*/{ds.PART}")}
    if not have:
        return []
    return [f"{m // 12}-{m % 12 + 1:02d}" for m in range(min(have), max(have)) if m not in have]


def collect(raw: Path = ds.RAW, store: Path | None = None, sources: Path = SOURCES) -> dict:
    raw = Path(raw)
    store = Path(store) if store is not None else ds.store_for(raw)
    state = ds.load_state(store)
    half = _rows_by_year(store)
    hourly = _rows_by_year(store / ds.HOURLY)
    src = json.loads(Path(sources).read_text(encoding="utf-8"))["areas"] if Path(sources).exists() else {}
    zipped = {k: p["source_file"] for k, p in state.get("partitions", {}).items() if ".zip:" in p["source_file"]}
    areas = sorted(set(NAMES) | {a for a, _ in half} | {a for a, _ in hourly})
    from kaze.grid import legacy
    per_area = []
    for a in areas:
        h = src.get(a, {}).get("history", {})
        hs, hh = _span(store, a), _span(store / ds.HOURLY, a)
        per_area.append({
            "area": a, "name": NAMES.get(a, a),
            "half_hour": f"{hs[0]} → {hs[1]}" if hs else "none",
            "hourly": f"{hh[0]} → {hh[1]}" if hh else "none",
            "from_zips": sum(1 for k in zipped if k.startswith(f"area={a}/")),
            "history_status": h.get("status", "unknown"),
            "history_what": h.get("what", ""),
            "todo": h.get("todo", ""),
            "older_files": len(legacy.SOURCES[a].files()) if a in legacy.SOURCES else len(h.get("file_urls") or []),
            "older_read": sum(1 for k in state.get("hourly", {}) if k.startswith(f"{a}/")),
            "missing_months": missing_months(store, a),
        })
    overlap = {}
    for a in sorted({a for a, _ in hourly}):
        if any(k[0] == a for k in half):
            o = ds.hourly_overlap(a, raw, store)
            if len(o):
                overlap[a] = o.to_dict("records")
    files = state.get("hourly", {})
    return {
        "half": half, "hourly": hourly, "per_area": per_area, "overlap": overlap,
        "zipped": zipped, "superseded": ds.superseded(raw),
        "hourly_files": files,
        "errors": {**state.get("errors", {}), **state.get("hourly_errors", {})},
        "not_read": state.get("not_read", []),
    }


def markdown(c: dict) -> str:
    years = sorted({y for _, y in c["half"]} | {y for _, y in c["hourly"]})
    areas = [r["area"] for r in c["per_area"]]
    L = ["# history in the store (day 14 backfill)", "",
         "What `kaze.data` holds for each area, and what it doesn't. Rebuilt by "
         "`python -m kaze.data --backfill-report data/grid/BACKFILL.md` (the fetch workflow runs it after "
         "every refresh). Built from the store and `data/grid/sources.json` only.", "",
         "Two tables, one store: the **half-hour** table (`kaze.data.load()`, the 30-minute monthly files, "
         "also read from yearly zips) and the **hourly** table (older hourly files, `kaze.grid.legacy`). "
         "`kaze.data.load_hourly()` puts both on one hourly scale; where both exist for an hour, the "
         "30-minute data wins.", "",
         "## rows per area and calendar year", "",
         "half-hour rows (48 a day) / hourly rows (24 a day). blank = nothing in the store.", "",
         "| area | " + " | ".join(str(y) for y in years) + " |",
         "|---|" + "---:|" * len(years)]
    for a in areas:
        cells = []
        for y in years:
            h, o = c["half"].get((a, y)), c["hourly"].get((a, y))
            parts = ([f"{h:,}"] if h else []) + ([f"{o:,} h"] if o else [])
            cells.append(" / ".join(parts))
        L.append(f"| {a} {NAMES.get(a, a)} | " + " | ".join(cells) + " |")
    L += ["", "`h` marks hourly rows. totals: "
          f"{sum(c['half'].values()):,} half-hour rows, {sum(c['hourly'].values()):,} hourly rows.", "",
          "## where each area's history starts, and what isn't read", "",
          "| area | half-hour | hourly | from yearly zips | older files | read / listed | what's known |",
          "|---|---|---|---:|---|---:|---|"]
    for r in c["per_area"]:
        what = r["history_what"] + (f" **next:** {r['todo']}" if r["todo"] else "")
        L.append(f"| {r['area']} {r['name']} | {r['half_hour']} | {r['hourly']} | {r['from_zips'] or ''} | "
                 f"{r['history_status']} | {r['older_read']} / {r['older_files'] or '?'} | {what} |")
    L += ["", "`verified` = the operator's page lists the files and kaze reads them; `listed` = the page lists the "
          "files, but their layout hasn't been seen, so there's no reader; `unverified` = file "
          "names noted but not seen on the page; `unknown` = no file urls recorded. Only verified files are "
          "fetched (up to 8 new ones per area and day), nothing is guessed.", ""]
    holes = [(r, r["missing_months"]) for r in c["per_area"] if r["missing_months"]]
    if holes:
        L += ["## months missing in the middle", "",
              "neither half-hour nor hourly rows, although there are rows before and after.", ""]
        L += [f"- {r['area']} {r['name']}: {', '.join(m)}" for r, m in holes]
        L.append("")
    if c["zipped"]:
        L += ["## months read from yearly zips", "",
              f"{len(c['zipped'])} monthly partitions come from inside a yearly zip "
              "(the partition's source is `zip:member`)."]
        if c["superseded"]:
            L.append("zip copies not used because a newer monthly csv of the same month is on disk: "
                     + ", ".join(f"`{s}`" for s in c["superseded"]) + ".")
        L.append("")
    if c["hourly_files"]:
        L += ["## older hourly files read", "",
              "| file | rows | months | unit | TIME | 連系線 as published | warnings |",
              "|---|---:|---:|---|---|---|---|"]
        for k, f in sorted(c["hourly_files"].items()):
            L.append(f"| `{k}` | {f['rows']:,} | {len(f['partitions'])} | {f.get('unit')} | "
                     f"hour {f.get('time_label')} | {f.get('interconnector_sign')}-positive | "
                     f"{'; '.join(f.get('warnings') or []) or '-'} |")
        L.append("")
    if c["overlap"]:
        L += ["## hours published both ways", "",
              "Where an old hourly file and the 30-minute files cover the same hours, the two are compared "
              "column by column (hourly value vs the mean of the two half hours).", "",
              "| area | column | hours | max abs diff (MW) | mean abs diff (MW) |", "|---|---|---:|---:|---:|"]
        for a, rows in c["overlap"].items():
            for r in rows:
                L.append(f"| {a} | {r['column']} | {r['hours']:,} | {r['max_abs_diff_mw']:.1f} | "
                         f"{r['mean_abs_diff_mw']:.2f} |")
        L.append("")
    L += ["## errors and files not read", ""]
    if c["errors"]:
        L += [f"- error `{k}`: {v}" for k, v in sorted(c["errors"].items())]
    else:
        L.append("- no file failed to parse or validate.")
    if c["not_read"]:
        L.append("- not read (no reader for this file): " + ", ".join(f"`{x}`" for x in c["not_read"]))
    L.append("")
    return "\n".join(L)


def write(raw: Path = ds.RAW, store: Path | None = None, out: Path | None = None) -> str:
    """Write the report to `out` (only if it changed); return a one-line summary."""
    c = collect(raw, store)
    text = markdown(c)
    if out is not None:
        out = Path(out)
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
    return (f"backfill: {sum(c['half'].values()):,} half-hour rows, {sum(c['hourly'].values()):,} hourly rows, "
            f"{len(c['zipped'])} months from zips, {len(c['errors'])} errors")


__all__ = ["collect", "markdown", "write"]
