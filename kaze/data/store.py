"""The grid store (roadmap day 08): every area's tidy half-hour table as
Parquet, partitioned by area / year / month, rebuilt incrementally, queried
with DuckDB.

Layers:

    data/grid/raw/NN/eria_jukyu_YYYYMM_NN.csv      bronze: bytes as downloaded (git)
    data/grid/store/area=NN/year=YYYY/month=MM/    silver: one Parquet file per
        part-0.parquet                             raw monthly file (rebuildable,
                                                   not in git)
    data/grid/store/_state.json                    what each partition was built from

One raw monthly file maps to exactly one partition, so a partition can be
rebuilt on its own. A partition is rewritten only when

- the raw file's sha256 changed (read from the fetch manifest,
  `data/grid/raw/NN/manifest.json`, that `kaze.grid.fetch` writes; a file the
  manifest doesn't list is hashed here), or
- the code that turns bytes into rows changed (`parser_version()`: a hash of
  `kaze/grid/parse.py` plus `SCHEMA_VERSION`), or
- the partition file is missing.

Everything else is left alone, byte for byte (`tests/test_data_store.py`
proves it). A raw file that no longer parses removes its old partition, so the
store never serves rows the raw file no longer supports; the error is kept in
`_state.json` and reported. Raw files that aren't monthly CSVs (Chubu's yearly
zips) are listed as not read, not dropped silently.

Inside a partition, `start` is the slot start as **JST wall-clock time**
(Parquet TIMESTAMP without a zone) so SQL like `hour(start)` means the hour
in Japan. `area`, `year` and `month` live in the path (hive partitioning), not
in the file. Missing values are NULL. `kaze.data.load()` turns it back into
exactly the table `kaze.grid.parse.parse_dir()` returns.

Build or refresh it:

    python -m kaze.data             # incremental
    python -m kaze.data --force     # rewrite everything
    python -m kaze.data --report data/STORE.md   # + timings and sizes
    python -m kaze.data --check --contract-report data/CONTRACT.md   # day 09
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "grid" / "raw"

SCHEMA_VERSION = 1
PART = "part-0.parquet"
STATE = "_state.json"
MONTHLY = re.compile(r"^eria_jukyu_(\d{4})(\d{2})_(\d{2})\.csv$")

# columns stored in each partition file (area/year/month are in the path)
FILE_COLUMNS = ["start", "date", "slot", "final", "source_file", *gp.VALUE_COLUMNS]
SCHEMA = pa.schema(
    [("start", pa.timestamp("us")), ("date", pa.date32()), ("slot", pa.int16()),
     ("final", pa.bool_()), ("source_file", pa.string())]
    + [(c, pa.float64()) for c in gp.VALUE_COLUMNS]
)
HIVE_TYPES = "{'area': 'VARCHAR', 'year': 'INTEGER', 'month': 'INTEGER'}"


class StoreError(RuntimeError):
    """The store can't answer the question (empty, or built with errors)."""


def store_for(raw: Path) -> Path:
    """The store that belongs to a raw folder: `<raw>/../store`."""
    return Path(raw).parent / "store"


def parser_version() -> str:
    """Changes whenever the bytes → rows code or the stored schema changes."""
    h = hashlib.sha256(Path(gp.__file__).read_bytes())
    h.update(f"schema={SCHEMA_VERSION}".encode())
    return h.hexdigest()[:16]


def partition_key(area: str, year: int, month: int) -> str:
    return f"area={area}/year={year}/month={month:02d}"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class RawFile:
    key: str
    area: str
    path: Path
    sha256: str


