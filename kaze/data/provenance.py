"""From a number back to where it came from.

Every number kaze publishes should survive the question "says who?". For a half hour,
the answer is one cell of one file; for a total in the ledger, a list of files:

    number in the ledger  =  sum over half hours   (recomputed here, must agree)
      half hour           =  one cell              (file, line, column name, the text as published)
        file              =  sha256 + url          (data/grid/raw/NN/manifest.json, written by the fetch)
          version         =  git commit            (when kaze first had these exact bytes)

Each link is checked while walking it: the bytes on disk are hashed again and compared with
the manifest, the cell is read from the raw text and compared with the table models use, and the total is
added up again from the store and compared with `data/grid/curtailment.json`. A link
that doesn't hold raises `ProvenanceError` instead of printing a nice-looking answer.

    python -m kaze.data.provenance 09 "2026-05-17 12:00" solar_curtailed_mw
    python -m kaze.data.provenance 09 --fy 2025                  # solar switched off in FY2025
    python -m kaze.data.provenance 04 --month 2024-05 --column wind_curtailed_mwh
    python -m kaze.data.provenance --verify                      # hash every raw file against its manifest
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from kaze.data import store as ds
from kaze.grid import parse as gp
from kaze.grid import revisions as gr

LEDGER = ds.ROOT / "data" / "grid" / "curtailment.json"
SOURCES = ds.ROOT / "data" / "grid" / "sources.json"
# ledger column -> the table column it adds up
SUMS = {"solar_mwh": "solar_mw", "solar_curtailed_mwh": "solar_curtailed_mw",
        "wind_mwh": "wind_mw", "wind_curtailed_mwh": "wind_curtailed_mw"}


class ProvenanceError(RuntimeError):
    """A link of the chain doesn't hold."""


@dataclass(frozen=True)
class FileOrigin:
    area: str
    month: str               # "2026-05"
    path: str                # raw file, relative to the repo (or to the raw folder's parent)
    member: str | None       # the monthly csv inside a yearly zip
    sha256: str              # of the downloaded file, as in manifest.json and as hashed just now
    member_sha256: str | None
    url: str | None          # where it was downloaded from; None if the manifest doesn't list the file
    commit: str | None       # the commit that brought in these bytes; None: not committed yet, or a shallow clone
    recorded: str | None     # that commit's author date = when the download finished (UTC)
    packed: str | None       # for a zip: the operator's own timestamp of the member (JST)

    def lines(self) -> list[str]:
        out = [f"file     {self.path}" + (f" → {self.member}" if self.member else ""),
               f"sha256   {self.sha256}" + (f" (the csv inside: {self.member_sha256})" if self.member_sha256 else ""),
               f"url      {self.url or 'not in manifest.json'}",
               f"commit   {self.commit or 'unknown (not committed yet, or a shallow clone)'}"
               + (f", downloaded {self.recorded}" if self.recorded else "")]
        return out + ([f"packed   {self.packed} JST by the operator"] if self.packed else [])


@dataclass(frozen=True)
class CellOrigin:
    area: str
    start: str               # slot start, JST
    column: str
    value: float             # as in kaze.data.load()
    line: int                # line in the csv, the first line is 1
    header: str              # column name as published
    cell: str                # text as published
    flipped: bool            # True: the tidy value has the opposite sign (連系線 is published import-positive)
    file: FileOrigin

    def text(self) -> str:
        note = " (sign flipped: published import-positive, kaze keeps exports positive)" if self.flipped else ""
        return "\n".join([f"{self.column} = {self.value:g} MW, area {self.area}, half hour from {self.start} JST",
                          f"cell     line {self.line}, column {self.header}, published as {self.cell!r}{note}",
                          *self.file.lines()])


# ---------------------------------------------------------------- one file

def _label(path: Path, raw: Path) -> str:
    base = raw.parents[2] if raw.name == "raw" and len(raw.parents) > 2 else raw
    return str(path.relative_to(base))


