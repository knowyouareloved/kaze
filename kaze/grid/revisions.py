"""Provisional vs final data (roadmap day 10): how much do published values
change after we first record them, and what did we know on a given evening?

The fetch workflow overwrites a monthly file only when its bytes changed and
commits it (day 03), so **git already keeps every version we ever downloaded**:
the history of `data/grid/raw/` is the snapshot store. Nothing is copied. This
module reads those versions back and answers two questions:

- `as_of("07", when)`: the area's table exactly as it stood at `when`, built
  only from files recorded by then. This is what a forecast issued at `when`
  was allowed to see.
- `build()`: every older version compared with the newest one, slot by slot:
  which columns move, by how much, and how many days after the slot they still
  move. Written to `data/grid/revisions.json` and `data/grid/REVISIONS.md`.

Definitions
- **recorded (seen_at)**: the author date of the commit that brought the
  version in. Since day 10 the workflow sets it to the moment the download
  finished; before that it's the commit time, at most minutes later. Never
  earlier than the download, so `as_of` can't leak.
- **D+k**: the value as we had it at a fetch made on the JST day `k` days after
  the slot's own date. D+0 is the same day. Every fetch is one look at every
  slot, so a slot is counted once per look, and a file a fetch left unchanged
  still counts as looked at.
- **changed**: the number at D+k differs from the newest version's number. A
  slot that was new, or a blank that got filled, isn't a change of a number:
  blanks are counted on their own.
- what can't be seen: anything the operator changed before our first version
  (2026-12-08 Kyushu, 2026-12-10 the rest), and whatever it changes next.

The rule for the models is in `RULES`, and `is_settled()` is its code.

    python -m kaze.grid.revisions
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import hashlib
import io
import json
import subprocess
import sys
import warnings
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from kaze.data.store import MONTHLY, YEARLY_ZIP
from kaze.errors import KazeError
from kaze.grid import parse as gp
from kaze.grid.fetch import AREAS

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "grid" / "raw"
OUT_JSON = ROOT / "data" / "grid" / "revisions.json"
OUT_MD = ROOT / "data" / "grid" / "REVISIONS.md"

# a day is used as truth (training target, score) from D+SETTLE_DAYS on.
# why 2 (measured 2026-12-08 → 2026-12-15): Chubu corrects a day on D+1, sometimes
# after our fetch that day (its demand was still up to 130 MW off at D+1), and from
# D+2 it was still. what moved later was small: Chugoku (solar up to 21 MW, wind up
# to 11, demand up to 30) and Hokuriku (demand up to 15).
SETTLE_DAYS = 2
TARGETS = ["solar_mw", "solar_curtailed_mw", "wind_mw", "demand_mw"]
BUCKETS = ["D+0", "D+1", "D+2", "D+3 to D+7", "D+8 and later"]

RULES = [
    f"**truth:** a day is a training target or gets scored only from D+{SETTLE_DAYS} on "
    "(`is_settled()`). what still moves after that is in the check below, re-measured on every fetch.",
    "**features:** a forecast uses only what was recorded when it was issued: `as_of(area, issue_time)`, "
    "never today's version of an old day.",
    "**before the first snapshot** (2026-12) only the newest version exists, so a backtest there uses "
    "revised values. that can flatter it a little, and every backtest result has to say so.",
    "**availability:** a lag feature has to be longer than the area's delay in the table below. an area "
    "that publishes days or weeks late can't have yesterday as a feature.",
    "**the `final` flag isn't the test:** only Kyushu marks months final (確報). filtering on it would "
    "throw away every other area.",
]


class RevisionError(KazeError, RuntimeError):
    """The version history can't answer the question."""


@dataclass(frozen=True)
class Version:
    area: str
    name: str             # eria_jukyu_YYYYMM_NN.csv
    seen_at: pd.Timestamp  # UTC
    blob: str             # git blob id
    committed: bool = True  # False: still only in the working tree
    archive: str | None = None   # the yearly zip this copy sits in, e.g. eria_jukyu_2026.zip
    archive_blob: str | None = None  # git blob id of that zip (`blob` is the member's own id)
    packed_at: pd.Timestamp | None = None  # the zip's own timestamp for the member, UTC (operator's clock)

    @property
    def origin(self) -> str:
        """`eria_jukyu_2026.zip:eria_jukyu_202611_04.csv` for a copy in a zip, else the file name."""
        return f"{self.archive}:{self.name}" if self.archive else self.name


