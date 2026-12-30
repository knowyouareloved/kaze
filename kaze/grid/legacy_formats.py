"""Three more layouts of the older hourly files, for `kaze.grid.legacy`.

Before 2024 each operator published エリア需給実績 its own way. Three of them were opened
on the operators' sites on 2026-12-23 and written down here from their real first rows
(the first and the last fiscal year of each, and one in between for Hokkaido):

**`date_time`** (Kansai, one file per fiscal year; Kyushu, one per quarter)

    ,,,,,,,太陽光,太陽光,風力,風力,,
    DATE_TIME,エリア需要〔MWh〕,原子力〔MWh〕,火力〔MWh〕,水力〔MWh〕,地熱〔MWh〕,バイオマス〔MWh〕,実績〔MWh〕,抑制量〔MWh〕,実績〔MWh〕,抑制量〔MWh〕,揚水〔MWh〕,連系線〔MWh〕
    2016/4/1 0:00,12918,0,10405,758,0,0,0,0,41,0,89,1625

- date and time share a cell, the unit is in every column name, and 実績 / 抑制量 only
  mean something together with the group name in the row above.
- there is **no 合計**. The arithmetic says what it would be: in the rows seen,
  generation + 連系線 = エリア需要 (0 + 10405 + 758 + 41 + 89 + 1625 = 12918). So the reader
  checks every row against demand instead, which also shows the 連系線 sign, and
  fills `supply_total_mw` with generation − exports. It's the only value in the
  tidy table that isn't in the file.
- Kyushu's newer files call the pumping column 揚水等 ("pumping etc."). It's read as pumping.
- three of Kyushu's files (2018-10 to 2019-06) write 火力等 ("thermal etc.") for 火力, and two of
  them 連系線潮流 ("interconnector flow") for 連系線. Only the names differ: with them read as thermal
  and interconnector, generation + 連系線 = エリア需要 holds exactly on all 6,552 rows.

**`date_once`** (Hokkaido, one file per quarter)

    単位[MWh],,,,,,,,,,,,,,
    ,,,供給力,,,,,,,,,,,
    月日,時刻,エリア需要,原子力,火力,水力,地熱,バイオマス,太陽光実績,太陽光抑制量,風力実績,風力抑制量,揚水,連系線,供給力合計
    ,,,,,,,,,,,,,,
    2024/1/1,0時,3811,0,2479,410,16,277,0,0,474,0,0,154,3811
    ,1時,3917,0,2581,437,17,277,0,0,450,0,0,155,3917

- the date is written once, at 0時. Filling it down is only safe if no hour is missing, so a
  day that doesn't run 0時, 1時, … 23時 in order is an error.

**`names_over_units`** (Hokuriku, one file per quarter until 2018-09, then one per month;
76 files on the operator's archive page, all opened on 2026-12-30)

    ※データは速報値であり、推計値などが含まれます,,,,,,,,,,,,,
    ※データは過去にさかのぼり修正する場合があります,,,,,,,,,,,,,
    ※四捨五入の関係で合計が合わないことがあります,,,,,,,,,,,,,
    ※例えば、0:00の実績値は、0時00分から1時00分までの1時間平均値を示します,,,,,,,,,,,,,
    ,,エリア需要,原子力,火力,水力,地熱,バイオマス,太陽光実績,太陽光抑制量,風力実績,風力抑制量,揚水,連系線
    DATE,TIME,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh
    2016/4/1,0:00,2929,0,2395,661,0,10,0,0,12,0,0,-148

- the names are in the row above DATE,TIME and the unit is in the DATE,TIME row itself, one
  cell per column. Every column must state the same unit.
- the fourth note says what TIME means: "0:00 is the mean of the hour from 0:00 to 1:00", so
  the label is the hour's **start**, and a value in MWh is also the hour's mean in MW.
- like `date_time` there is **no 合計**, and generation + 連系線 = エリア需要 in the rows seen
  (0 + 2395 + 661 + 0 + 10 + 12 + 0 − 148 = 2930 against 2929, rounding), so it's checked
  against demand the same way. On all 76 files (70,128 hours, 2016-04 → 2024-03) it holds
  within 3 MW with 連系線 import-positive. 地熱 is 0 in the first three files and blank from
  2017-01 on, which `legacy.MAY_BE_BLANK` allows.
- the note rows (※…) above the header are skipped, as are the rows of only commas at the end
  of some files.

All of them label an hour by its **start**: the files begin at 0:00 on the first day of the period
and end at 23:00 on the last.

As in `legacy`, nothing is assumed quietly: an unknown column, a second unit, a cell that isn't
a number, or rows that don't add up stop the file.
"""
from __future__ import annotations

import csv
import re

import pandas as pd

from kaze.grid import legacy
from kaze.grid import parse as gp

