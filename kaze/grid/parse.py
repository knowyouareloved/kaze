"""Parse the area supply-and-demand files (エリア需給実績) into one tidy,
validated half-hour table.

Input: the monthly Shift-JIS CSVs that `kaze.grid.fetch` keeps byte for byte
under `data/grid/raw/<area>/`. Output: a pandas DataFrame with one row per
30-minute slot and one column per quantity, in MW (30-minute averages).

What the real Kyushu files look like (checked on every file 2024-03 → 2026-12,
see `data/grid/FORMAT.md`):

- row 1 is a banner: `単位[MW平均]`, then `供給力(確報)` (final) or just
  `供給力` (provisional). row 2 is the header. data starts on row 3.
- `DATE` is `YYYYMMDD`, except 2025-12 which uses `YYYY/M/D`.
- `TIME` is the **end** of the slot: `0:30` is 00:00-00:30, and the last slot
  of the day is written `24:00` or `24:00:00`. So a day has 48 rows.
- the columns are not fixed: files from 2026-04 to 2026-10 have two extra
  columns (火力出力制御量, バイオマス出力制御量), the files from 2026-11 don't.
  So columns are matched **by header name**, never by position, and an
  unknown header is an error rather than something we quietly drop.
- some files quote every field, some don't. Full-width brackets and letters
  in the header (`火力（ＬＮＧ）`) are normalised with NFKC before matching.
- other areas use the same file name and (as far as the operators' pages
  say) the same layout, but the demand header may carry the area's name:
  Tokyo's page calls it `東京エリア需要`. `<area name>エリア需要` is accepted
  when the name matches the file's area code (AREA_NAMES_JA); anything else
  unknown is still an error. Day 05 only checked this against the pages,
  not real files from other areas; see data/grid/FORMAT.md.
- the other areas (checked on their committed files on 2026-12-11, day 06)
  differ in three ways, all handled here and written down in FORMAT.md:
  TIME is the slot **start** (`0:00` … `23:30`) everywhere except Kyushu
  (AREA_TIME_LABEL; each file's own times must agree with it), Tokyo's files
  are UTF-8 for 2024-02 → 2026-06 (tried first, strictly, before cp932), and some files
  have blank cells: rows where every value is blank are future slots of the
  current month and are dropped; single blank cells are kept as NaN.
- solar and wind are **after** curtailment; the 出力制御量 columns are what
  was switched off. potential solar = solar_mw + solar_curtailed_mw.
- the supply side balances exactly:

      supply_total = sum(generation incl. storage and その他) - interconnector

  so `interconnector_mw` (連系線) is **positive when power leaves the area**
  (export) and negative for import. the curtailment columns are not part of
  the sum: they were never generated.

Run it on the committed files:

    python -m kaze.grid.parse data/grid/raw/09
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.errors import KazeError

JST = "Asia/Tokyo"
SLOTS_PER_DAY = 48

# Japanese header (after NFKC) -> tidy column name. MW averages throughout.
COLUMNS: dict[str, str] = {
    "エリア需要": "demand_mw",
    "原子力": "nuclear_mw",
    "火力(LNG)": "thermal_lng_mw",
    "火力(石炭)": "thermal_coal_mw",
    "火力(石油)": "thermal_oil_mw",
    "火力(その他)": "thermal_other_mw",
    "火力出力制御量": "thermal_curtailed_mw",
    "水力": "hydro_mw",
    "地熱": "geothermal_mw",
    "バイオマス": "biomass_mw",
    "バイオマス出力制御量": "biomass_curtailed_mw",
    "太陽光発電実績": "solar_mw",
    "太陽光出力制御量": "solar_curtailed_mw",
    "風力発電実績": "wind_mw",
    "風力出力制御量": "wind_curtailed_mw",
    "揚水": "pumped_hydro_mw",
    "蓄電池": "battery_mw",
    "連系線": "interconnector_mw",
    "その他": "other_mw",
    "合計": "supply_total_mw",
}
# area code -> the area's name as operators write it in front of エリア需要
AREA_NAMES_JA: dict[str, str] = {
    "01": "北海道", "02": "東北", "03": "東京", "04": "中部", "05": "北陸",
    "06": "関西", "07": "中国", "08": "四国", "09": "九州", "10": "沖縄",
}

# every file must have these; the rest are optional (NaN when a file lacks them)
REQUIRED = [
    "demand_mw", "nuclear_mw", "thermal_lng_mw", "thermal_coal_mw",
    "thermal_oil_mw", "thermal_other_mw", "hydro_mw", "geothermal_mw",
    "biomass_mw", "solar_mw", "solar_curtailed_mw", "wind_mw",
    "wind_curtailed_mw", "pumped_hydro_mw", "battery_mw", "interconnector_mw",
    "other_mw", "supply_total_mw",
]
VALUE_COLUMNS = list(COLUMNS.values())
CURTAILED = [c for c in VALUE_COLUMNS if c.endswith("_curtailed_mw")]
# what adds up to supply_total (interconnector is subtracted, see module doc)
SUPPLY_PARTS = [
    c for c in VALUE_COLUMNS
    if c not in CURTAILED and c not in ("demand_mw", "interconnector_mw", "supply_total_mw")
]
OUTPUT_COLUMNS = ["start", "date", "slot", "area", "final", "source_file", *VALUE_COLUMNS]

# how each area's TIME column labels a slot: "end" means 0:30 … 24:00 (slot
# 00:00-00:30 is written 0:30), "start" means 0:00 … 23:30. checked on every
# committed file on 2026-12-11 (data/grid/FORMAT.md). Okinawa (10) has no
# files yet, so it is not listed: its files must show the convention themselves.
AREA_TIME_LABEL: dict[str, str] = {
    "01": "start", "02": "start", "03": "start", "04": "start", "05": "start",
    "06": "start", "07": "start", "08": "start", "09": "end",
}
# the sign of 連系線 as published. Kyushu writes export as positive
# (合計 = generation − 連系線); the other eight areas with files write import as
# positive (合計 = generation + 連系線), checked on every committed row on
# 2026-12-11 (residual 0 MW, Hokuriku ±3 MW rounding). The tidy column
# `interconnector_mw` is always **positive = export**: import-positive areas
# are flipped on parse. Okinawa (10) isn't listed: no files, maybe no link.
AREA_INTERCONNECTOR_SIGN: dict[str, str] = {
    "01": "import", "02": "import", "03": "import", "04": "import", "05": "import",
    "06": "import", "07": "import", "08": "import", "09": "export",
}
# required columns that some operators leave blank (Shikoku: no geothermal
# plant, その他 and 蓄電池 often empty). blank stays NaN and is a warning, not
# an error; the balance check counts it as 0 and still has to hold.
MAY_BE_BLANK = ["geothermal_mw", "battery_mw", "other_mw"]

_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::00)?$")
_DATE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$|^(\d{4})(\d{2})(\d{2})$")


class ParseError(KazeError, ValueError):
    """The file isn't in the format this parser knows. Fails loudly on purpose."""


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def _minutes(text: str) -> int:
    m = _TIME.match(text.strip())
    if not m or int(m.group(2)) > 59:
        raise ParseError(f"unexpected TIME {text!r}")
    return int(m.group(1)) * 60 + int(m.group(2))