def scan_raw(raw: Path = RAW, verify: bool = False) -> tuple[list[RawFile], list[str], dict[str, str]]:
    """Every monthly raw file with its checksum (from the area's manifest when
    it lists the file). Returns (files, not_read, errors). With `verify`, every
    file is hashed and a manifest that disagrees is an error."""
    files, not_read, errors = [], [], {}
    for folder in sorted(p for p in Path(raw).iterdir() if p.is_dir()):
        manifest = {}
        mpath = folder / "manifest.json"
        if mpath.exists():
            manifest = json.loads(mpath.read_text(encoding="utf-8")).get("files", {})
        for path in sorted(folder.iterdir()):
            if path.name in ("manifest.json", "README.md") or path.name.startswith("."):
                continue
            m = MONTHLY.match(path.name)
            if not m or m.group(3) != folder.name:
                not_read.append(f"{folder.name}/{path.name}")
                continue
            key = partition_key(folder.name, int(m.group(1)), int(m.group(2)))
            listed = manifest.get(path.name, {}).get("sha256")
            sha = listed or _sha256(path)
            if verify and listed and _sha256(path) != listed:
                errors[key] = f"{path.name}: bytes don't match manifest.json"
                continue
            files.append(RawFile(key, folder.name, path, sha))
    return files, not_read, errors


def _table(df: pd.DataFrame) -> pa.Table:
    if df.empty:
        return SCHEMA.empty_table()
    frame = df[FILE_COLUMNS].copy()
    frame["start"] = frame["start"].dt.tz_localize(None)  # JST wall clock
    return pa.Table.from_pandas(frame, schema=SCHEMA, preserve_index=False).replace_schema_metadata(None)


def _write_atomic(table: pa.Table, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, out)  # readers never see half a file


def load_state(store: Path) -> dict:
    p = Path(store) / STATE
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"schema": SCHEMA_VERSION, "partitions": {}, "errors": {}, "not_read": []}


def _save_state(store: Path, state: dict) -> None:
    Path(store).mkdir(parents=True, exist_ok=True)
    tmp = Path(store) / (STATE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, Path(store) / STATE)


def _remove_partition(store: Path, key: str) -> None:
    folder = Path(store) / key
    if folder.exists():
        shutil.rmtree(folder)
    # tidy empty year/area folders
    for parent in (folder.parent, folder.parent.parent):
        if parent.exists() and parent != Path(store) and not any(parent.iterdir()):
            parent.rmdir()


@dataclass
class BuildResult:
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    not_read: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def summary(self) -> str:
        s = (f"store: {len(self.written)} written, {len(self.unchanged)} unchanged, "
             f"{len(self.removed)} removed, {len(self.errors)} errors in {self.seconds:.2f} s")
        lines = [s]
        lines += [f"  error {k}: {v}" for k, v in sorted(self.errors.items())]
        if self.not_read:
            lines.append(f"  not read (not a monthly csv): {', '.join(self.not_read)}")
        return "\n".join(lines)


def build(raw: Path = RAW, store: Path | None = None, force: bool = False,
          verify: bool = False) -> BuildResult:
    """Bring the store in line with the raw files, rewriting only what changed."""
    t0 = time.perf_counter()
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    files, not_read, errors = scan_raw(raw, verify)
    state = load_state(store)
    if state.get("schema") != SCHEMA_VERSION:
        state = {"schema": SCHEMA_VERSION, "partitions": {}, "errors": {}, "not_read": []}
    parts: dict = state["partitions"]
    pv = parser_version()
    res = BuildResult(not_read=not_read, errors=dict(errors))
    seen = set()
    for f in files:
        seen.add(f.key)
        out = store / f.key / PART
        prev = parts.get(f.key)
        if (not force and prev and prev["sha256"] == f.sha256 and prev["parser"] == pv
                and out.exists()):
            res.unchanged.append(f.key)
            continue
        try:
            df = gp.parse_file(f.path)
        except gp.ParseError as e:
            res.errors[f.key] = str(e)
            if f.key in parts or (store / f.key).exists():
                _remove_partition(store, f.key)
                parts.pop(f.key, None)
                res.removed.append(f.key)
            continue
        _write_atomic(_table(df), out)
        parts[f.key] = {
            "source_file": f.path.name, "sha256": f.sha256, "parser": pv, "rows": len(df),
            "bytes": out.stat().st_size, "raw_bytes": f.path.stat().st_size,
            "final": bool(df["final"].all()) if len(df) else False,
        }
        res.written.append(f.key)
    for key in sorted(set(parts) - seen):
        if key in res.errors:
            continue
        _remove_partition(store, key)
        parts.pop(key)
        res.removed.append(key)
    state["errors"] = res.errors
    state["not_read"] = res.not_read
    _save_state(store, state)
    res.seconds = time.perf_counter() - t0
    return res