NAMES = {"エリア需要": "demand_mw", "原子力": "nuclear_mw", "火力": "thermal_mw",
         "火力等": "thermal_mw", "水力": "hydro_mw",
         "地熱": "geothermal_mw", "バイオマス": "biomass_mw", "太陽光実績": "solar_mw",
         "太陽光抑制量": "solar_curtailed_mw", "風力実績": "wind_mw", "風力抑制量": "wind_curtailed_mw",
         "揚水": "pumped_hydro_mw", "揚水等": "pumped_hydro_mw", "連系線": "interconnector_mw",
         "連系線潮流": "interconnector_mw",
         "供給力合計": "supply_total_mw"}
_COLUMN_UNIT = re.compile(r"〔([^〕]+)〕$")
_WHEN = re.compile(r"^(\d{4}/\d{1,2}/\d{1,2}) (\d{1,2}):00$")
_HOUR = re.compile(r"^(\d{1,2})時$")
_CLOCK = re.compile(r"^(\d{1,2}):00$")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _number(cell: str, where: str) -> float:
    text = cell.strip().replace(",", "")
    if not text:
        return float("nan")
    if not _NUMBER.match(text):
        raise legacy.ParseError(f"{where} is not a number: {cell!r}")
    return float(text)


def _names(cells: list[str], name: str, complete: list[str]) -> list[str]:
    unknown = [c for c in cells if c not in NAMES]
    if unknown:
        raise legacy.ParseError(f"{name}: unknown column(s) {unknown}")
    names = [NAMES[c] for c in cells]
    if len(set(names)) != len(names):
        raise legacy.ParseError(f"{name}: duplicate columns in header")
    missing = [c for c in complete if c not in names]
    if missing:
        raise legacy.ParseError(f"{name}: missing required column(s) {missing}")
    return names


def _body(rows: list[tuple[int, str, int, list[str]]], names: list[str], factor: float, name: str) -> pd.DataFrame:
    """(line, date text, hour, value cells) -> date, hour and the value columns in MW."""
    out = []
    for i, day, hour, cells in rows:
        if len(cells) < len(names) or any(c.strip() for c in cells[len(names):]):
            raise legacy.ParseError(f"{name} row {i}: {len(cells)} values, header has {len(names)}")
        if all(not c.strip() for c in cells):
            continue  # a row with a date but no values yet
        if not 0 <= hour <= 23:
            raise legacy.ParseError(f"{name} row {i}: hour {hour} is not 0–23")
        out.append({"date": gp.date_from_text(day), "hour": hour,
                    **{c: _number(x, f"{name} row {i}: {c}") * factor for c, x in zip(names, cells)}})
    if not out:
        raise legacy.ParseError(f"{name}: no data rows")
    return pd.DataFrame.from_records(out)


def _finish(df: pd.DataFrame, area: str, name: str, unit: str, factor: float) -> pd.DataFrame:
    """The columns and the sign convention every hourly file ends up with."""
    for c in legacy.VALUE_COLUMNS:
        if c not in df:
            df[c] = float("nan")
    tol = legacy.BALANCE_MW * max(factor, 1.0)
    no_total = df["supply_total_mw"].isna().all()
    check = df.assign(supply_total_mw=df["demand_mw"]) if no_total else df
    sign = legacy.interconnector_sign(check, tol) or gp.AREA_INTERCONNECTOR_SIGN.get(area, "export")
    if sign == "import":
        df["interconnector_mw"] = -df["interconnector_mw"]  # tidy: positive = export
    if no_total:
        df["supply_total_mw"] = df[legacy.SUPPLY_PARTS].fillna(0).sum(axis=1) - df["interconnector_mw"]
        off = (df["supply_total_mw"] - df["demand_mw"]).abs() > tol
        if off.mean() > 1 - legacy.SIGN_SHARE:  # interconnector_sign only looked at rows with flow
            raise legacy.ParseError(f"{name}: generation − exports isn't エリア需要 on {int(off.sum())} of {len(df)} rows")
    df["start"] = (pd.to_datetime(df["date"]) + pd.to_timedelta(df["hour"], unit="h")).dt.tz_localize(gp.JST)
    df["area"], df["resolution_min"], df["source_file"] = area, 60, name
    df.attrs.update(unit=unit, time_label="start", interconnector_sign=sign, total_computed=bool(no_total))
    return df[legacy.HOURLY_COLUMNS].sort_values("start").reset_index(drop=True)


def _factor(unit: str, name: str) -> float:
    if unit not in legacy.UNITS:
        raise legacy.ParseError(f"{name}: unknown unit {unit!r}; known: {sorted(legacy.UNITS)}")
    return legacy.UNITS[unit]


