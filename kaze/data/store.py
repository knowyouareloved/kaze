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
`_state.json` and reported. Raw files that aren't monthly CSVs are listed as
not read, not dropped silently.

Day 14 (history backfill) adds two kinds of input:

- **yearly zips** (`eria_jukyu_YYYY.zip`, Chubu): each monthly csv inside is
  read as if it were on disk, hashed on its own bytes, and becomes its
  month's partition. A monthly csv next to the zip wins over the zip's copy of
  the same month (it is the newer download); the zip's copy is listed as
  superseded. A zip that can't be opened is an error, not a skipped file.
- **older hourly files** (before each area's switch to the 30-minute format,
  `kaze.grid.legacy`): they go to a second table in the same store,
  `hourly/area=NN/year=YYYY/month=MM/part-0.parquet`, never into the
  half-hour table, because an hour can't honestly be split into two half
  hours. `kaze.data.load_hourly()` gives one hourly series over both.

Inside a partition, `start` is the slot start as **JST wall-clock time**
(Parquet TIMESTAMP without a zone) so SQL like `hour(start)` means the hour
in Japan. `area`, `year` and `month` live in the path (hive partitioning), not
in the file. Missing values are NULL. `kaze.data.load()` turns it back into
exactly the table `kaze.grid.parse.parse_dir()` returns.

A build can be killed at any moment (v2). The next one ends in the same bytes
as a build that was never interrupted, because of four small rules:

- a partition is written whole or not at all (`kaze.files`);
- **say it before you do it.** The names of the partitions about to change are
  written to `_state.json` ("pending") first and taken out when all of them are
  done. A pending partition is never trusted, whatever its checksum says. This
  is a write-ahead log, the idea databases recover with, cut down to a list of
  names: the raw files are the real log, so there is nothing else to save;
- after a build, the partitions on disk are exactly the ones in `_state.json`:
  anything else is a leftover and is deleted;
- one build at a time per store (a lock file; readers never wait).

`tests/test_store_model.py` checks it: random edits, random kills, and after
each the store must equal one built from scratch, byte for byte.

Build or refresh it:

    python -m kaze.data             # incremental
    python -m kaze.data --force     # rewrite everything
    python -m kaze.data --report data/STORE.md   # + timings and sizes
    python -m kaze.data --check --contract-report data/CONTRACT.md   # day 09
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import re
import shutil
import sys
import time
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from kaze import files as kf
from kaze.errors import KazeError
from kaze.grid import parse as gp

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "grid" / "raw"

SCHEMA_VERSION = 1
PART = "part-0.parquet"
STATE = "_state.json"
LOCK = ".lock"
MONTHLY = re.compile(r"^eria_jukyu_(\d{4})(\d{2})_(\d{2})\.csv$")
YEARLY_ZIP = re.compile(r"^eria_jukyu_(\d{4})\.zip$")

# columns stored in each partition file (area/year/month are in the path)
FILE_COLUMNS = ["start", "date", "slot", "final", "source_file", *gp.VALUE_COLUMNS]
SCHEMA = pa.schema(
    [("start", pa.timestamp("us")), ("date", pa.date32()), ("slot", pa.int16()),
     ("final", pa.bool_()), ("source_file", pa.string())]
    + [(c, pa.float64()) for c in gp.VALUE_COLUMNS]
)
HIVE_TYPES = "{'area': 'VARCHAR', 'year': 'INTEGER', 'month': 'INTEGER'}"


class StoreError(KazeError, RuntimeError):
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
    return kf.sha256(path.read_bytes())


# what reading a damaged zip can raise: not a zip, unreadable, broken
# compression, an unknown method, a password
BAD_ZIP = (zipfile.BadZipFile, OSError, zlib.error, NotImplementedError, RuntimeError, EOFError)


def _area_folders(raw: Path) -> list[Path]:
    return sorted(p for p in Path(raw).iterdir() if p.is_dir())


def _checksums(folder: Path) -> dict[str, str]:
    """File name -> sha256, as the fetch wrote them down in `manifest.json`."""
    path = folder / "manifest.json"
    if not path.exists():
        return {}
    listed = json.loads(path.read_text(encoding="utf-8")).get("files", {})
    return {name: entry["sha256"] for name, entry in listed.items() if entry.get("sha256")}