def _commit(path: Path) -> tuple[str | None, str | None]:
    """(hash, author date) of the newest commit that changed `path`, if the working copy is that version."""
    try:
        if gr._git(path.parent, "rev-parse", "--is-shallow-repository").strip() == b"true":
            return None, None  # the oldest commit of a shallow clone claims every file
        if gr._git(path.parent, "status", "--porcelain", "--", path.name).strip():
            return None, None
        out = gr._git(path.parent, "log", "-1", "--format=%H %aI", "--", path.name).decode().split()
    except (gr.RevisionError, OSError):
        return None, None
    if len(out) != 2:
        return None, None
    return out[0], pd.Timestamp(out[1]).tz_convert("UTC").strftime("%Y-%m-%d %H:%M UTC")


def _origin(f: ds.RawFile, raw: Path) -> FileOrigin:
    data = f.path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    mpath = f.path.parent / "manifest.json"
    listed = json.loads(mpath.read_text(encoding="utf-8")).get("files", {}).get(f.path.name) if mpath.exists() else None
    if listed and listed["sha256"] != sha:
        raise ProvenanceError(f"{f.area}/{f.path.name}: the bytes on disk aren't the ones the fetch recorded "
                              f"(sha256 {sha[:12]}…, manifest.json says {listed['sha256'][:12]}…)")
    packed = None
    if f.member:
        with zipfile.ZipFile(f.path) as z:
            packed = "{}-{:02d}-{:02d} {:02d}:{:02d}".format(*z.getinfo(f.member).date_time)
    commit, recorded = _commit(f.path)
    m = ds.MONTHLY.match(f.name)
    return FileOrigin(f.area, f"{m.group(1)}-{m.group(2)}", _label(f.path, raw), f.member, sha,
                      f.sha256 if f.member else None, listed["url"] if listed else None, commit, recorded, packed)


def _raw_files(raw: Path, area: str) -> dict[str, ds.RawFile]:
    """"YYYY-MM" -> the raw file the store reads for that month (`store.scan_raw` decides, also between zip and csv)."""
    files, _, errors = ds.scan_raw(raw)
    bad = {k: v for k, v in errors.items() if k.startswith(f"area={area}/")}
    if bad:
        raise ProvenanceError(f"area {area}: {next(iter(bad.values()))}")
    out = {}
    for f in files:
        if f.area == area:
            m = ds.MONTHLY.match(f.name)
            out[f"{m.group(1)}-{m.group(2)}"] = f
    if not out:
        raise ProvenanceError(f"area {area!r} has no monthly files")
    return out


def file_origin(area: str, month: str, raw: Path = ds.RAW) -> FileOrigin:
    """The raw file behind one month of the half-hour table."""
    raw = Path(raw).resolve()
    files = _raw_files(raw, area)
    if month not in files:
        raise ProvenanceError(f"area {area} has no file for {month} (it has {min(files)} to {max(files)})")
    return _origin(files[month], raw)


# ---------------------------------------------------------------- one half hour

