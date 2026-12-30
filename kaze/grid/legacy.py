"""Read the older, hourly area supply-and-demand files (roadmap day 14,
history backfill) into one tidy hourly table.

Before each operator switched to the 30-minute monthly files
(`eria_jukyu_YYYYMM_NN.csv`, `kaze.grid.parse`) around 2024-04, the same
エリア需給実績 were published as **hourly** values in a different file per
operator: Tokyo as one file per fiscal year (`area-YYYY.csv`, FY2016 →
FY2023), Hokkaido as quarterly files, Kansai as yearly files on another page,
Chubu as `YYYY_areabalance_current_term.csv`, and so on (what is known about
each area is in `data/grid/sources.json`, key "history", and in
`data/grid/BACKFILL.md`).

Only formats whose url and layout were checked on the operator's own page are
in `SOURCES` below and fetched by `kaze.grid.fetch`. Everything else is listed
as not read, not guessed.

What TEPCO's past-data page (area_jukyu_p-j.html, read 2026-12-20) says about
`area-YYYY.csv`:

- one file per fiscal year (April → March), one row per hour;
- `TIME` is the **start** of the hour ("対象期間（1時間）の開始時刻");
- the values are the energy of that hour (電力量, 1時間値), so a value in MWh
  is also the hour's average power in MW;
- columns DATE, TIME, 東京エリア需要, then 原子力, 火力, 水力, 地熱, バイオマス,
  太陽光発電実績, 太陽光出力制御量, 風力発電実績, 風力出力制御量, 揚水, 連系線, 合計;
- 揚水 is + for generation and − for pumping.

The page doesn't name the unit or show the file's first lines, and the build
machine can't download it, so this reader is strict instead of assuming:

- the header row is the row whose first two cells are DATE, TIME. Header
  cells may also sit one or two rows above it, or in one column-name row
  right below it: the real files (first seen 2026-12-21) put
  `DATE,TIME,東京エリア需要,供給力` over `,,,原子力,火力,…,合計`. The most
  specific known name at each position wins. An unknown column is an error.
- the unit must be stated in a `単位[...]` cell above the header: MWh or MW
  (×1), 万kWh or 万kW (×10), kWh or kW (×0.001). No unit, no table.
- the time convention is read from the file (a 0:00 only exists as a start, a
  24:00 only as an end) and must agree with the source's documented one.
- the sign of 連系線 is worked out from the arithmetic, the way day 06 found
  it for the 30-minute files: on rows with any interconnector flow, the
  generation must balance 合計 with one sign and not the other. The tidy
  `interconnector_mw` is positive = export, like the 30-minute table.

The tidy table (`HOURLY_COLUMNS`) has one row per hour; `resolution_min` is 60
for a value published per hour and 30 for an hour built from two published
half hours (`kaze.data.load_hourly`). Thermal is one column (`thermal_mw`)
because the old files don't split it by fuel.

    python -m kaze.grid.legacy data/grid/raw/03/area-2016.csv
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.grid import parse as gp

JST = gp.JST
HOURS_PER_DAY = 24


@dataclass(frozen=True)
class Source:
    """An older hourly format that was checked on the operator's own page."""
    area: str
    pattern: str        # file name regex; group 1 is the fiscal year
    name_template: str  # with {fy}
    url: str            # with {fy}
    first_fy: int
    last_fy: int
    time_label: str     # "start" or "end" of the hour, as documented
    page: str
    checked: str
    status: str = "verified"
    # v2: operators with other layouts (kaze.grid.legacy_formats) or a file per quarter
    layout: str = "date_and_time"
    quarters: tuple[int, ...] = ()  # () = one file per fiscal year; else {q} is in the templates
    era_until: int = 0              # up to this fiscal year {fy} is written H28, H29, … (the Heisei year)
    not_csv: tuple[tuple[int, int], ...] = ()  # (fiscal year, quarter) published in another file type, not fetched
    # day 24: an operator whose file names follow no one rule (Hokuriku: quarters, then months, and one
    # month named 201910_01) lists them here exactly as on its page; `url` then has {name} in it
    listed: tuple[str, ...] = ()
    per_run: int = 0  # new files asked for per run; 0 = kaze.grid.fetch.LEGACY_BUDGET

    def _fill(self, template: str, fy: int, q: int | None) -> str:
        return template.format(fy=f"H{fy - 1988}" if fy <= self.era_until else fy, q=q)

    def name(self, fy: int, q: int | None = None) -> str:
        return self._fill(self.name_template, fy, q)

    def file_url(self, fy: int, q: int | None = None) -> str:
        return self._fill(self.url, fy, q)

    def files(self) -> list[tuple[str, str]]:
        """(file name, url) of every older file kaze can read, oldest first."""
        if self.listed:
            return [(n, self.url.format(name=n)) for n in self.listed]
        return [(self.name(fy, q), self.file_url(fy, q)) for fy in range(self.first_fy, self.last_fy + 1)
                for q in (self.quarters or (None,)) if (fy, q) not in self.not_csv]