def slot_from_time(text: str, label: str = "end") -> int:
    """TIME -> slot index 0..47.

    label="end" (Kyushu): '0:30' -> 0, '24:00(:00)' -> 47.
    label="start" (the other areas): '0:00' or '00:00' -> 0, '23:30' -> 47."""
    minutes = _minutes(text)
    if label == "end":
        if minutes % 30 or not 30 <= minutes <= 24 * 60:
            raise ParseError(f"TIME {text!r} is not a 30-minute slot end between 0:30 and 24:00")
        return minutes // 30 - 1
    if label == "start":
        if minutes % 30 or not 0 <= minutes <= 23 * 60 + 30:
            raise ParseError(f"TIME {text!r} is not a 30-minute slot start between 0:00 and 23:30")
        return minutes // 30
    raise ValueError(f"label must be 'start' or 'end', not {label!r}")


def time_label(times: list[str], area: str = "", source_file: str = "") -> str:
    """Work out whether a file's TIME column is slot start or slot end from
    the times themselves: a 0:00 only exists as a start, a 24:00 only as an
    end. If the area's convention is known (AREA_TIME_LABEL), the file must
    agree with it, so an operator changing its format fails loudly instead
    of shifting every value by 30 minutes."""
    mins = {_minutes(t) for t in dict.fromkeys(times)}
    seen = {"start"} if 0 in mins else set()
    if 24 * 60 in mins:
        seen.add("end")
    known = AREA_TIME_LABEL.get(area)
    name = source_file or "file"
    if len(seen) == 2:
        raise ParseError(f"{name}: TIME has both 0:00 and 24:00, can't tell slot start from end")
    if seen and known and seen != {known}:
        raise ParseError(f"{name}: TIME looks like slot {seen.pop()} but area {area} "
                         f"is documented as slot {known} (AREA_TIME_LABEL)")
    if seen:
        return seen.pop()
    if known:
        return known
    raise ParseError(f"{name}: can't tell whether TIME is slot start or end "
                     f"(no 0:00 or 24:00 row, area {area!r} not in AREA_TIME_LABEL)")