def parse_date_time(rows: list[list[str]], area: str, name: str) -> pd.DataFrame:
    """Kansai and Kyushu (see the module's first table)."""
    at = next((i for i, r in enumerate(rows) if gp._norm(r[0]) == "DATE_TIME"), None)
    if at is None or at == 0:
        raise legacy.ParseError(f"{name}: no header row starting DATE_TIME with a group row above it")
    head = [c for c in rows[at]]
    while head and not head[-1].strip():
        head.pop()
    group = rows[at - 1] + [""] * len(head)
    units, cells = set(), []
    for j, c in enumerate(head[1:], start=1):
        c = gp._norm(c)
        m = _COLUMN_UNIT.search(c)
        if not m:
            raise legacy.ParseError(f"{name}: column {j + 1} {c!r} doesn't state its unit in 〔〕")
        units.add(m.group(1))
        bare = c[: m.start()]
        cells.append(gp._norm(group[j]) + bare if bare in ("実績", "抑制量") else bare)
    if len(units) != 1:
        raise legacy.ParseError(f"{name}: columns in different units {sorted(units)}")
    unit = units.pop()
    names = _names(cells, name, [c for c in legacy.REQUIRED if c != "supply_total_mw"])
    body = []
    for i, r in enumerate(rows[at + 1:], start=at + 2):
        m = _WHEN.match(gp._norm(r[0]))
        if not m:
            raise legacy.ParseError(f"{name} row {i}: DATE_TIME {r[0]!r} isn't YYYY/M/D H:00")
        body.append((i, m.group(1), int(m.group(2)), r[1:]))
    factor = _factor(unit, name)
    return _finish(_body(body, names, factor, name), area, name, unit, factor)


def parse_date_once(rows: list[list[str]], area: str, name: str) -> pd.DataFrame:
    """Hokkaido (see the module's second table)."""
    at = next((i for i, r in enumerate(rows) if [gp._norm(c) for c in r[:2]] == ["月日", "時刻"]), None)
    if at is None:
        raise legacy.ParseError(f"{name}: no header row starting 月日,時刻")
    unit, factor = legacy.unit_factor(rows[:at])
    head = [gp._norm(c) for c in rows[at][2:]]
    while head and not head[-1]:
        head.pop()
    names = _names(head, name, legacy.REQUIRED)
    body: list[tuple[int, str, int, list[str]]] = []
    day, before = "", 23
    for i, r in enumerate(rows[at + 1:], start=at + 2):
        m = _HOUR.match(gp._norm(r[1])) if len(r) > 1 else None
        if not m:
            raise legacy.ParseError(f"{name} row {i}: 時刻 {r[1:2]!r} isn't like 0時")
        hour, date = int(m.group(1)), gp._norm(r[0])
        if hour != (before + 1) % 24:
            raise legacy.ParseError(f"{name} row {i}: {hour}時 after {before}時; the date is only written once a day, so a "
                                    "gap would put every later hour on the wrong day")
        if bool(date) != (hour == 0):
            raise legacy.ParseError(f"{name} row {i}: a date is expected at 0時 and nowhere else, found {date!r} at {hour}時")
        day = date or day
        before = hour
        body.append((i, day, hour, r[2:]))
    return _finish(_body(body, names, factor, name), area, name, unit, factor)


def parse_names_over_units(rows: list[list[str]], area: str, name: str) -> pd.DataFrame:
    """Hokuriku (see the module's third table)."""
    at = next((i for i, r in enumerate(rows) if [gp._norm(c) for c in r[:2]] == ["DATE", "TIME"]), None)
    if at is None or at == 0:
        raise legacy.ParseError(f"{name}: no header row starting DATE,TIME with a row of names above it")
    head = [gp._norm(c) for c in rows[at - 1][2:]]
    units = [gp._norm(c) for c in rows[at][2:]]
    while head and not head[-1]:
        head.pop()
    while units and not units[-1]:
        units.pop()
    if len(units) != len(head):
        raise legacy.ParseError(f"{name}: {len(head)} column names but {len(units)} units in the DATE,TIME row")
    if len(set(units)) != 1:
        raise legacy.ParseError(f"{name}: columns in different units {sorted(set(units))}")
    unit = units[0]
    factor = _factor(unit, name)
    names = _names(head, name, [c for c in legacy.REQUIRED if c != "supply_total_mw"])
    body = []
    for i, r in enumerate(rows[at + 1:], start=at + 2):
        m = _CLOCK.match(gp._norm(r[1])) if len(r) > 1 else None
        if not m:
            raise legacy.ParseError(f"{name} row {i}: TIME {r[1:2]!r} isn't H:00")
        body.append((i, gp._norm(r[0]), int(m.group(1)), r[2:]))
    return _finish(_body(body, names, factor, name), area, name, unit, factor)


LAYOUTS = {"date_time": parse_date_time, "date_once": parse_date_once,
           "names_over_units": parse_names_over_units}


def parse_bytes(data: bytes, area: str, name: str, layout: str) -> pd.DataFrame:
    """One older file of a layout in LAYOUTS -> the tidy hourly table."""
    try:
        text = gp._decode(data)
    except gp.ParseError as e:
        raise legacy.ParseError(f"{name}: {e}") from None
    rows = [r for r in csv.reader(text.splitlines()) if any(c.strip() for c in r)]
    try:
        return LAYOUTS[layout](rows, area, name)
    except legacy.ParseError:
        raise
    except gp.ParseError as e:
        raise legacy.ParseError(f"{name}: {e}") from None