def month_of(name: str) -> tuple[int, int]:
    """'eria_jukyu_202605_09.csv' -> (2026, 5)."""
    m = MONTHLY.match(name)
    if m is None:
        raise ValueError(f"{name!r} isn't a monthly file name")
    return int(m.group(1)), int(m.group(2))


# ---------------------------------------------------------------- git as the snapshot store

def _git(cwd: Path, *args: str) -> bytes:
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)
    if p.returncode:
        raise RevisionError(f"git {args[0]} failed: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout


def _utc(when) -> pd.Timestamp:
    t = pd.Timestamp(when)
    if t.tzinfo is None:
        raise ValueError(f"{when!r} has no timezone; say JST or UTC")
    return t.tz_convert("UTC")


def _blob_id(data: bytes) -> str:
    """The id git gives these bytes as a file. Computed here for zip members, which git
    never stores on their own, so a copy in a zip and a csv compare by the same id."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _zip_versions(data: bytes, area: str, archive: str, archive_blob: str, when: pd.Timestamp,
                  committed: bool) -> list[Version]:
    """Every monthly csv of `area` in a yearly zip as a version recorded at `when`.

    `packed_at` is when the operator's machine wrote the member (zip timestamps have no
    zone; Japan time is assumed). It dates the numbers better than our download does, but
    `as_of()` must not use it: we didn't have the file yet."""
    out = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                m = MONTHLY.match(info.filename)
                if info.is_dir() or not m or m.group(3) != area:
                    continue
                packed = pd.Timestamp(*info.date_time).tz_localize(gp.JST).tz_convert("UTC")
                out.append(Version(area, info.filename, when, _blob_id(z.read(info)), committed,
                                   archive, archive_blob, packed))
    except zipfile.BadZipFile as e:
        # not fatal: one broken download stays in git forever, and must not end the report with it
        warnings.warn(f"{area}/{archive} as recorded {when:%Y-%m-%d %H:%M} UTC can't be read ({e}); "
                      "its months are left out of the history", stacklevel=2)
        return []
    return out


def _order(v: Version) -> tuple:
    """Oldest numbers first. A csv shows the operator's numbers when we downloaded it, a
    zip those of the moment it was packed, which can be weeks before we downloaded it:
    eria_jukyu_2026.zip came 13 minutes after the november csv, but was packed 8 days before."""
    return v.packed_at or v.seen_at, v.archive is None