def date_from_text(text: str) -> dt.date:
    """'20240301' or '2025/12/1' -> date. (2025-12 is the one file so far that
    uses slashes, without zero padding.)"""
    m = _DATE.match(text.strip())
    if not m:
        raise ParseError(f"unexpected DATE {text!r}")
    y, mo, d = (int(g) for g in (m.groups()[:3] if m.group(1) else m.groups()[3:]))
    try:
        return dt.date(y, mo, d)
    except ValueError:
        raise ParseError(f"unexpected DATE {text!r}") from None


def column_name(header: str, area: str = "") -> str | None:
    """Japanese header (already NFKC-normalised) -> tidy column name, or None
    if unknown. `<area name>エリア需要` (e.g. 東京エリア需要) is demand, but only
    for that area: a Tokyo demand column in a Kyushu file is unknown, not
    silently accepted."""
    if header in COLUMNS:
        return COLUMNS[header]
    if header.endswith("エリア需要"):
        prefix = header[: -len("エリア需要")]
        if prefix and AREA_NAMES_JA.get(area) == prefix:
            return "demand_mw"
    return None


def _decode(data: bytes) -> str:
    """UTF-8 (Tokyo, 2024-02 → 2026-06; with or without BOM) or Shift-JIS/cp932.

    UTF-8 is tried first and strictly: UTF-8 Japanese can decode as cp932
    without an error and turn into mojibake, while real Shift-JIS Japanese
    almost never happens to be valid UTF-8."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp932")  # Shift-JIS as Windows writes it
    except UnicodeDecodeError as e:
        raise ParseError(f"neither UTF-8 nor Shift-JIS/cp932: {e}") from None


def number(cell: str) -> float:
    """A cell -> MW. Blank is NaN and "1,234" is 1234. Python's float() also
    reads "nan", "inf" and "1_000"; an operator never means those, so they are
    a ValueError here instead of a gap or a number."""
    text = cell.strip().replace(",", "")
    if not text:
        return float("nan")
    value = float(text)
    if "_" in text or not np.isfinite(value):
        raise ValueError(f"not a published number: {cell!r}")
    return value


def number_column(cells: Sequence[str]) -> tuple[np.ndarray, int | None]:
    """A whole column of cells through `number`, plus the position of the first
    cell that isn't one (None if all are).

    Almost every column is plain digits, and then one pass of float() over it
    is enough. Only a column where that fails, or gives something `number`
    would refuse, is read cell by cell."""
    try:
        values = np.fromiter(map(float, cells), dtype="float64", count=len(cells))
        if np.isfinite(values).all() and "_" not in "".join(cells):
            return values, None
    except ValueError:
        pass
    values = np.full(len(cells), np.nan)
    for k, cell in enumerate(cells):
        try:
            values[k] = number(cell)
        except ValueError:
            return values, k
    return values, None


def parse_bytes(data: bytes, area: str = "09", source_file: str = "",
                month: tuple[int, int] | None = None) -> pd.DataFrame:
    """One monthly file's raw bytes -> tidy DataFrame (see module doc).
    If `month` is given, every row must fall in that (year, month)."""
    # splitlines: Kansai has files with bare CR line endings
    rows = [r for r in csv.reader(_decode(data).splitlines()) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ParseError(f"{source_file or 'file'}: fewer than two rows")
    banner, header = [_norm(c) for c in rows[0]], [_norm(c) for c in rows[1]]
    if not banner or "MW" not in banner[0]:
        raise ParseError(f"{source_file or 'file'}: first row isn't the 単位[MW平均] banner: {rows[0]!r}")
    final = any("確報" in c for c in banner)
    if header[:2] != ["DATE", "TIME"]:
        raise ParseError(f"{source_file or 'file'}: header doesn't start DATE,TIME: {rows[1][:3]!r}")
    names = [n for n in (column_name(h, area) for h in header[2:]) if n is not None]
    unknown = [h for h in header[2:] if column_name(h, area) is None]
    if unknown:
        raise ParseError(f"{source_file or 'file'}: unknown column(s) {unknown} for area {area!r}; "
                         "add them to COLUMNS")
    if len(set(names)) != len(names):
        raise ParseError(f"{source_file or 'file'}: duplicate columns in header")
    missing = [c for c in REQUIRED if c not in names]
    if missing:
        raise ParseError(f"{source_file or 'file'}: missing required column(s) {missing}")

    body = []
    for i, r in enumerate(rows[2:], start=3):
        if len(r) != len(header):
            raise ParseError(f"{source_file or 'file'} row {i}: {len(r)} fields, header has {len(header)}")
        if all(not c.strip() for c in r[2:]):
            continue  # a future slot of the current month: date and time, no values yet
        body.append((i, r))
    label = time_label([r[1] for _, r in body], area, source_file) if body else "end"

    # read column by column (a month has about 1,500 rows but only 31 dates and
    # 48 times, so each distinct text is parsed once). `problems` keeps
    # (row, column, message) so that the error raised is the first one in
    # reading order, as if the file had been read cell by cell.
    problems: list[tuple[int, int, str]] = []
    row_of = [i for i, _ in body]
    columns = list(zip(*(r for _, r in body))) or [()] * len(header)
    days: dict[str, dt.date] = {}
    for text in dict.fromkeys(columns[0]):
        at = row_of[columns[0].index(text)]
        try:
            days[text] = day = date_from_text(text)
        except ParseError as e:
            problems.append((at, 0, str(e)))
            continue
        if month is not None and (day.year, day.month) != month:
            problems.append((at, 0, f"{day} is outside the file's month {month[0]}-{month[1]:02d}"))
    slots: dict[str, int] = {}
    for text in dict.fromkeys(columns[1]):
        try:
            slots[text] = slot_from_time(text, label)
        except ParseError as e:
            problems.append((row_of[columns[1].index(text)], 1, str(e)))
    values: dict[str, np.ndarray] = {}
    for j, (name, cells) in enumerate(zip(names, columns[2:]), start=2):
        values[name], bad = number_column(cells)
        if bad is not None:
            problems.append((row_of[bad], j, f"{name} is not a number: {cells[bad].strip().replace(',', '')!r}"))
    if problems:
        i, _, what = min(problems)
        raise ParseError(f"{source_file or 'file'} row {i}: {what}")

    df = pd.DataFrame({"date": pd.Series([days[t] for t in columns[0]], dtype=object),
                       "slot": np.array([slots[t] for t in columns[1]], dtype="int64"), **values})
    for c in VALUE_COLUMNS:
        if c not in df:
            df[c] = float("nan")  # column not published in this file
    df["start"] = (pd.to_datetime(df["date"]) + pd.to_timedelta(df["slot"].astype(int) * 30, unit="min")
                   ).dt.tz_localize(JST)
    df["slot"] = df["slot"].astype(int)
    if AREA_INTERCONNECTOR_SIGN.get(area) == "import":
        df["interconnector_mw"] = -df["interconnector_mw"]  # tidy: positive = export
    df["area"] = area
    df["final"] = final
    df["source_file"] = source_file
    return df[OUTPUT_COLUMNS].sort_values("start").reset_index(drop=True)


def parse_file(path: str | Path, area: str | None = None) -> pd.DataFrame:
    """Parse one file. Area and month come from a name like
    `eria_jukyu_YYYYMM_NN.csv`; rows outside that month are an error."""
    path = Path(path)
    m = re.search(r"_(\d{4})(\d{2})_(\d{2})\.csv$", path.name)
    month = (int(m.group(1)), int(m.group(2))) if m else None
    if area is None:
        area = m.group(3) if m else ""
    return parse_bytes(path.read_bytes(), area=area, source_file=path.name, month=month)


_MONTHLY_NAME = re.compile(r"^eria_jukyu_(\d{4})(\d{2})_(\d{2})\.csv$")
_YEARLY_ZIP = re.compile(r"^eria_jukyu_\d{4}\.zip$")


def _packed_on(folder: Path) -> dict[str, dt.date]:
    """Monthly csv name -> the newest day (the operator's clock) on which one of
    the folder's yearly zips was packed with it."""
    import zipfile

    out: dict[str, dt.date] = {}
    for z in folder.glob("eria_jukyu_*.zip"):
        if not _YEARLY_ZIP.match(z.name):
            continue
        try:
            with zipfile.ZipFile(z) as zf:
                for info in zf.infolist():
                    day = dt.date(*info.date_time[:3])
                    out[info.filename] = max(day, out.get(info.filename, day))
        except (zipfile.BadZipFile, OSError, ValueError):
            continue  # whoever reads the zip itself reports it
    return out


def current_csvs(folder: str | Path) -> set[str]:
    """The names of the monthly csvs in an area's folder that are its newest
    copy of their month.

    For most areas that is all of them: every month is downloaded again every
    day. Chubu's server only keeps the newest two months as csvs
    (`kaze.grid.fetch.AREAS`, `window`), so an older csv on disk was last
    refreshed before its month left that window, while the yearly zip with the
    same month goes on being corrected.

    Leaving the window isn't enough, though: the zip is only packed about once a
    month. On 2 january 2027 november's csv stops being refreshed, but until the
    next packing the zip still holds the november of 2 december, from before
    Chubu's correction. So the zip's copy counts as newer only if it was packed
    after the csv's last possible refresh:

        month 2026-11, window 2 -> refreshed until 2026-12-31 -> a zip packed from 2027-01-01 on wins
    """
    from kaze.grid.fetch import AREAS

    folder = Path(folder)
    names = sorted(p.name for p in folder.glob("eria_jukyu_*.csv") if _MONTHLY_NAME.match(p.name))
    window = AREAS[folder.name].window if folder.name in AREAS else None
    if window is None or len(names) <= window:
        return set(names)
    packed = _packed_on(folder)

    def replaced(name: str) -> bool:
        year, month = int(name[11:15]), int(name[15:17])
        left = year * 12 + month - 1 + window  # the month in which it wasn't refreshed any more
        return name in packed and packed[name] >= dt.date(left // 12, left % 12 + 1, 1)

    return {n for i, n in enumerate(names) if i >= len(names) - window or not replaced(n)}


def zip_members(folder: str | Path) -> list[tuple[Path, str]]:
    """(zip, member) for every monthly csv inside the folder's yearly zips
    (`eria_jukyu_YYYY.zip`, Chubu; day 14) whose month isn't also on disk as
    its own csv: the csv on disk is the newer download and wins. When two zips
    hold the same month, the later zip (by name) wins.

    v2: a csv on disk only wins while it is still being refreshed (`current_csvs`)."""
    import zipfile

    folder = Path(folder)
    on_disk = current_csvs(folder)
    chosen: dict[str, Path] = {}
    for z in sorted(p for p in folder.glob("eria_jukyu_*.zip") if _YEARLY_ZIP.match(p.name)):
        try:
            with zipfile.ZipFile(z) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile as e:
            raise ParseError(f"{z.name}: can't read the zip: {e}") from None
        for n in names:
            m = _MONTHLY_NAME.match(n)
            if m and m.group(3) == folder.name and n not in on_disk:
                chosen[n] = z
    return [(z, n) for n, z in sorted(chosen.items())]


def parse_member(zip_path: str | Path, member: str) -> pd.DataFrame:
    """Parse one monthly csv inside a yearly zip, exactly as if it were on disk."""
    import zipfile

    m = _MONTHLY_NAME.match(member)
    if not m:
        raise ParseError(f"{member}: not a monthly eria_jukyu file name")
    with zipfile.ZipFile(zip_path) as zf:
        data = zf.read(member)
    return parse_bytes(data, area=m.group(3), source_file=member, month=(int(m.group(1)), int(m.group(2))))


def parse_dir(folder: str | Path, pattern: str = "eria_jukyu_*.csv") -> pd.DataFrame:
    """Parse every monthly file in a folder into one table, oldest first.
    With the default pattern, the monthly csvs inside the folder's yearly zips
    are read too (`zip_members`)."""
    members = zip_members(folder) if pattern == "eria_jukyu_*.csv" else []
    from_zip = {n for _, n in members}
    files = [f for f in sorted(Path(folder).glob(pattern)) if f.name not in from_zip]
    if not files and not members:
        raise ParseError(f"no files matching {pattern} in {folder}")
    frames = [parse_file(f) for f in files] + [parse_member(z, n) for z, n in members]
    df = pd.concat(frames, ignore_index=True)
    return df.sort_values(["area", "start"]).reset_index(drop=True)


# ---------------------------------------------------------------- validation

@dataclass
class Report:
    """What `validate` found. Errors mean the table can't be trusted;
    warnings are real quirks of the published data, kept and counted."""
    rows: int = 0
    days: int = 0
    first: str = ""
    last: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_if_failed(self) -> None:
        if self.errors:
            raise ParseError("validation failed:\n  " + "\n  ".join(self.errors))

    def text(self) -> str:
        lines = [f"{self.rows} rows, {self.days} days, {self.first} → {self.last}",
                 f"errors: {len(self.errors)}", *[f"  ✗ {e}" for e in self.errors],
                 f"warnings: {len(self.warnings)}", *[f"  ! {w}" for w in self.warnings]]
        return "\n".join(lines)


def balance_residual(df: pd.DataFrame) -> pd.Series:
    """sum(generation) - interconnector - supply_total, per row (MW). 0 when the
    file balances; missing optional columns count as 0."""
    parts = df[SUPPLY_PARTS].fillna(0).sum(axis=1)
    return parts - df["interconnector_mw"] - df["supply_total_mw"]


def validate(df: pd.DataFrame, tol_mw: float = 2.0, rounding_mw: float = 3.0) -> Report:
    """Check the table the roadmap's day-04 way:

    - errors: duplicate slots; supply parts off from supply_total by more than
      `rounding_mw` (whole-MW rounding; Hokuriku has rows at exactly ±3 MW,
      reported as a warning above `tol_mw`); a day that isn't 48 slots (except the newest day
      of a provisional file, which is still being filled in); missing values in
      required columns (blank geothermal/battery/other is a warning); missing days; negative
      curtailment; on *final* data, supply_total != demand.
    - warnings: provisional rows where supply_total != demand (the operator
      fixes these when the month goes final); negative generation values.
    """
    rep = Report(rows=len(df))
    if df.empty:
        rep.errors.append("empty table")
        return rep
    rep.days = df.groupby(["area", "date"]).ngroups
    rep.first, rep.last = str(df["start"].min()), str(df["start"].max())

    dup = df.duplicated(["area", "date", "slot"])
    if dup.any():
        rep.errors.append(f"{int(dup.sum())} duplicate (area, date, slot) rows, e.g. "
                          f"{df.loc[dup, 'date'].iloc[0]}")

    counts = df.groupby(["area", "date"]).agg(n=("slot", "nunique"), final=("final", "all"),
                                              top=("slot", "max"))
    newest = counts.reset_index().groupby("area")["date"].transform("max").values
    is_newest = (counts.reset_index()["date"].values == newest)
    short = counts[(counts["n"] != SLOTS_PER_DAY)].copy()
    short_newest = short.index.isin(counts.index[is_newest])
    partial_ok = short_newest & ~short["final"].values & (short["n"].values == short["top"].values + 1)
    for (area, day), row in short[~partial_ok].iterrows():
        rep.errors.append(f"area {area} {day}: {row['n']} slots, expected {SLOTS_PER_DAY}")
    for (area, day), row in short[partial_ok].iterrows():
        rep.warnings.append(f"area {area} {day}: partial day, {row['n']} of {SLOTS_PER_DAY} slots "
                            "(newest provisional day, still being published)")

    for area, days in df.groupby("area")["date"]:
        have = pd.to_datetime(pd.Series(days.unique()))
        want = pd.date_range(have.min(), have.max(), freq="D")
        missing_days = want.difference(have)
        if len(missing_days):
            rep.errors.append(f"area {area}: {len(missing_days)} missing day(s) between "
                              f"{have.min().date()} and {have.max().date()}, e.g. {missing_days[0].date()}")

    for c in REQUIRED:
        n = int(df[c].isna().sum())
        if n and c in MAY_BE_BLANK:
            rep.warnings.append(f"{n} blank values in {c}, kept as NaN (counted as 0 in the balance)")
        elif n:
            rep.errors.append(f"{n} missing values in {c}")

    res = balance_residual(df).abs()
    bad = res > rounding_mw
    if bad.any():
        rep.errors.append(f"{int(bad.sum())} rows where generation - interconnector != supply_total "
                          f"(max |residual| {res.max():.0f} MW)")
    rounding = (res > tol_mw) & ~bad
    if rounding.any():
        rep.warnings.append(f"{int(rounding.sum())} rows where the balance is off by more than "
                            f"{tol_mw:.0f} but at most {rounding_mw:.0f} MW (rounding of whole-MW values)")

    for c in CURTAILED:
        neg = df[c] < 0
        if neg.any():
            rep.errors.append(f"{int(neg.sum())} negative values in {c}")

    gap = (df["supply_total_mw"] - df["demand_mw"]).abs()
    final_gap = gap[df["final"]] > tol_mw
    if final_gap.any():
        rep.errors.append(f"{int(final_gap.sum())} final rows where supply_total != demand "
                          f"(max {gap[df['final']].max():.0f} MW)")
    prov = ~df["final"]
    prov_gap = gap[prov] > tol_mw
    if prov_gap.any():
        rep.warnings.append(f"{int(prov_gap.sum())} of {int(prov.sum())} provisional rows where "
                            f"supply_total != demand (max {gap[prov].max():.0f} MW)")

    for c in ("solar_mw", "wind_mw", "nuclear_mw", "demand_mw"):
        neg = df[c] < 0
        if neg.any():
            rep.warnings.append(f"{int(neg.sum())} negative values in {c} "
                                f"(min {df.loc[neg, c].min():.0f} MW), kept as published")
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parse and validate area supply-and-demand files.")
    ap.add_argument("folder", help="e.g. data/grid/raw/09")
    args = ap.parse_args(argv)
    df = parse_dir(args.folder)
    rep = validate(df)
    print(rep.text())
    files = df.groupby("source_file")["final"].first()
    print(f"files: {len(files)} ({int(files.sum())} final, {int((~files).sum())} provisional)")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