# ------------------------------------------------------------------- query

def _glob(store: Path) -> str:
    return str(Path(store) / "area=*" / "year=*" / "month=*" / PART).replace("'", "''")


def connect(store: Path | None = None, raw: Path = RAW) -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB connection with a `grid` view over the store."""
    store = Path(store) if store is not None else store_for(raw)
    if not any(Path(store).glob(f"area=*/year=*/month=*/{PART}")):
        raise StoreError(f"the store at {store} is empty; run: python -m kaze.data")
    con = duckdb.connect()
    con.execute(f"CREATE VIEW grid AS SELECT * FROM read_parquet('{_glob(store)}', "
                f"hive_partitioning = true, hive_types = {HIVE_TYPES})")
    return con


def query(sql: str, params: list | dict | None = None, store: Path | None = None,
          raw: Path = RAW) -> pd.DataFrame:
    """Run SQL against the `grid` view and return a DataFrame."""
    con = connect(store, raw)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


def _to_tidy(df: pd.DataFrame) -> pd.DataFrame:
    """DuckDB result -> the exact table `kaze.grid.parse.parse_dir()` returns."""
    date = pd.to_datetime(df["date"]).dt.date.astype(object)
    slot = df["slot"].astype(int)
    # rebuilt from date + slot exactly the way the parser builds it, so the
    # dtype (and its time unit, which differs between pandas versions) matches
    start = (pd.to_datetime(date) + pd.to_timedelta(slot * 30, unit="min")).dt.tz_localize(gp.JST)
    if len(df) and not (start.dt.tz_localize(None).values == pd.to_datetime(df["start"]).values).all():
        raise StoreError("stored start doesn't match date + slot")
    out = pd.DataFrame({
        "start": start, "date": date, "slot": slot,
        "area": df["area"].astype(str),
        "final": df["final"].astype(bool),
        "source_file": df["source_file"].astype(str),
    })
    for c in gp.VALUE_COLUMNS:
        out[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return out[gp.OUTPUT_COLUMNS].reset_index(drop=True)


def _ts(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_convert(gp.JST).tz_localize(None) if t.tzinfo else t


def load(area: str | list[str] | None = None, start=None, end=None, *,
         raw: Path = RAW, store: Path | None = None, refresh: bool = True,
         strict: bool = True, check: bool = True) -> pd.DataFrame:
    """The single entry point to the grid data: one tidy half-hour table.

    area: an area code ("09"), a list of codes, or None for all.
    start / end: slot starts in [start, end); naive values are JST.
    refresh: bring the store in line with the raw files first (cheap when
             nothing changed: it reads the manifests and compares checksums).
    strict: raise StoreError if a requested area has raw files that failed to
            parse, instead of quietly returning the months that did.
    check: run the data contract (day 09, `kaze/data/contract.py`) on the
           rows before returning them and raise `ContractError` if any rule
           is broken. Only turn it off to inspect a table that fails.
    """
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    if refresh:
        build(raw, store)
    areas = [area] if isinstance(area, str) else (list(area) if area is not None else None)
    if strict:
        errs = {k: v for k, v in load_state(store).get("errors", {}).items()
                if areas is None or k.split("/")[0].removeprefix("area=") in areas}
        if errs:
            k, v = sorted(errs.items())[0]
            raise StoreError(f"{len(errs)} raw file(s) failed to parse, first {k}: {v}")
    where, params = [], []
    if areas is not None:
        where.append(f"area IN ({', '.join('?' for _ in areas)})")
        params += areas
    if start is not None:
        t = _ts(start)
        where += ["year >= ?", "start >= ?"]
        params += [t.year, t.to_pydatetime()]
    if end is not None:
        t = _ts(end)
        where += ["year <= ?", "start < ?"]
        params += [t.year, t.to_pydatetime()]
    sql = ("SELECT * EXCLUDE (year, month) FROM grid"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY area, start")
    out = _to_tidy(query(sql, params, store=store))
    if check:
        from kaze.data import contract
        what = f"load(area={area!r}, start={start!r}, end={end!r})"
        contract.check(out, start, end).raise_if_failed(what)
    return out


def areas(raw: Path = RAW, store: Path | None = None) -> dict[str, str | None]:
    """Each raw area folder -> None if it can be loaded, else why it can't
    (the same reasons the day 06/07 builders used to skip an area)."""
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    errors = load_state(store).get("errors", {})
    out = {}
    for folder in sorted(p for p in raw.iterdir() if p.is_dir()):
        if not any(MONTHLY.match(p.name) for p in folder.iterdir()):
            out[folder.name] = "no monthly csv files"
            continue
        errs = sorted((k, v) for k, v in errors.items() if k.startswith(f"area={folder.name}/"))
        out[folder.name] = f"parse error: {errs[0][1]}" if errs else None
    return out


# ------------------------------------------------------------------ report

def stats(store: Path) -> list[dict]:
    """Rows, partitions and bytes per area, from _state.json."""
    by_area: dict[str, dict] = {}
    for key, p in sorted(load_state(store)["partitions"].items()):
        area = key.split("/")[0].removeprefix("area=")
        a = by_area.setdefault(area, {"area": area, "partitions": 0, "rows": 0, "parquet_bytes": 0,
                                      "raw_bytes": 0, "first": key, "last": key})
        a["partitions"] += 1
        a["rows"] += p["rows"]
        a["parquet_bytes"] += p["bytes"]
        a["raw_bytes"] += p["raw_bytes"]
        a["last"] = key
    for a in by_area.values():
        a["first"] = "-".join(x.split("=")[1] for x in a["first"].split("/")[1:])
        a["last"] = "-".join(x.split("=")[1] for x in a["last"].split("/")[1:])
    return list(by_area.values())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build or refresh the Parquet grid store.")
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--store", type=Path, default=None)
    ap.add_argument("--force", action="store_true", help="rewrite every partition")
    ap.add_argument("--verify", action="store_true", help="hash every raw file and check the manifests")
    ap.add_argument("--report", type=Path, default=None,
                    help="also time a cold build, refreshes and queries, and write a markdown report")
    ap.add_argument("--check", action="store_true",
                    help="after the refresh, check every area against the data contract (exit 1 if one fails)")
    ap.add_argument("--contract-report", type=Path, default=None,
                    help="with --check: also write the contract results as markdown (data/CONTRACT.md)")
    args = ap.parse_args(argv)
    if args.report:
        from kaze.data.report import write_report
        print(write_report(args.raw, args.store, args.report))
        return 0
    res = build(args.raw, args.store, force=args.force, verify=args.verify)
    print(res.summary())
    for a in stats(args.store or store_for(args.raw)):
        print(f"  area {a['area']}: {a['partitions']} months ({a['first']} → {a['last']}), "
              f"{a['rows']:,} rows, {a['parquet_bytes'] / 1e6:.2f} MB parquet vs {a['raw_bytes'] / 1e6:.2f} MB csv")
    if args.check:
        from kaze.data import contract
        return contract.run(args.raw, args.store, args.contract_report) or (1 if res.errors else 0)
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