SOURCES: dict[str, Source] = {
    # TEPCO's past-data page lists area-2016.csv … area-2023.csv (2026-12-20);
    # from 2024-02 Tokyo publishes the 30-minute monthly files instead.
    "03": Source("03", r"^area-(\d{4})\.csv$", "area-{fy}.csv", "https://www.tepco.co.jp/forecast/html/images/area-{fy}.csv",
                 2016, 2023, "start", "https://www.tepco.co.jp/forecast/html/area_jukyu_p-j.html",
                 "2026-12-20"),
    # the three below: every url seen on the operator's page and real rows read on 2026-12-23
    # (all of them are listed in data/grid/sources.json); layouts in kaze/grid/legacy_formats.py
    "01": Source("01", r"^sup_dem_results_(\d{4})_([1-4])q\.csv$", "sup_dem_results_{fy}_{q}q.csv",
                 "https://www.hepco.co.jp/network/con_service/public_document/supply_demand_results/csv/"
                 "sup_dem_results_{fy}_{q}q.csv", 2016, 2023, "start",
                 "https://www.hepco.co.jp/network/con_service/public_document/supply_demand_results/index.html",
                 "2026-12-23", layout="date_once", quarters=(1, 2, 3, 4), not_csv=((2018, 2),)),
    "06": Source("06", r"^area_jyukyu_jisseki_(\d{4})\.csv$", "area_jyukyu_jisseki_{fy}.csv",
                 "https://www.kansai-td.co.jp/denkiyoho/area-performance/csv/area_jyukyu_jisseki_{fy}.csv",
                 2016, 2023, "start", "https://www.kansai-td.co.jp/denkiyoho/area-performance/past.html",
                 "2026-12-23", layout="date_time"),
    "09": Source("09", r"^area_jyukyu_jisseki_(H\d{2}|\d{4})_([1-4])Q\.csv$", "area_jyukyu_jisseki_{fy}_{q}Q.csv",
                 "https://www.kyuden.co.jp/td_area_jukyu/csv_area_jyukyu_jisseki/area_jyukyu_jisseki_{fy}_{q}Q.csv",
                 2016, 2023, "start", "https://www.kyuden.co.jp/td_area_jukyu/jukyu.html",
                 "2026-12-23", layout="date_time", quarters=(1, 2, 3, 4), era_until=2018),
}