def _year_month(name: str) -> tuple[int, int]:
    """(year, month) in a monthly file's name."""
    m = MONTHLY.match(name)
    if m is None:
        raise ValueError(f"{name}: not a monthly eria_jukyu file name")
    return int(m.group(1)), int(m.group(2))


@dataclass
class RawFile:
    key: str
    area: str
    path: Path
    sha256: str
    member: str | None = None  # the monthly csv inside `path` when `path` is a yearly zip

    @property
    def name(self) -> str:
        """The monthly file's own name (also for a file read from a zip)."""
        return self.member or self.path.name

    @property
    def origin(self) -> str:
        """Where the bytes come from: `eria_jukyu_2024.zip:eria_jukyu_202404_04.csv` for a zip member."""
        return f"{self.path.name}:{self.member}" if self.member else self.path.name

    def read_bytes(self) -> bytes:
        if self.member is None:
            return self.path.read_bytes()
        with zipfile.ZipFile(self.path) as z:
            return z.read(self.member)


def _zip_members(path: Path, area: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(member name, sha256 of its bytes) for every monthly csv of `area` in a
    yearly zip, plus the members that aren't (listed as not read). Raises
    zipfile.BadZipFile / OSError when the zip can't be read."""
    found: list[tuple[str, str]] = []
    other: list[str] = []
    with zipfile.ZipFile(path) as z:
        for info in sorted(z.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            m = MONTHLY.match(info.filename)
            if not m or m.group(3) != area:
                other.append(info.filename)
                continue
            found.append((info.filename, kf.sha256(z.read(info))))
    return found, other


def scan_raw(raw: Path = RAW, verify: bool = False) -> tuple[list[RawFile], list[str], dict[str, str]]:
    """Every monthly raw file with its checksum (from the area's manifest when
    it lists the file), including the monthly csvs inside yearly zips. Returns
    (files, not_read, errors). With `verify`, every file is hashed and a
    manifest that disagrees is an error. Older hourly files
    (`kaze.grid.legacy`) are not monthly files: `scan_legacy` finds them."""
    from kaze.grid import legacy

    files: list[RawFile] = []
    not_read: list[str] = []
    errors: dict[str, str] = {}
    for folder in _area_folders(raw):
        listed_sha = _checksums(folder)
        current = gp.current_csvs(folder)
        direct: dict[str, RawFile] = {}
        zipped: dict[str, RawFile] = {}
        for path in sorted(folder.iterdir()):
            if path.name in ("manifest.json", "README.md") or path.name.startswith("."):
                continue
            if YEARLY_ZIP.match(path.name):
                try:
                    members, other = _zip_members(path, folder.name)
                except BAD_ZIP as e:
                    errors[f"area={folder.name}/archive={path.name}"] = f"{path.name}: can't read the zip: {e}"
                    continue
                not_read += [f"{folder.name}/{path.name}:{o}" for o in other]
                for member, sha in members:
                    key = partition_key(folder.name, *_year_month(member))
                    # two zips with the same month: the later zip (by name) wins
                    zipped[key] = RawFile(key, folder.name, path, sha, member)
                continue
            if legacy.match(path.name, folder.name):
                continue  # hourly history, built by build_hourly()
            m = MONTHLY.match(path.name)
            if not m or m.group(3) != folder.name:
                not_read.append(f"{folder.name}/{path.name}")
                continue
            key = partition_key(folder.name, int(m.group(1)), int(m.group(2)))
            listed = listed_sha.get(path.name)
            sha = listed or _sha256(path)
            if verify and listed and _sha256(path) != listed:
                errors[key] = f"{path.name}: bytes don't match manifest.json"
                continue
            direct[key] = RawFile(key, folder.name, path, sha)
        chosen = {**zipped, **direct}  # a monthly csv on disk wins over a zip's copy
        # ... unless its month has left the operator's window: then the zip is the newer one
        chosen.update({k: z for k, z in zipped.items() if k in direct and direct[k].name not in current})
        files += [f for _, f in sorted(chosen.items())]
    return files, not_read, errors


def superseded(raw: Path = RAW) -> list[str]:
    """Zip members that a monthly csv on disk replaces (same area and month)."""
    out = []
    for folder in _area_folders(raw):
        on_disk = gp.current_csvs(folder)
        for path in sorted(folder.glob("eria_jukyu_*.zip")):
            if not YEARLY_ZIP.match(path.name):
                continue
            try:
                members, _ = _zip_members(path, folder.name)
            except BAD_ZIP:
                continue
            out += [f"{folder.name}/{path.name}:{m}" for m, _ in members if m in on_disk]
    return out


def _raw_size(f: RawFile) -> int:
    """The csv's own size, also when it sits compressed in a zip."""
    if f.member is None:
        return f.path.stat().st_size
    with zipfile.ZipFile(f.path) as z:
        return z.getinfo(f.member).file_size


def _table(df: pd.DataFrame) -> pa.Table:
    if df.empty:
        return SCHEMA.empty_table()
    frame = df[FILE_COLUMNS].copy()
    frame["start"] = frame["start"].dt.tz_localize(None)  # JST wall clock
    return pa.Table.from_pandas(frame, schema=SCHEMA, preserve_index=False).replace_schema_metadata(None)


def _write_partition(table: pa.Table, out: Path) -> None:
    # no fsync per file: after a power cut a partition can be too short, and
    # `_partitions_on_disk` notices that by its size. The state file is synced.
    with kf.replacing(out, sync=False) as tmp:  # readers never see half a file
        pq.write_table(table, tmp, compression="zstd")


def _empty_state() -> dict[str, Any]:
    return {"schema": SCHEMA_VERSION, "partitions": {}, "errors": {}, "not_read": []}


def load_state(store: Path) -> dict[str, Any]:
    """`_state.json`: what each partition was built from. A missing or
    unreadable one is an empty one: the next build then writes everything."""
    p = Path(store) / STATE
    if not p.exists():
        return _empty_state()
    try:
        state = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        state = None
    if isinstance(state, dict) and isinstance(state.get("partitions"), dict):
        return state
    log.warning("%s isn't a readable state file; the store will be rebuilt", p)
    return _empty_state()


def _save_state(store: Path, state: dict[str, Any]) -> None:
    text = json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    kf.write_if_changed(Path(store) / STATE, text.encode("utf-8"))


@contextlib.contextmanager
def _building(store: Path) -> Iterator[None]:
    """Only one build of a store at a time. The lock belongs to the open file,
    so the system drops it when a process dies: a killed build can't leave the
    store locked. Without fcntl (Windows) there is no lock."""
    store.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # pragma: no cover
        yield
        return
    with open(store / LOCK, "w", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _partitions_on_disk(base: Path) -> dict[str, int]:
    """Partition key -> size in bytes, for every partition folder under `base`
    (size -1 when the folder has no partition file)."""
    out = {}
    for folder in base.glob("area=*/year=*/month=*"):
        part = folder / PART
        out[folder.relative_to(base).as_posix()] = part.stat().st_size if part.exists() else -1
    return out


def _remove_partition(store: Path, key: str) -> None:
    folder = Path(store) / key
    if folder.exists():
        shutil.rmtree(folder)
    # tidy empty year/area folders
    for parent in (folder.parent, folder.parent.parent):
        if parent.exists() and parent != Path(store) and not any(parent.iterdir()):
            parent.rmdir()


def _sweep(base: Path, there: set[str], keep: set[str]) -> list[str]:
    """Delete the partitions in `there` that aren't in `keep`."""
    gone = sorted(there - keep)
    for key in gone:
        _remove_partition(base, key)
    return gone


def _open_state(store: Path) -> dict[str, Any]:
    """The state a build starts from, with a killed build's mess cleared up."""
    state = load_state(store)
    if state.get("schema") != SCHEMA_VERSION:
        state = _empty_state()
    started = [*state.get("pending", []), *state.get("hourly_pending", [])]
    if started:
        log.warning("the last build of %s was interrupted; redoing the %d partition(s) or file(s) it had started",
                    store, len(started))
    if started or not state["partitions"]:
        kf.remove_leftovers(store)  # unfinished files can be in any folder
    else:
        for part in store.glob(f".*{kf.PART}"):  # killed while writing the state file itself
            part.unlink(missing_ok=True)
    return state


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
    with _building(store):
        res = _build(raw, store, force, verify)
    res.seconds = time.perf_counter() - t0
    return res


def _build(raw: Path, store: Path, force: bool, verify: bool) -> BuildResult:
    files, not_read, errors = scan_raw(raw, verify)
    state = _open_state(store)
    parts: dict[str, dict[str, Any]] = state["partitions"]
    pv = parser_version()
    res = BuildResult(not_read=not_read, errors=dict(errors))
    on_disk = _partitions_on_disk(store)
    unfinished = set(state.get("pending", []))

    def up_to_date(f: RawFile) -> bool:
        prev = parts.get(f.key)
        return (prev is not None and not force and f.key not in unfinished
                and prev["sha256"] == f.sha256 and prev["parser"] == pv
                and on_disk.get(f.key) == prev["bytes"])

    work = [f for f in files if not up_to_date(f)]
    for f in files:
        if up_to_date(f):
            res.unchanged.append(f.key)
            # the same bytes can move, from Chubu's yearly zip to a csv or back:
            # nothing to rewrite, but say where they are now
            parts[f.key]["source_file"] = f.origin
    # a file that --verify refused keeps the partition it had
    keep = {f.key for f in files} | (set(errors) & set(parts))
    if work or set(on_disk) - keep:
        state["pending"] = sorted({f.key for f in work} | unfinished)
        _save_state(store, state)

    for f in work:
        try:
            df = gp.parse_bytes(f.read_bytes(), area=f.area, source_file=f.name, month=_year_month(f.name))
        except gp.ParseError as e:
            res.errors[f.key] = str(e)
            parts.pop(f.key, None)
            keep.discard(f.key)
            continue
        out = store / f.key / PART
        _write_partition(_table(df), out)
        parts[f.key] = {
            "source_file": f.origin, "sha256": f.sha256, "parser": pv, "rows": len(df),
            "bytes": out.stat().st_size,
            "raw_bytes": _raw_size(f),
            "final": bool(df["final"].all()) if len(df) else False,
        }
        res.written.append(f.key)

    for key in set(parts) - keep:
        parts.pop(key)
    res.removed = _sweep(store, set(on_disk), keep)
    state["errors"] = res.errors
    state["not_read"] = res.not_read
    state.pop("pending", None)
    _save_state(store, state)
    return res


# ------------------------------------------------------------ hourly history

HOURLY = "hourly"
HOURLY_FILE_COLUMNS = ["start", "date", "hour", "resolution_min", "source_file"]


def hourly_parser_version() -> str:
    from kaze.grid import legacy, legacy_formats
    h = hashlib.sha256(Path(legacy.__file__).read_bytes())
    h.update(Path(legacy_formats.__file__).read_bytes())
    h.update(Path(gp.__file__).read_bytes())  # legacy reuses the date/time/decoding helpers
    h.update(f"schema={SCHEMA_VERSION}".encode())
    return h.hexdigest()[:16]


def _hourly_schema() -> pa.Schema:
    from kaze.grid import legacy
    return pa.schema(
        [("start", pa.timestamp("us")), ("date", pa.date32()), ("hour", pa.int8()),
         ("resolution_min", pa.int16()), ("source_file", pa.string())]
        + [(c, pa.float64()) for c in legacy.VALUE_COLUMNS]
    )


@dataclass
class LegacyFile:
    area: str
    path: Path
    sha256: str


def scan_legacy(raw: Path = RAW) -> list[LegacyFile]:
    """Every older hourly file (`kaze.grid.legacy.SOURCES`) under raw/NN/."""
    from kaze.grid import legacy
    out = []
    for folder in _area_folders(raw):
        listed_sha = _checksums(folder)
        for path in sorted(folder.iterdir()):
            if legacy.match(path.name, folder.name):
                sha = listed_sha.get(path.name) or _sha256(path)
                out.append(LegacyFile(folder.name, path, sha))
    return out


def build_hourly(raw: Path = RAW, store: Path | None = None, force: bool = False) -> BuildResult:
    """Older hourly files -> `store/hourly/area=NN/year=YYYY/month=MM/part-0.parquet`.
    One yearly file fills up to twelve monthly partitions; a file is re-read
    only when its sha256 or the reader changed, or one of its partitions is
    missing. A file that fails to parse or validate (`kaze.grid.legacy.validate`)
    loses its partitions and the error is kept, like the half-hour store."""
    t0 = time.perf_counter()
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    with _building(store):
        res = _build_hourly(raw, store, force)
    res.seconds = time.perf_counter() - t0
    return res


def _build_hourly(raw: Path, store: Path, force: bool) -> BuildResult:
    from kaze.grid import legacy
    base = store / HOURLY
    state = _open_state(store)
    done: dict[str, dict[str, Any]] = state.setdefault("hourly", {})
    pv = hourly_parser_version()
    res = BuildResult()
    schema = _hourly_schema()
    on_disk = _partitions_on_disk(base)
    unfinished = set(state.get("hourly_pending", []))
    raw_files = {f"{f.area}/{f.path.name}": f for f in scan_legacy(raw)}

    def up_to_date(fkey: str, f: LegacyFile) -> bool:
        prev = done.get(fkey)
        return (prev is not None and not force and fkey not in unfinished
                and prev["sha256"] == f.sha256 and prev["parser"] == pv
                and all(on_disk.get(k, -1) > 0 for k in prev["partitions"]))

    work = {fkey: f for fkey, f in raw_files.items() if not up_to_date(fkey, f)}
    res.unchanged = [k for fkey in raw_files if fkey not in work for k in done[fkey]["partitions"]]
    if work:
        state["hourly_pending"] = sorted(set(work) | unfinished)
        _save_state(store, state)

    for fkey, f in work.items():
        try:
            df = legacy.parse_file(f.path, f.area)
            rep = legacy.validate(df)
            rep.raise_if_failed()
        except gp.ParseError as e:
            res.errors[f"area={f.area}/hourly={f.path.name}"] = f"{f.path.name}: {e}"
            done.pop(fkey, None)
            continue
        parts = []
        for (y, m), chunk in df.groupby([df["start"].dt.year, df["start"].dt.month]):
            key = partition_key(f.area, int(y), int(m))
            frame = chunk[HOURLY_FILE_COLUMNS + legacy.VALUE_COLUMNS].copy()
            frame["start"] = frame["start"].dt.tz_localize(None)
            _write_partition(pa.Table.from_pandas(frame, schema=schema, preserve_index=False)
                             .replace_schema_metadata(None), base / key / PART)
            parts.append(key)
            res.written.append(key)
        done[fkey] = {"sha256": f.sha256, "parser": pv, "rows": len(df), "partitions": parts,
                      "raw_bytes": f.path.stat().st_size, "unit": df.attrs.get("unit"),
                      "time_label": df.attrs.get("time_label"),
                      "interconnector_sign": df.attrs.get("interconnector_sign"),
                      "warnings": rep.warnings}
    for fkey in set(done) - set(raw_files):
        done.pop(fkey)
    res.removed = _sweep(base, set(on_disk) | set(res.written),
                         {k for entry in done.values() for k in entry["partitions"]})
    state["hourly_errors"] = res.errors
    state.pop("hourly_pending", None)
    _save_state(store, state)
    return res


def load_hourly(area: str | list[str] | None = None, start=None, end=None, *,
                raw: Path = RAW, store: Path | None = None, refresh: bool = True,
                strict: bool = True, check: bool = True) -> pd.DataFrame:
    """One hourly table over the whole history (`kaze.grid.legacy.HOURLY_COLUMNS`):
    the older hourly files (resolution_min 60) and, from each area's switch to
    the 30-minute files, those half hours averaged into hours (resolution_min
    30). Where both exist for the same hour, the 30-minute data wins (it is
    the newer publication). Values are MW averages over the hour."""
    from kaze.grid import legacy
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    if refresh:
        build(raw, store)
        build_hourly(raw, store)
    areas_ = [area] if isinstance(area, str) else (list(area) if area is not None else None)
    if strict:
        errs = {k: v for k, v in load_state(store).get("hourly_errors", {}).items()
                if areas_ is None or k.split("/")[0].removeprefix("area=") in areas_}
        if errs:
            k, v = min(errs.items())
            raise StoreError(f"{len(errs)} older hourly file(s) failed, first {k}: {v}")
    frames = []
    base = store / HOURLY
    if any(base.glob(f"area=*/year=*/month=*/{PART}")):
        where, params = [], []
        if areas_ is not None:
            where.append(f"area IN ({', '.join('?' for _ in areas_)})")
            params += areas_
        if start is not None:
            where.append("start >= ?")
            params.append(_ts(start).to_pydatetime())
        if end is not None:
            where.append("start < ?")
            params.append(_ts(end).to_pydatetime())
        glob = str(base / "area=*" / "year=*" / "month=*" / PART).replace("'", "''")
        con = duckdb.connect()
        try:
            old = con.execute(
                f"SELECT * EXCLUDE (year, month) FROM read_parquet('{glob}', hive_partitioning = true, "
                f"hive_types = {HIVE_TYPES})" + (" WHERE " + " AND ".join(where) if where else ""),
                params).df()
        finally:
            con.close()
        if len(old):
            old["start"] = pd.to_datetime(old["start"]).dt.tz_localize(gp.JST)
            old["date"] = old["start"].dt.date
            old["hour"] = old["hour"].astype(int)
            old["resolution_min"] = old["resolution_min"].astype(int)
            old["area"] = old["area"].astype(str)
            frames.append(old[legacy.HOURLY_COLUMNS])
    try:
        half = load(area, start, end, raw=raw, store=store, refresh=False, strict=strict, check=check)
    except StoreError:
        if not frames:
            raise
        half = pd.DataFrame(columns=gp.OUTPUT_COLUMNS)
    if areas_ is not None and len(half):
        half = half[half["area"].isin(areas_)]
    frames.append(legacy.to_hourly(half))
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=legacy.HOURLY_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    # the 30-minute data wins where both exist
    out = out.sort_values(["area", "start", "resolution_min"]).drop_duplicates(["area", "start"], keep="first")
    for c in legacy.VALUE_COLUMNS:
        out[c] = out[c].astype(float)
    return out.sort_values(["area", "start"]).reset_index(drop=True)[legacy.HOURLY_COLUMNS]


def hourly_overlap(area: str, raw: Path = RAW, store: Path | None = None) -> pd.DataFrame:
    """Hours published both ways (an old hourly file and the 30-minute files),
    side by side: how well the two publications agree, per column."""
    from kaze.grid import legacy
    raw = Path(raw)
    store = Path(store) if store is not None else store_for(raw)
    full = load_hourly(area, raw=raw, store=store, refresh=False, strict=False, check=False)
    if full.empty:
        return pd.DataFrame()
    base = store / HOURLY
    glob = str(base / f"area={area}" / "year=*" / "month=*" / PART).replace("'", "''")
    if not list(base.glob(f"area={area}/year=*/month=*/{PART}")):
        return pd.DataFrame()
    con = duckdb.connect()
    try:
        old = con.execute(f"SELECT * FROM read_parquet('{glob}')").df()
    finally:
        con.close()
    old["start"] = pd.to_datetime(old["start"]).dt.tz_localize(gp.JST)
    new = full[full["resolution_min"] == 30]
    both = old.merge(new, on="start", suffixes=("_hourly", "_halfhour"))
    rows = []
    for c in legacy.VALUE_COLUMNS:
        a, b = both[f"{c}_hourly"], both[f"{c}_halfhour"]
        ok = a.notna() & b.notna()
        if not ok.any():
            continue
        diff = (a[ok] - b[ok]).abs()
        rows.append({"column": c, "hours": int(ok.sum()), "max_abs_diff_mw": float(diff.max()),
                     "mean_abs_diff_mw": float(diff.mean())})
    return pd.DataFrame(rows)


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
    # a python date per row, made once per distinct day and then handed out
    codes, distinct = pd.factorize(pd.to_datetime(df["date"]))
    date = pd.Series(np.array([t.date() for t in distinct], dtype=object)[codes] if len(df) else [],
                     index=df.index, dtype=object)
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


def _read_partitions(store: Path, areas: list[str] | None, lo: pd.Timestamp | None,
                     hi: pd.Timestamp | None) -> pd.DataFrame:
    """The stored rows of `areas` with lo <= start < hi, by area and time. Only
    the months that can hold such rows are opened: one file per month means a
    name says what's inside, and opening a file costs more than reading it."""
    found = sorted(store.glob(f"area=*/year=*/month=*/{PART}"))
    if not found:
        raise StoreError(f"the store at {store} is empty; run: python -m kaze.data")
    wanted = []
    for path in found:
        area, year, month = (part.split("=")[1] for part in path.parts[-4:-1])
        first = pd.Timestamp(int(year), int(month), 1)
        if ((areas is None or area in areas) and (hi is None or first < hi)
                and (lo is None or first + pd.offsets.MonthBegin(1) > lo)):
            wanted.append(str(path))
    where, params = [], [wanted or [str(found[0])]]
    if not wanted:
        where.append("false")  # nothing can match: an empty table with the right columns
    if lo is not None:
        where.append("start >= ?")
        params.append(lo.to_pydatetime())
    if hi is not None:
        where.append("start < ?")
        params.append(hi.to_pydatetime())
    con = duckdb.connect()
    try:
        df = con.execute(f"SELECT * EXCLUDE (year, month) FROM read_parquet(?, hive_partitioning = true, "
                         f"hive_types = {HIVE_TYPES})" + (" WHERE " + " AND ".join(where) if where else ""),
                         params).df()
    finally:
        con.close()
    # the files come in order and each is sorted, so sorting again would only
    # cost time. Time may only step back where the next area begins.
    back = np.flatnonzero(df["start"].to_numpy()[1:] < df["start"].to_numpy()[:-1])
    if any(df["area"].iloc[i] >= df["area"].iloc[i + 1] for i in back):
        df = df.sort_values(["area", "start"], kind="stable", ignore_index=True)
    return df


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
    state = load_state(store)
    if strict:
        errs = {k: v for k, v in state.get("errors", {}).items()
                if areas is None or k.split("/")[0].removeprefix("area=") in areas}
        if errs:
            k, v = min(errs.items())
            raise StoreError(f"{len(errs)} raw file(s) failed to parse, first {k}: {v}")
    lo = _ts(start) if start is not None else None
    hi = _ts(end) if end is not None else None
    out = _to_tidy(_read_partitions(store, areas, lo, hi))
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
    out: dict[str, str | None] = {}
    for folder in sorted(p for p in raw.iterdir() if p.is_dir()):
        if not any(MONTHLY.match(p.name) or YEARLY_ZIP.match(p.name) for p in folder.iterdir()):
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
    ap.add_argument("--backfill-report", type=Path, default=None,
                    help="also write what history the store holds, per area and year (data/grid/BACKFILL.md)")
    args = ap.parse_args(argv)
    if args.report:
        from kaze.data.report import write_report
        print(write_report(args.raw, args.store, args.report))
        return 0
    res = build(args.raw, args.store, force=args.force, verify=args.verify)
    print(res.summary())
    hres = build_hourly(args.raw, args.store, force=args.force)
    if hres.written or hres.unchanged or hres.errors or hres.removed:
        print("hourly history (day 14): " + hres.summary().removeprefix("store: "))
    for a in stats(args.store or store_for(args.raw)):
        print(f"  area {a['area']}: {a['partitions']} months ({a['first']} → {a['last']}), "
              f"{a['rows']:,} rows, {a['parquet_bytes'] / 1e6:.2f} MB parquet vs {a['raw_bytes'] / 1e6:.2f} MB csv")
    if args.backfill_report:
        from kaze.data import backfill
        print(backfill.write(args.raw, args.store, args.backfill_report))
    if args.check:
        from kaze.data import contract
        return contract.run(args.raw, args.store, args.contract_report) or (1 if res.errors or hres.errors else 0)
    return 1 if res.errors or hres.errors else 0


if __name__ == "__main__":
    sys.exit(main())