def history(raw: Path = RAW, seen_at=None) -> dict[tuple[str, str], list[Version]]:
    """(area, file name) -> its versions, oldest first. A file whose bytes in
    the working tree aren't committed yet gets one more version, recorded at
    `seen_at` (default: now); that's how the workflow reports before it commits.

    Chubu's months inside yearly zips are versions too: a month's history is every
    different copy we recorded, from a zip or as a csv, ordered by the age of the numbers
    (`_order`). So with a zip in the list `seen_at` need not increase along it."""
    raw = Path(raw).resolve()
    if _git(raw, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise RevisionError("shallow clone: older versions are missing. run `git fetch --unshallow` "
                            "(in Actions: checkout with fetch-depth: 0)")
    out = _git(raw, "log", "--full-history", "--no-merges", "--no-renames", "--relative", "--raw",
               "--no-abbrev", "--format=commit %aI", "--", ".").decode()
    found: dict[tuple[str, str], list[Version]] = defaultdict(list)
    zips: dict[tuple[str, str], list[tuple[pd.Timestamp, str]]] = defaultdict(list)
    when = None
    for line in out.splitlines():
        if line.startswith("commit "):
            when = _utc(line[7:])
        elif line.startswith(":"):
            meta, path = line.split("\t", 1)
            blob, status = meta.split()[3:5]
            folder, _, name = path.partition("/")
            m = MONTHLY.match(name)
            if status != "D" and m and m.group(3) == folder:
                found[(folder, name)].append(Version(folder, name, when, blob))
            elif status != "D" and YEARLY_ZIP.match(name):
                zips[(folder, name)].append((when, blob))

    now = _utc(seen_at) if seen_at is not None else pd.Timestamp.now(tz="UTC").floor("s")
    result = {}
    on_disk = [p for p in sorted(raw.glob("*/eria_jukyu_*.csv"))
               if (m := MONTHLY.match(p.name)) and m.group(3) == p.parent.name]
    ids = {}
    if on_disk:
        ids = dict(zip(on_disk, _git(raw, "hash-object", "--no-filters", "--", *map(str, on_disk)).decode().split()))
    current: dict[tuple[str, str], str] = {(p.parent.name, p.name): ids[p] for p in on_disk}

    def keep_new(key: tuple[str, str], versions: list[Version], newest: str) -> list[Version]:
        kept: list[Version] = []
        for v in sorted(versions, key=_order):
            if not kept or kept[-1].blob != v.blob:
                kept.append(v)
        if not kept or kept[-1].blob != newest:
            if kept and now < kept[-1].seen_at:
                raise RevisionError(f"{key[1]}: seen_at {now} is before its last committed version")
            kept.append(Version(*key, now, newest, committed=False))
        return kept

    # csv history first on its own (the working tree decides its last version), then the zips' copies go in between
    csvs = {key: keep_new(key, found.get(key, []), blob) for key, blob in current.items()}
    packed: dict[tuple[str, str], list[Version]] = defaultdict(list)
    for p in sorted(raw.glob("*/eria_jukyu_*.zip")):
        if not YEARLY_ZIP.match(p.name):
            continue
        area, versions = p.parent.name, sorted(zips.get((p.parent.name, p.name), []))
        data = p.read_bytes()
        blob = _blob_id(data)
        looks = [(when, b, _git(raw, "cat-file", "blob", b), True) for when, b in versions]
        if not versions or versions[-1][1] != blob:
            if versions and now < versions[-1][0]:
                raise RevisionError(f"{p.name}: seen_at {now} is before its last committed version")
            looks.append((now, blob, data, False))
        for when, b, content, committed in looks:
            for v in _zip_versions(content, area, p.name, b, when, committed):
                packed[(area, v.name)].append(v)
    for key in sorted({*csvs, *packed}):
        kept: list[Version] = []
        for v in sorted(csvs.get(key, []) + packed.get(key, []), key=_order):
            if not kept or kept[-1].blob != v.blob:
                kept.append(v)
        result[key] = kept
    if not result:
        raise RevisionError(f"no monthly files under {raw}")
    return result


@functools.lru_cache(maxsize=16)
def _committed_blob(raw: Path, blob: str) -> bytes:
    return _git(raw, "cat-file", "blob", blob)


def version_bytes(v: Version, raw: Path = RAW) -> bytes:
    """The monthly csv's bytes in this version, wherever they are: git, the working tree, or a zip in either."""
    raw = Path(raw).resolve()
    stored, name = v.archive_blob or v.blob, v.archive or v.name
    data = _committed_blob(raw, stored) if v.committed else (raw / v.area / name).read_bytes()
    if v.archive is None:
        return data
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read(v.name)


def read_version(v: Version, raw: Path = RAW) -> pd.DataFrame:
    """One version, through today's parser."""
    return gp.parse_bytes(version_bytes(v, raw), area=v.area, source_file=v.name, month=month_of(v.name))


def readable_history(raw: Path = RAW, seen_at=None) -> dict[tuple[str, str], list[Version]]:
    """`history()` without older copies that don't parse. A bad download that was
    committed once stays in git for ever, and would otherwise end every later
    report with it. The newest copy isn't checked here: if that one is broken,
    the report should stop and keep its last good version."""
    out = {}
    for key, vs in history(raw, seen_at).items():
        kept: list[Version] = []
        for v in vs[:-1]:
            try:
                read_version(v, raw)
            except gp.ParseError as e:
                warnings.warn(f"{v.area}/{v.origin} as recorded {v.seen_at:%Y-%m-%d %H:%M} UTC doesn't parse ({e}); "
                              "that copy is left out of the history", stacklevel=2)
                continue
            if not kept or kept[-1].blob != v.blob:
                kept.append(v)
        out[key] = kept if kept and kept[-1].blob == vs[-1].blob else [*kept, vs[-1]]
    return out


def as_of(area: str, when, raw: Path = RAW, hist=None) -> pd.DataFrame:
    """The area's tidy table as it stood at `when` (timezone-aware): for each
    month the newest version recorded by then, months not recorded yet left out.
    Same columns as `kaze.data.load()`. Not checked against the data contract:
    it returns what was known, quirks included."""
    when = _utc(when)
    hist = history(raw) if hist is None else hist
    mine = {k: vs for k, vs in hist.items() if k[0] == area}
    if not mine:
        raise RevisionError(f"area {area!r} has no files")
    known = [[v for v in vs if v.seen_at <= when] for _, vs in sorted(mine.items())]
    newest = [vs[-1] for vs in known if vs]
    if not newest:
        first = min(v.seen_at for vs in mine.values() for v in vs)
        raise RevisionError(f"area {area}: nothing recorded by {when:%Y-%m-%d %H:%M} UTC, "
                            f"the first snapshot is {first:%Y-%m-%d %H:%M} UTC")
    df = pd.concat([read_version(v, raw) for v in newest], ignore_index=True)
    return df.sort_values("start").reset_index(drop=True)


def is_settled(dates, when) -> pd.Series:
    """True where a day may be used as truth at `when`: D+SETTLE_DAYS has begun in JST."""
    today = _utc(when).tz_convert(gp.JST).tz_localize(None).normalize()
    return pd.to_datetime(pd.Series(dates)) <= today - pd.Timedelta(days=SETTLE_DAYS)


# ---------------------------------------------------------------- measuring

def bucket(k: int) -> str:
    """Days after the slot's date -> one of BUCKETS."""
    if k < 0:
        raise ValueError(f"a slot can't be recorded {-k} day(s) before its own date")
    return f"D+{k}" if k <= 2 else BUCKETS[3] if k <= 7 else BUCKETS[4]


def compare(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Two versions of one file -> one row per (slot, column) both have:
    start, date, column, old, new, delta (new - old), kind. kind is 'same',
    'changed' (two numbers that differ), 'filled' (blank -> number) or
    'blanked'. Slots only one version has are left out."""
    keep = ["start", "date"]
    a = old.melt(keep, gp.VALUE_COLUMNS, "column", "old")
    b = new.melt(["start"], gp.VALUE_COLUMNS, "column", "new")
    m = a.merge(b, on=["start", "column"], how="inner", validate="one_to_one")
    m = m[m["old"].notna() | m["new"].notna()].reset_index(drop=True)
    m["delta"] = m["new"] - m["old"]
    m["kind"] = "same"
    m.loc[m["delta"].abs() > 0, "kind"] = "changed"
    m.loc[m["old"].isna(), "kind"] = "filled"
    m.loc[m["new"].isna(), "kind"] = "blanked"
    return m


def _jst_day(t: pd.Timestamp) -> dt.date:
    return t.tz_convert(gp.JST).date()


class _Tally:
    """Running counts for one (area, column[, bucket])."""

    def __init__(self):
        self.n = self.changed = self.nonzero = self.flipped = 0
        self.abs_sum = self.net_sum = self.level = self.max = 0.0

    def add(self, rows: pd.DataFrame) -> None:
        d = rows["delta"].abs()
        self.n += len(rows)
        self.changed += int((d > 0).sum())
        self.nonzero += int((rows["new"] != 0).sum())
        self.flipped += int(((rows["old"] > 0) != (rows["new"] > 0)).sum())
        self.abs_sum += float(d.sum())
        self.net_sum += float(rows["delta"].sum())
        self.level += float(rows["new"].abs().sum())
        self.max = max(self.max, float(d.max()) if len(d) else 0.0)

    def row(self) -> dict:
        return {
            "compared": self.n, "nonzero": self.nonzero, "changed": self.changed,
            "changed_share": round(self.changed / self.n, 4) if self.n else None,
            # zero <-> above zero: for curtailment, whether it happened at all
            "flipped": self.flipped,
            "mean_abs_mw": round(self.abs_sum / self.n, 3) if self.n else None,
            "net_mean_mw": round(self.net_sum / self.n, 3) if self.n else None,
            "max_abs_mw": round(self.max, 1),
            # Σ|change| ÷ Σ|newest value|: size of the revisions relative to the column itself
            "abs_share": round(self.abs_sum / self.level, 6) if self.level else None,
        }


def build(raw: Path = RAW, seen_at=None) -> dict:
    """The whole revision report as one dict (see module doc)."""
    hist = readable_history(raw, seen_at)
    fetches = sorted({v.seen_at for vs in hist.values() for v in vs})

    first_vs_newest: dict[tuple[str, str], _Tally] = defaultdict(_Tally)
    by_age: dict[tuple[str, str, str], _Tally] = defaultdict(_Tally)
    blanks: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: {"filled": 0, "blanked": 0})
    events, gone, went_final, newest_slots = [], [], [], defaultdict(list)
    areas_out: dict[str, dict] = {}

    for (area, name), vs in sorted(hist.items()):
        info = areas_out.setdefault(area, {
            "name": AREAS[area].name if area in AREAS else area,
            "first_snapshot": min(v.seen_at for k, vs_ in hist.items() if k[0] == area for v in vs_).isoformat(),
            "files": 0, "files_changed": 0, "past_month_files_changed": []})
        info["files"] += 1
        # only the last months can hold an area's newest slot, or have versions: parse no more than needed
        tables = [read_version(v, raw) for v in vs] if len(vs) > 1 or _recent(name, hist, area) else []
        for v, t in zip(vs, tables):
            if len(t):
                newest_slots[area].append((v.seen_at, t["start"].max() + pd.Timedelta(minutes=30)))
        if len(vs) < 2:
            continue
        info["files_changed"] += 1
        newest = tables[-1]

        for (v0, t0), (v1, t1) in zip(zip(vs, tables), zip(vs[1:], tables[1:])):
            diff = compare(t0, t1)
            lost = ~t0["start"].isin(t1["start"])
            if lost.any():
                gone.append({"area": area, "file": name, "seen_at": v1.seen_at.isoformat(), "slots": int(lost.sum())})
            for kind in ("filled", "blanked"):
                for col, n in diff.loc[diff["kind"] == kind, "column"].value_counts().items():
                    blanks[(area, col)][kind] += int(n)
            ch = diff[diff["kind"] == "changed"]
            if len(t0) and len(t1) and t1["final"].all() and not t0["final"].any():
                went_final.append({"area": area, "file": name, "seen_at": v1.seen_at.isoformat(),
                                   "slots_changed": int(ch["start"].nunique()),
                                   "columns": {c: round(float(x), 1) for c, x in
                                               ch["delta"].abs().groupby(ch["column"]).max().items()}})
            if ch.empty:
                continue
            oldest = min(ch["date"])
            top = ch.loc[ch["delta"].abs().idxmax()]
            events.append({
                "seen_at": v1.seen_at.isoformat(), "area": area, "file": name,
                "slots_changed": int(ch["start"].nunique()), "oldest_day": str(oldest),
                "reaches_back_days": (_jst_day(v1.seen_at) - oldest).days,
                "columns": sorted(ch["column"].unique(), key=gp.VALUE_COLUMNS.index),
                "max_abs_mw": round(abs(float(top["delta"])), 1), "max_column": top["column"],
                "max_slot": top["start"].strftime("%Y-%m-%d %H:%M"),
                **({"older_copy": v0.origin, "older_copy_packed": v0.packed_at.isoformat()}
                   if v0.packed_at is not None else {}),
            })
            y, mo = int(name[11:15]), int(name[15:17])
            if (y, mo) < (_jst_day(v1.seen_at).year, _jst_day(v1.seen_at).month) \
                    and name not in info["past_month_files_changed"]:
                info["past_month_files_changed"].append(name)

        # the first number recorded for each slot vs the newest one; only slots with a later look
        seen: set = set()
        for v, t in zip(vs, tables):
            fresh = t[~t["start"].isin(seen)]
            seen.update(t["start"])
            if v.seen_at < fetches[-1] and len(fresh):
                d = compare(fresh, newest)
                for col, rows in d[d["delta"].notna()].groupby("column"):
                    first_vs_newest[(area, col)].add(rows)

        # what each fetch but the last one had, vs the newest version. per fetch, not per
        # day: two fetches on one day can straddle a correction (Chugoku, 2026-12-11)
        diffs = {}
        for f in (f for f in fetches[:-1] if f >= min(v.seen_at for v in vs)):
            i = max(i for i, v in enumerate(vs) if v.seen_at <= f)
            if i not in diffs:
                d = compare(tables[i], newest)
                diffs[i] = d[d["delta"].notna()]
            day = _jst_day(f)
            ages = diffs[i]["date"].map({x: bucket((day - x).days) for x in diffs[i]["date"].unique()})
            for (col, b), rows in diffs[i].groupby([diffs[i]["column"], ages]):
                by_age[(area, col, b)].add(rows)

    for area, info in areas_out.items():
        info["delay"] = _delay(fetches, newest_slots[area], pd.Timestamp(info["first_snapshot"]))
        info["columns"] = {c: first_vs_newest[(area, c)].row() for c in gp.VALUE_COLUMNS if (area, c) in first_vs_newest}
        info["by_age"] = {c: {b: by_age[(area, c, b)].row() for b in BUCKETS if (area, c, b) in by_age}
                          for c in gp.VALUE_COLUMNS if (area, c, BUCKETS[0]) in by_age
                          or any((area, c, b) in by_age for b in BUCKETS)}
        info["blanks"] = {c: blanks[(area, c)] for c in gp.VALUE_COLUMNS if (area, c) in blanks}

    return {
        "settle_days": SETTLE_DAYS,
        "fetches": [f.isoformat() for f in fetches],
        "areas": areas_out,
        "settled_check": _settled_check(by_age),
        "events": sorted(events, key=lambda e: (e["seen_at"], e["area"], e["file"])),
        "slots_removed": gone,
        "provisional_months": _provisional(hist, raw),
        "went_final": went_final,
    }


def _recent(name: str, hist: dict, area: str) -> bool:
    return name in sorted(n for a, n in hist if a == area)[-2:]


def _delay(fetches: list, newest: list, first: pd.Timestamp) -> dict:
    """At each fetch since the area's first: hours between the end of the newest
    half hour we had and the fetch. A fetch that left the file unchanged counts
    too (the delay grew)."""
    rows = []
    for f in (f for f in fetches if f >= first):
        ends = [end for seen, end in newest if seen <= f]
        if ends:
            rows.append((f - max(ends).tz_convert("UTC")).total_seconds() / 3600)
    if not rows:
        return {}
    s = pd.Series(rows)
    newest_end = max(end for _, end in newest)
    return {"fetches": len(rows), "min_hours": round(float(s.min()), 1), "median_hours": round(float(s.median()), 1),
            "max_hours": round(float(s.max()), 1), "newest_slot_end": newest_end.strftime("%Y-%m-%d %H:%M")}


def _settled_check(by_age: dict) -> dict:
    """What still changed at D+SETTLE_DAYS or later, per target column, all areas together
    and the worst area."""
    late = [b for b in BUCKETS if b not in [f"D+{k}" for k in range(SETTLE_DAYS)]]
    out = {}
    for col in TARGETS:
        total = _Tally()
        per_area: dict[str, _Tally] = {}
        for (area, c, b), t in by_age.items():
            if c != col or b not in late:
                continue
            for tally in (total, per_area.setdefault(area, _Tally())):
                for f in ("n", "nonzero", "changed", "abs_sum", "net_sum", "level"):
                    setattr(tally, f, getattr(tally, f) + getattr(t, f))
                tally.max = max(tally.max, t.max)
        if total.n:
            worst = max(sorted(per_area), key=lambda a: per_area[a].row()["abs_share"] or 0)
            row = total.row()
            row["worst_area"] = worst if per_area[worst].changed else None
            row["worst_area_abs_share"] = per_area[worst].row()["abs_share"]
            out[col] = row
    return out


def _provisional(hist: dict, raw: Path) -> list[dict]:
    """For areas that do mark months final: the months that aren't yet, and how far
    supply_total and demand still disagree there. On final months they're equal,
    so this gap is a revision that hasn't happened yet."""
    out = []
    for area in sorted({a for a, _ in hist}):
        newest = {n: vs[-1] for (a, n), vs in sorted(hist.items()) if a == area}
        flags = {}
        for n, v in newest.items():
            data = version_bytes(v, raw)
            flags[n] = any("確報" in c for c in gp._decode(data).splitlines()[0].split(","))
        if not any(flags.values()):
            continue
        for n in (n for n, f in flags.items() if not f):
            t = read_version(newest[n], raw)
            gap = (t["supply_total_mw"] - t["demand_mw"]).abs()
            out.append({"area": area, "file": n, "slots": len(t), "slots_gap_over_2mw": int((gap > 2).sum()),
                        "max_gap_mw": round(float(gap.max()), 1) if len(t) else None})
    return out


# ---------------------------------------------------------------- report

def _p(x: float | None, places: int = 1) -> str:
    return "–" if x is None else f"{x * 100:.{places}f}%"


def _when(iso: str) -> str:
    return pd.Timestamp(iso).tz_convert(gp.JST).strftime("%Y-%m-%d %H:%M")


def report_md(rep: dict) -> str:
    """The report as markdown (generated; edit the code, not the file)."""
    areas, f = rep["areas"], rep["fetches"]
    L = ["# provisional vs final: how much the published values change", "",
         "_generated by `python -m kaze.grid.revisions` from the git history of `data/grid/raw/`; "
         "don't edit by hand. full numbers in `data/grid/revisions.json`._", "",
         f"{len(f)} fetches that brought new data, {_when(f[0])} → {_when(f[-1])} JST. "
         f"{sum(a['files_changed'] for a in areas.values())} of {sum(a['files'] for a in areas.values())} "
         "monthly files changed at least once in that time. it's a short window that grows with every fetch, so read "
         "these as what has been seen so far, not as a limit.", "",
         "**D+k** is the value as we had it at a fetch k days after the slot's date (JST). **changed** means that "
         "number differs from the newest version. new slots aren't changes. each fetch is one look at each slot, so one "
         "corrected slot counts once for every earlier look. files that never changed aren't in the counts.", "",
         "## the rule the models follow", ""]
    L += [f"{i}. {r}" for i, r in enumerate(RULES, 1)]

    L += ["", f"### check: what still changed at D+{rep['settle_days']} or later", "",
          "`relative size` is Σ|change| ÷ Σ|newest value|, all areas together.", "",
          "| column | looks | of which not 0 MW | changed | share | mean abs MW | max MW | relative size | worst area |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for c, r in rep["settled_check"].items():
        worst = r["worst_area"]
        worst = f"{worst} {areas[worst]['name']} ({_p(r['worst_area_abs_share'], 3)})" if worst else "none changed"
        L.append(f"| `{c}` | {r['compared']:,} | {r['nonzero']:,} | {r['changed']:,} | {_p(r['changed_share'], 2)} | {r['mean_abs_mw']:g} "
                 f"| {r['max_abs_mw']:g} | {_p(r['abs_share'], 3)} | {worst} |")

    flips = [i["columns"]["solar_curtailed_mw"] for i in areas.values() if "solar_curtailed_mw" in i["columns"]]
    L += ["", f"whether a half hour had any solar curtailment at all, first number vs newest: {sum(r['flipped'] for r in flips):,} "
          f"of {sum(r['compared'] for r in flips):,} slots flipped ({sum(r['nonzero'] for r in flips):,} have any now)."]

    L += ["", "## how late each area is", "",
          "hours from the end of the newest half hour we had to the moment we fetched, over every fetch.", "",
          "| area | first snapshot (JST) | fetches | min h | median h | max h | newest half hour ends |",
          "|---|---|---:|---:|---:|---:|---|"]
    for a, i in areas.items():
        d = i["delay"]
        L.append(f"| {a} {i['name']} | {_when(i['first_snapshot'])} | {d.get('fetches', 0)} | {d.get('min_hours', '–')} "
                 f"| {d.get('median_hours', '–')} | {d.get('max_hours', '–')} | {d.get('newest_slot_end', '–')} |")

    L += ["", "## which columns move", "",
          "the first number we recorded for a slot vs the newest one. at most the six columns per area that moved most; "
          "the rest are in the json. `net` shows the direction: near zero means corrections go both ways.", "",
          "| area | column | compared | changed | mean abs MW | net MW | max MW | relative size |",
          "|---|---|---:|---:|---:|---:|---:|---:|"]
    quiet = []
    for a, i in areas.items():
        moved = {c: r for c, r in i["columns"].items() if r["changed"]}
        if not moved:
            quiet.append(f"{a} {i['name']}" + ("" if i["files_changed"] else " (no file changed)"))
        for c, r in sorted(moved.items(), key=lambda kv: -kv[1]["mean_abs_mw"])[:6]:
            L.append(f"| {a} {i['name']} | `{c}` | {r['compared']:,} | {_p(r['changed_share'])} | {r['mean_abs_mw']:g} "
                     f"| {r['net_mean_mw']:+g} | {r['max_abs_mw']:g} | {_p(r['abs_share'], 2)} |")
    if quiet:
        L += ["", f"no recorded number has changed in: {', '.join(quiet)}."]

    L += ["", "## how long they keep moving", "",
          "share of values that differ from the newest version, and the largest difference in MW.", "",
          "| area | column | " + " | ".join(BUCKETS) + " |", "|---|---|" + "---:|" * len(BUCKETS)]
    for a, i in areas.items():
        for c in TARGETS:
            ages = i["by_age"].get(c, {})
            if any(r["changed"] for r in ages.values()):
                cells = [f"{_p(ages[b]['changed_share'])} / {ages[b]['max_abs_mw']:g}" if b in ages else "–" for b in BUCKETS]
                L.append(f"| {a} {i['name']} | `{c}` | " + " | ".join(cells) + " |")

    late = [e for e in rep["events"] if e["reaches_back_days"] >= rep["settle_days"]]
    L += ["", f"## fetches that changed days at least {rep['settle_days']} days old", ""]
    if late:
        L += ["newest 20.", "", "| fetched (JST) | area | file | slots | back to | days back | largest change |",
              "|---|---|---|---:|---|---:|---|"]
        for e in late[::-1][:20]:
            L.append(f"| {_when(e['seen_at'])} | {e['area']} {areas[e['area']]['name']} | {e['file']} | {e['slots_changed']} "
                     f"| {e['oldest_day']} | {e['reaches_back_days']} | {e['max_abs_mw']:g} MW `{e['max_column']}`, {e['max_slot']} |")
    else:
        L.append("none so far.")

    L += ["", "## provisional → final", ""]
    if rep["provisional_months"]:
        L += ["only these areas mark months as final (確報). on a final month supply total = demand; on the months below "
              "it isn't yet, so at least one of the two should still change when the month goes final.", "",
              "| area | file | slots | supply total and demand over 2 MW apart | largest gap MW |", "|---|---|---:|---:|---:|"]
        L += [f"| {p['area']} {areas[p['area']]['name']} | {p['file']} | {p['slots']:,} | {p['slots_gap_over_2mw']:,} "
              f"| {p['max_gap_mw']:g} |" for p in rep["provisional_months"]]
    else:
        L.append("no area with files marks months final right now, or every month is final.")
    L += ["", *[f"- {g['area']} {g['file']} went final at {_when(g['seen_at'])} JST: {g['slots_changed']:,} slots changed"
                + (", largest change per column: " + ", ".join(f"`{c}` {x:g} MW" for c, x in g["columns"].items())
                   if g["columns"] else "") for g in rep["went_final"]]] if rep["went_final"] else [
        "", "no month has gone from provisional to final since the snapshots started, so the size of that step "
        "isn't measured yet."]

    notes = [f"- {a} {i['name']} `{c}`: {n['filled']:,} blanks filled, {n['blanked']:,} numbers blanked"
             for a, i in areas.items() for c, n in i["blanks"].items()]
    notes += [f"- {g['area']} {g['file']}: {g['slots']} slots removed ({_when(g['seen_at'])} JST)" for g in rep["slots_removed"]]
    if notes:
        L += ["", "## blanks and removed slots", "",
              "not counted as changes. a whole column going from blank to filled means the operator added it.", "", *notes]
    zipped = [e for e in rep["events"] if "older_copy" in e]
    if zipped:
        L += ["", "## differences between a yearly zip and the monthly csv", "",
              "Chubu keeps older months in yearly zips. when the zip's copy of a month differs from the csv, the "
              "numbers changed between the moment the operator packed the zip and our download of the csv, even if both "
              "reached us on the same day. *which columns move* counts such a pair as a first and a newest number; *how "
              "long they keep moving* doesn't, because it only looks at the newest numbers we held at each fetch.", "",
              "| file | zip packed (JST) | csv recorded (JST) | slots that differ | columns | largest difference |",
              "|---|---|---|---:|---|---|"]
        L += [f"| {e['area']} {e['file']} | {_when(e['older_copy_packed'])} | {_when(e['seen_at'])} | {e['slots_changed']} "
              f"| {', '.join(f'`{c}`' for c in e['columns'])} | {e['max_abs_mw']:g} MW `{e['max_column']}`, "
              f"{e['max_slot']} |" for e in zipped]
    L += ["", "not covered: Okinawa (no files)."]
    return "\n".join(L) + "\n"


def _dumps(x, depth: int = 0) -> str:
    """JSON with one row per line: a dict or list without nested ones stays on one
    line, so the daily diff shows rows, not single numbers."""
    items = list(x.values()) if isinstance(x, dict) else x if isinstance(x, list) else []
    nested = any(isinstance(i, dict) or (isinstance(i, list) and depth < 2) for i in items)
    if not nested:
        return json.dumps(x, ensure_ascii=False)
    pad = " " * (depth + 1)
    body = [f"{pad}{json.dumps(k, ensure_ascii=False)}: {_dumps(v, depth + 1)}" for k, v in x.items()] \
        if isinstance(x, dict) else [pad + _dumps(v, depth + 1) for v in x]
    ends = "{}" if isinstance(x, dict) else "[]"
    return ends[0] + "\n" + ",\n".join(body) + "\n" + " " * depth + ends[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="How much the published grid data changes after it's first recorded.")
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-md", type=Path, default=OUT_MD)
    ap.add_argument("--seen-at", help="when uncommitted files were downloaded, ISO with timezone (default: now)")
    args = ap.parse_args(argv)
    rep = build(args.raw, args.seen_at)
    args.out_json.write_text(_dumps(rep) + "\n", encoding="utf-8")
    args.out_md.write_text(report_md(rep), encoding="utf-8")
    print(f"wrote {args.out_json}\nwrote {args.out_md}")
    print(f"{len(rep['fetches'])} fetches with new data, {len(rep['events'])} files × fetches with changed numbers")
    for c, r in rep["settled_check"].items():
        print(f"still changing at D+{rep['settle_days']} or later: {c:<20} {_p(r['changed_share'])} of values, "
              f"max {r['max_abs_mw']:g} MW, relative size {_p(r['abs_share'], 3)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