# Hokuriku's archive page (area_jisseki.html, read 2026-12-30): 76 csv files, 2016-04 to 2024-03, one per
# quarter until 2018-09 and one per month after it, in the page's order. The page labels
# area_jisseki_rikuden201910_01.csv "2019年10月", like the months around it.
HOKURIKU_FILES: tuple[str, ...] = (
    *(f"area_jisseki_rikuden{y}{a:02d}_{a + 2:02d}.csv" for y, a in
      [(2016, 4), (2016, 7), (2016, 10), (2017, 1), (2017, 4), (2017, 7), (2017, 10), (2018, 1), (2018, 4), (2018, 7)]),
    *(f"area_jisseki_rikuden{y}{m:02d}{'_01' if (y, m) == (2019, 10) else ''}.csv"
      for y, m in [(2018 + (k + 9) // 12, (k + 9) % 12 + 1) for k in range(66)]),
)
SOURCES["05"] = Source(
    "05", r"^area_jisseki_rikuden(\d{4})(\d{2})(?:_\d{2})?\.csv$", "", "https://www.rikuden.co.jp/nw_jyukyudata/attach/{name}",
    2016, 2023, "start", "https://www.rikuden.co.jp/nw_jyukyudata/area_jisseki.html", "2026-12-30",
    layout="names_over_units", listed=HOKURIKU_FILES, per_run=26)

# old header (NFKC) -> tidy column. Thermal isn't split by fuel in these files.
COLUMNS: dict[str, str] = {
    "エリア需要": "demand_mw",
    "原子力": "nuclear_mw",
    "火力": "thermal_mw",
    "水力": "hydro_mw",
    "地熱": "geothermal_mw",
    "バイオマス": "biomass_mw",
    "太陽光発電実績": "solar_mw",
    "太陽光出力制御量": "solar_curtailed_mw",
    "風力発電実績": "wind_mw",
    "風力出力制御量": "wind_curtailed_mw",
    "揚水": "pumped_hydro_mw",
    "蓄電池": "battery_mw",
    "その他": "other_mw",
    "連系線": "interconnector_mw",
    "合計": "supply_total_mw",
}
VALUE_COLUMNS = list(dict.fromkeys(COLUMNS.values()))
REQUIRED = [c for c in VALUE_COLUMNS if c not in ("battery_mw", "other_mw")]
MAY_BE_BLANK = ["geothermal_mw", "battery_mw", "other_mw"]
CURTAILED = ["solar_curtailed_mw", "wind_curtailed_mw"]
SUPPLY_PARTS = [c for c in VALUE_COLUMNS
                if c not in CURTAILED and c not in ("demand_mw", "interconnector_mw", "supply_total_mw")]
HOURLY_COLUMNS = ["start", "date", "hour", "area", "resolution_min", "source_file", *VALUE_COLUMNS]

UNITS: dict[str, float] = {"MWh": 1.0, "MW": 1.0, "万kWh": 10.0, "万kW": 10.0, "kWh": 0.001, "kW": 0.001}
_UNIT = re.compile(r"単位\s*[\[(]\s*([^\])]+?)\s*[\])]")
BALANCE_MW = 3.0   # whole-unit rounding, scaled by the unit factor

# Hours an operator published with parts that don't add up to its own 合計, each one looked at by
# hand: file -> (hours by their start in JST, the largest gap seen in MW). They're kept as published
# and reported as a warning. BALANCE_MW stays the rule for every other hour and file, so a new
# mismatch, or a bigger one here, still stops the file.
#
# Hokkaido, 2022-03-31: nine daytime hours are off by 4 to 12 MW. 合計 equals エリア需要 in all nine,
# so one of the parts must be off; the file doesn't say which.
KNOWN_OFF_BALANCE: dict[str, tuple[frozenset[str], float]] = {
    "sup_dem_results_2021_4q.csv": (
        frozenset(f"2022-03-31 {h:02d}:00" for h in (6, 7, 8, 9, 10, 12, 13, 14, 15)), 12.0),
}
SIGN_SHARE = 0.99  # share of flowing rows that must balance with the chosen 連系線 sign


class ParseError(gp.ParseError):
    """An older file that isn't in the format this reader knows."""


def match(name: str, area: str) -> re.Match | None:
    """The file-name match if `name` is an older hourly file of `area`."""
    src = SOURCES.get(area)
    return re.match(src.pattern, name) if src else None


def unit_factor(rows: list[list[str]]) -> tuple[str, float]:
    """The unit stated in a 単位[...] cell (rows above the header) -> (unit, ×MW)."""
    for r in rows:
        for c in r:
            m = _UNIT.search(gp._norm(c))
            if m:
                unit = m.group(1).replace(" ", "")
                unit = re.sub(r"平均$", "", unit)  # 単位[MW平均] like the 30-minute files
                if unit not in UNITS:
                    raise ParseError(f"unknown unit {m.group(1)!r}; known: {sorted(UNITS)}")
                return unit, UNITS[unit]
    raise ParseError("no 単位[...] cell above the header, so the unit is unknown; not guessing")


def balance_tolerance(unit: str) -> float:
    """How far a row may be off balance, in MW. Values are rounded to whole
    units, so a file in 万kWh (10 MWh each) can be off by ten times as much."""
    return BALANCE_MW * max(UNITS[unit], 1.0)


def hour_from_time(text: str, label: str) -> int:
    """'0:00' -> 0 (start), '1:00' -> 0 (end), '24:00' -> 23 (end)."""
    minutes = gp._minutes(text)
    if minutes % 60:
        raise ParseError(f"TIME {text!r} is not on the hour")
    h = minutes // 60
    if label == "start" and 0 <= h <= 23:
        return h
    if label == "end" and 1 <= h <= 24:
        return h - 1
    raise ParseError(f"TIME {text!r} is not an hour {label} (start 0:00–23:00, end 1:00–24:00)")


def _subheader(row: list[str], area: str) -> bool:
    """True for a column-name row *below* DATE,TIME: its first two cells are
    blank and at least one cell is a known column name (TEPCO's real
    `area-YYYY.csv`: DATE,TIME,東京エリア需要,供給力 over ,,,原子力,火力,…)."""
    if any(gp._norm(c) for c in row[:2]):
        return False
    return any(column_name(gp._norm(c), area) for c in row[2:] if gp._norm(c))


def _header(rows: list[list[str]], area: str, name: str) -> tuple[int, list[str]]:
    """Index of the last header row and the tidy name of every value column.

    The header is the DATE,TIME row, plus up to two rows above it and one
    column-name row right below it (`_subheader`). At each position the most
    specific known name wins: the row below, then DATE,TIME, then the rows above."""
    at = next((i for i, r in enumerate(rows) if [gp._norm(c) for c in r[:2]] == ["DATE", "TIME"]), None)
    if at is None:
        raise ParseError(f"{name}: no header row starting DATE,TIME")
    below = at + 1 if at + 1 < len(rows) and _subheader(rows[at + 1], area) else None
    order = [*( [rows[below]] if below is not None else []), rows[at],
             *(rows[k] for k in range(at - 1, max(at - 3, -1), -1))]
    last = below if below is not None else at
    # a row's trailing blank cells don't count: the real 2019+ DATE row has 4
    # cells and the names live in the 15-cell row below it
    width = max(len(r) - next((i for i, c in enumerate(reversed(r)) if c.strip()), len(r))
                for r in order)
    names = []
    for j in range(2, width):
        found = None
        for r in order:
            cell = gp._norm(r[j]) if j < len(r) else ""
            n = column_name(cell, area) if cell else None
            if n:
                found = n
                break
        if found is None:
            shown = [gp._norm(rows[k][j]) for k in range(max(at - 2, 0), last + 1) if j < len(rows[k])]
            raise ParseError(f"{name}: unknown column {j + 1} {shown!r} for area {area!r}")
        names.append(found)
    if len(set(names)) != len(names):
        raise ParseError(f"{name}: duplicate columns in header")
    missing = [c for c in REQUIRED if c not in names]
    if missing:
        raise ParseError(f"{name}: missing required column(s) {missing}")
    return last, names


def column_name(header: str, area: str = "") -> str | None:
    if header in COLUMNS:
        return COLUMNS[header]
    if header.endswith("エリア需要") and gp.AREA_NAMES_JA.get(area) == header[: -len("エリア需要")]:
        return "demand_mw"
    return None


def interconnector_sign(df: pd.DataFrame, tol: float) -> str | None:
    """'export' if 合計 = generation − 連系線, 'import' if 合計 = generation + 連系線,
    judged on rows with flow; None if no row has flow. Raises if neither fits."""
    flow = df["interconnector_mw"].abs() > tol
    if not flow.any():
        return None
    parts = df.loc[flow, SUPPLY_PARTS].fillna(0).sum(axis=1)
    ic, total = df.loc[flow, "interconnector_mw"], df.loc[flow, "supply_total_mw"]
    share = {"export": float(((parts - ic - total).abs() <= tol).mean()),
             "import": float(((parts + ic - total).abs() <= tol).mean())}
    best = max(share, key=lambda sign: share[sign])
    if share[best] < SIGN_SHARE:
        raise ParseError(f"generation doesn't balance 合計 with either 連系線 sign "
                         f"(export-positive {share['export']:.1%}, import-positive {share['import']:.1%} of "
                         f"{int(flow.sum())} rows with flow)")
    return best


def parse_bytes(data: bytes, area: str, source_file: str = "", label: str | None = None) -> pd.DataFrame:
    """One older hourly file's raw bytes -> tidy hourly table (HOURLY_COLUMNS).
    `label` is the documented time convention (default: SOURCES[area])."""
    name = source_file or "file"
    if area in SOURCES and SOURCES[area].layout != "date_and_time":
        from kaze.grid import legacy_formats
        return legacy_formats.parse_bytes(data, area, name, SOURCES[area].layout)
    try:
        text = gp._decode(data)
    except gp.ParseError as e:
        raise ParseError(f"{name}: {e}") from None
    rows = [r for r in csv.reader(text.splitlines()) if any(c.strip() for c in r)]
    at, names = _header(rows, area, name)
    unit, factor = unit_factor(rows[: at + 1])
    body = []
    for i, r in enumerate(rows[at + 1:], start=at + 2):
        if len(r) < 2 + len(names):
            raise ParseError(f"{name} row {i}: {len(r)} fields, header has {2 + len(names)}")
        if all(not c.strip() for c in r[2: 2 + len(names)]):
            continue  # a row with a date but no values yet
        body.append((i, r))
    if not body:
        raise ParseError(f"{name}: no data rows")

    times = {gp._minutes(t) for t in dict.fromkeys(r[1] for _, r in body)}
    seen = ({"start"} if 0 in times else set()) | ({"end"} if 24 * 60 in times else set())
    known = label or (SOURCES[area].time_label if area in SOURCES else None)
    if len(seen) == 2:
        raise ParseError(f"{name}: TIME has both 0:00 and 24:00")
    if seen and known and seen != {known}:
        raise ParseError(f"{name}: TIME looks like the hour {seen.pop()} but area {area} is documented "
                         f"as the hour {known}")
    label = (seen.pop() if seen else known)
    if label is None:
        raise ParseError(f"{name}: can't tell whether TIME is the start or the end of the hour")

    # column by column, the first problem in reading order wins (see gp.parse_bytes)
    problems: list[tuple[int, int, str]] = []
    row_of = [i for i, _ in body]
    columns = list(zip(*(r[: 2 + len(names)] for _, r in body)))
    dates, hours = {}, {}
    for text in dict.fromkeys(columns[0]):
        try:
            dates[text] = gp.date_from_text(text)
        except gp.ParseError as e:
            problems.append((row_of[columns[0].index(text)], 0, str(e)))
    for text in dict.fromkeys(columns[1]):
        try:
            hours[text] = hour_from_time(text, label)
        except gp.ParseError as e:
            problems.append((row_of[columns[1].index(text)], 1, str(e)))
    values = {}
    for j, (col, cells) in enumerate(zip(names, columns[2:]), start=2):
        published, bad = gp.number_column(cells)
        values[col] = published * factor
        if bad is not None:
            problems.append((row_of[bad], j, f"{col} is not a number: {cells[bad].strip().replace(',', '')!r}"))
    if problems:
        i, _, what = min(problems)
        raise ParseError(f"{name} row {i}: {what}")
    df = pd.DataFrame({"date": pd.Series([dates[t] for t in columns[0]], dtype=object),
                       "hour": np.array([hours[t] for t in columns[1]], dtype="int64"), **values})
    for c in VALUE_COLUMNS:
        if c not in df:
            df[c] = float("nan")
    tol = balance_tolerance(unit)
    sign = interconnector_sign(df, tol) or gp.AREA_INTERCONNECTOR_SIGN.get(area, "export")
    if sign == "import":
        df["interconnector_mw"] = -df["interconnector_mw"]  # tidy: positive = export
    df["start"] = (pd.to_datetime(df["date"]) + pd.to_timedelta(df["hour"].astype(int), unit="h")
                   ).dt.tz_localize(JST)
    df["hour"] = df["hour"].astype(int)
    df["area"] = area
    df["resolution_min"] = 60
    df["source_file"] = source_file
    df.attrs.update(unit=unit, time_label=label, interconnector_sign=sign)
    return df[HOURLY_COLUMNS].sort_values("start").reset_index(drop=True)


def parse_file(path: str | Path, area: str | None = None) -> pd.DataFrame:
    path = Path(path)
    area = area or path.parent.name
    return parse_bytes(path.read_bytes(), area=area, source_file=path.name)


def balance_residual(df: pd.DataFrame) -> pd.Series:
    """generation − interconnector − 合計 per row (tidy sign), 0 when it balances."""
    return df[SUPPLY_PARTS].fillna(0).sum(axis=1) - df["interconnector_mw"] - df["supply_total_mw"]


def known_off_balance(df: pd.DataFrame) -> pd.Series:
    """True for the hours listed in KNOWN_OFF_BALANCE whose gap is no bigger than the one recorded."""
    known = pd.Series(False, index=df.index)
    for name, (hours, max_mw) in KNOWN_OFF_BALANCE.items():
        at = df.index[df["source_file"] == name]
        if len(at):
            listed = df.loc[at, "start"].dt.strftime("%Y-%m-%d %H:%M").isin(hours)
            known.loc[at] = listed & (balance_residual(df.loc[at]).abs() <= max_mw)
    return known


def validate(df: pd.DataFrame, tol_mw: float | None = None) -> gp.Report:
    """The hourly version of the day 04 / day 09 checks: one row per hour, 24
    hours a day, no missing days, required values present, curtailment never
    negative, demand > 0, the balance within `tol_mw` (except the hours in
    KNOWN_OFF_BALANCE, a warning), solar highest around noon. Errors mean the table isn't served."""
    if tol_mw is None:  # the tolerance of the unit the file was published in
        tol_mw = balance_tolerance(df.attrs.get("unit", "MW"))
    rep = gp.Report(rows=len(df))
    if df.empty:
        rep.errors.append("empty table")
        return rep
    rep.days = df.groupby(["area", "date"]).ngroups
    rep.first, rep.last = str(df["start"].min()), str(df["start"].max())
    dup = df.duplicated(["area", "start"])
    if dup.any():
        rep.errors.append(f"{int(dup.sum())} duplicate (area, hour) rows, e.g. {df.loc[dup, 'start'].iloc[0]}")
    n = df.groupby(["area", "date"])["hour"].nunique()
    for (area, day), k in n[n != HOURS_PER_DAY].items():
        rep.errors.append(f"area {area} {day}: {k} hours, expected {HOURS_PER_DAY}")
    for area, days in df.groupby("area")["date"]:
        have = pd.to_datetime(pd.Series(days.unique()))
        gone = pd.date_range(have.min(), have.max(), freq="D").difference(have)
        if len(gone):
            rep.errors.append(f"area {area}: {len(gone)} missing day(s), e.g. {gone[0].date()}")
    for c in REQUIRED:
        k = int(df[c].isna().sum())
        if k and c in MAY_BE_BLANK:
            rep.warnings.append(f"{k} blank values in {c}, kept as NaN")
        elif k:
            rep.errors.append(f"{k} missing values in {c}")
    for c in CURTAILED:
        neg = df[c] < 0
        if neg.any():
            rep.errors.append(f"{int(neg.sum())} negative values in {c}")
    if (df["demand_mw"] <= 0).any():
        rep.errors.append(f"{int((df['demand_mw'] <= 0).sum())} rows with demand <= 0")
    res = balance_residual(df).abs()
    off = res > tol_mw
    known = off & known_off_balance(df)
    if known.any():
        rep.warnings.append(f"{int(known.sum())} known rows where generation − interconnector != 合計 "
                            f"(max off {res[known].max():.0f} MW), kept as published")
    off &= ~known
    if off.any():
        rep.errors.append(f"{int(off.sum())} rows where generation − interconnector != 合計 "
                          f"(max off {res[off].max():.0f} MW)")
    for area, d in df.groupby("area"):
        if d["solar_mw"].fillna(0).max() > 0 and len(d) >= HOURS_PER_DAY:
            peak = int(d.groupby(d["start"].dt.hour)["solar_mw"].mean().idxmax())
            if not 10 <= peak <= 14:
                rep.errors.append(f"area {area}: solar is highest at {peak:02d}:00 JST, expected 10–14 "
                                  "(a shifted clock?)")
    for c in ("solar_mw", "wind_mw", "nuclear_mw"):
        neg = df[c] < 0
        if neg.any():
            rep.warnings.append(f"{int(neg.sum())} negative values in {c} (min {df.loc[neg, c].min():.0f} MW), "
                                "kept as published")
    return rep


def to_hourly(half: pd.DataFrame) -> pd.DataFrame:
    """The 30-minute table (`kaze.grid.parse` / `kaze.data.load`) -> hourly
    rows in HOURLY_COLUMNS: the mean of the hour's two half-hour averages, so
    still MW. An hour missing either half is left out, not half-filled.
    Thermal is the sum of the four fuel columns, like the old files."""
    if half.empty:
        return pd.DataFrame(columns=HOURLY_COLUMNS)
    d = half.copy()
    d["thermal_mw"] = d[["thermal_lng_mw", "thermal_coal_mw", "thermal_oil_mw", "thermal_other_mw"]].sum(
        axis=1, min_count=4)
    d["hour_start"] = d["start"].dt.floor("h")
    cols = [c for c in VALUE_COLUMNS]
    g = d.groupby(["area", "hour_start"], sort=True)
    sums = g[cols].sum(min_count=2)
    counts = g["slot"].count()
    nn = g[cols].count()
    out = (sums / 2).where(nn == 2)
    # a column blank in both halves stays NaN; blank in one half is NaN too (not half the value)
    out = out[counts == 2].reset_index().rename(columns={"hour_start": "start"})
    out["date"] = out["start"].dt.date
    out["hour"] = out["start"].dt.hour.astype(int)
    out["resolution_min"] = 30
    src = g["source_file"].first()
    out["source_file"] = src[counts == 2].values
    return out[HOURLY_COLUMNS].reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parse and validate an older hourly area file.")
    ap.add_argument("file")
    ap.add_argument("--area", default=None, help="area code (default: the folder name)")
    args = ap.parse_args(argv)
    df = parse_file(args.file, args.area)
    rep = validate(df)
    print(f"unit {df.attrs['unit']}, TIME = hour {df.attrs['time_label']}, "
          f"連系線 published {df.attrs['interconnector_sign']}-positive")
    print(rep.text())
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