def cell(area: str, start, column: str, raw: Path = ds.RAW) -> CellOrigin:
    """The published cell behind one value of `kaze.data.load()`. `start` is the slot start; naive = JST."""
    raw = Path(raw).resolve()
    if column not in gp.VALUE_COLUMNS:
        raise ProvenanceError(f"unknown column {column!r}; one of {', '.join(gp.VALUE_COLUMNS)}")
    t = pd.Timestamp(start)
    t = t.tz_convert(gp.JST) if t.tzinfo else t.tz_localize(gp.JST)
    if t.minute % 30 or t.second:
        raise ProvenanceError(f"{t:%Y-%m-%d %H:%M} is not the start of a half hour")
    files = _raw_files(raw, area)
    month = f"{t:%Y-%m}"
    if month not in files:
        raise ProvenanceError(f"area {area} has no file for {month} (it has {min(files)} to {max(files)})")
    f = files[month]
    data = f.read_bytes()
    table = gp.parse_bytes(data, area=area, source_file=f.name, month=(t.year, t.month))
    row = table[table["start"] == t]
    if row.empty:
        raise ProvenanceError(f"area {area}: {f.origin} has no values for {t:%Y-%m-%d %H:%M} JST")
    value = float(row[column].iat[0])

    # the same cell once more, straight from the text, without the parser's table in between
    lines = [(n, r) for n, r in enumerate(csv.reader(gp._decode(data).splitlines()), start=1) if any(c.strip() for c in r)]
    header = lines[1][1]
    names = [gp.column_name(gp._norm(h), area) for h in header]
    if column not in names:
        raise ProvenanceError(f"area {area}: {f.origin} has no column for {column}; it's empty in the table")
    j = names.index(column)
    body = [(n, r) for n, r in lines[2:] if any(c.strip() for c in r[2:])]
    label = gp.time_label([r[1] for _, r in body], area, f.name)
    n, r = next((n, r) for n, r in body
                if gp.date_from_text(r[0]) == t.date() and gp.slot_from_time(r[1], label) == t.hour * 2 + t.minute // 30)
    text = r[j].strip()
    flipped = column == "interconnector_mw" and gp.AREA_INTERCONNECTOR_SIGN.get(area) == "import"
    published = float(text.replace(",", "")) * (-1 if flipped else 1) if text else float("nan")
    if not (published == value or (published != published and value != value)):
        raise ProvenanceError(f"area {area} {t:%Y-%m-%d %H:%M} {column}: the table says {value:g}, line {n} of {f.origin} "
                              f"says {text!r}")
    return CellOrigin(area, f"{t:%Y-%m-%d %H:%M}", column, value, n, header[j].strip(), text, flipped, _origin(f, raw))


# ---------------------------------------------------------------- a total in the ledger

def total(area: str, *, fy: int | None = None, month: str | None = None, column: str = "solar_curtailed_mwh",
          raw: Path = ds.RAW, store: Path | None = None, ledger: Path = LEDGER) -> dict:
    """One number of the curtailment ledger (area × fiscal year or month), added up again from the
    store, with the file behind every month and what each month contributes (MWh)."""
    raw = Path(raw).resolve()
    if (fy is None) == (month is None):
        raise ProvenanceError("give either a fiscal year or a month")
    if column not in SUMS:
        raise ProvenanceError(f"unknown ledger column {column!r}; one of {', '.join(SUMS)}")
    if fy is not None:
        lo, hi = pd.Timestamp(fy, 4, 1), pd.Timestamp(fy + 1, 4, 1)
    else:
        lo = pd.Timestamp(f"{month}-01")
        hi = lo + pd.offsets.MonthBegin(1)
    book = json.loads(Path(ledger).read_text(encoding="utf-8"))["areas"]
    if area not in book:
        raise ProvenanceError(f"area {area!r} isn't in {Path(ledger).name}")
    rows = book[area]["by_fiscal_year"] if fy is not None else book[area]["by_month"]
    key, want = ("fiscal_year", fy) if fy is not None else ("month", month)
    entry = next((r for r in rows if r[key] == want), None)
    if entry is None:
        raise ProvenanceError(f"area {area}: the ledger has no {key.replace('_', ' ')} {want}")
    df = ds.load(area, lo, hi, raw=raw, store=store)
    # the ledger adds up MW averages of half hours: MWh = MW ÷ 2
    by_month = (df[SUMS[column]].fillna(0) / 2).groupby(df["start"].dt.strftime("%Y-%m")).sum()
    recomputed = float(by_month.sum())
    published = float(entry[column])
    if abs(recomputed - published) > 1:  # the ledger rounds to whole MWh
        raise ProvenanceError(f"area {area} {want} {column}: the ledger says {published:,.0f} MWh, the store adds up to "
                              f"{recomputed:,.1f}. ledger and raw files are from different fetches? rebuild: "
                              "python -m kaze.grid.curtailment")
    files = _raw_files(raw, area)
    return {"area": area, key: want, "column": column, "ledger_mwh": published, "recomputed_mwh": round(recomputed, 1),
            "half_hours": len(df), "months": [{"month": m, "mwh": round(float(x), 1), "file": _origin(files[m], raw)}
                                              for m, x in by_month.items()]}


def total_text(t: dict) -> str:
    what = f"FY{t['fiscal_year']}" if "fiscal_year" in t else t["month"]
    lines = [f"{t['column']} = {t['ledger_mwh']:,.0f} MWh, area {t['area']}, {what} (data/grid/curtailment.json)",
             f"added up again from {t['half_hours']:,} half hours: {t['recomputed_mwh']:,.1f} MWh", "",
             f"{'month':<8} {'MWh':>12}  {'sha256':<13} {'commit':<9} {'downloaded':<21} file"]
    for m in t["months"]:
        f = m["file"]
        name = Path(f.path).name + (f":{f.member}" if f.member else "")
        lines.append(f"{m['month']:<8} {m['mwh']:>12,.1f}  {f.sha256[:12]:<13} {(f.commit or '?')[:8]:<9} "
                     f"{f.recorded or '?':<21} {name}")
    urls = sorted({(m["file"].url or "?").rsplit("/", 1)[0] for m in t["months"]})
    return "\n".join([*lines, "", *(f"downloaded from {u}/" for u in urls), *_credit(t["area"])])


def _credit(area: str, sources: Path = SOURCES) -> list[str]:
    try:
        return [json.loads(Path(sources).read_text(encoding="utf-8"))["areas"][area]["credit"]]
    except (OSError, KeyError, ValueError):
        return []


# ---------------------------------------------------------------- every file

def verify(raw: Path = ds.RAW) -> tuple[int, list[str]]:
    """Hash every raw file and compare with its folder's manifest. Returns (files checked, problems)."""
    problems, n = [], 0
    for folder in sorted(p for p in Path(raw).iterdir() if p.is_dir()):
        mpath = folder / "manifest.json"
        listed = json.loads(mpath.read_text(encoding="utf-8")).get("files", {}) if mpath.exists() else {}
        here = {p.name: p for p in sorted(folder.iterdir()) if p.name not in ("manifest.json", "README.md")}
        for name, p in here.items():
            n += 1
            data = p.read_bytes()
            if name not in listed:
                problems.append(f"{folder.name}/{name}: on disk but not in manifest.json, so its url isn't recorded")
            elif hashlib.sha256(data).hexdigest() != listed[name]["sha256"]:
                problems.append(f"{folder.name}/{name}: the bytes aren't the ones the fetch recorded")
            elif len(data) != listed[name]["bytes"]:
                problems.append(f"{folder.name}/{name}: size differs from manifest.json")
        problems += [f"{folder.name}/{name}: in manifest.json but not on disk" for name in sorted(set(listed) - set(here))]
    return n, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Trace a number back to the published file, its hash, url and fetch commit.")
    ap.add_argument("area", nargs="?", help="area code, e.g. 09")
    ap.add_argument("start", nargs="?", help='half hour, e.g. "2026-05-17 12:00" (JST)')
    ap.add_argument("value", nargs="?", default="solar_curtailed_mw", help="table column (default: solar_curtailed_mw)")
    ap.add_argument("--fy", type=int, help="a fiscal-year total of the ledger, e.g. 2025")
    ap.add_argument("--month", help="a monthly total of the ledger, YYYY-MM")
    ap.add_argument("--column", default="solar_curtailed_mwh", choices=list(SUMS), help="ledger column")
    ap.add_argument("--verify", action="store_true", help="hash every raw file against its manifest")
    args = ap.parse_args(argv)
    if args.verify:
        n, problems = verify()
        print(f"{n} raw files hashed, {len(problems)} problem(s)")
        for p in problems:
            print(f"  {p}")
        return 1 if problems else 0
    if not args.area:
        ap.error("give an area code (or --verify)")
    try:
        if args.fy is not None or args.month:
            print(total_text(total(args.area, fy=args.fy, month=args.month, column=args.column)))
        elif args.start:
            print(cell(args.area, args.start, args.value).text())
            print("\n".join(_credit(args.area)))
        else:
            ap.error("give a half hour, --fy or --month")
    except (ProvenanceError, ds.StoreError) as e:
        print(f"no answer: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
