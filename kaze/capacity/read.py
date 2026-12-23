"""Read one prefecture's file from the FIT/FIP portal (roadmap day 17).

The portal publishes one Excel workbook per prefecture. Its first sheet,
認定設備, has one row per certified facility: a title row, two header rows
(the second one only under the merged address and option columns) and then
the facilities. Column A is empty. The layout below is the one in all 47
files of the 2026-11-30 release; any other layout is refused, because
reading the wrong column as kW would go unnoticed.

Only what kaze needs is kept: the facility id (to check it appears once),
its kind, its two outputs, whether it reports operation, and its address,
which `kaze.capacity.municipality` turns into a municipality and which is
then dropped. Names, phone numbers and the operator's address are never
read into a record.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..errors import KazeError

# row 3 of the sheet (index 2), columns A..S
HEADER = (
    None, "設備ID", "発電事業者名", "代表者名", "事業者の住所", "事業者の電話番号",
    "発電設備区分", "発電出力（kW）", "発電設備の所在地", None, "太陽電池の合計出力（kW）",
    "新規認定日", "運転開始予定日", "運転開始報告年月", "事業用太陽光地域活用要件の該当の有無",
    None, "廃棄費用の積立方法", "廃棄費用の積立状況", "調達期間/交付期間終了年月",
)
# row 4 (index 3): the sub-headers under the merged cells
SUBHEADER = {8: "代表住所", 9: "他の筆数"}
SHEET = "認定設備"
FIRST_DATA_ROW = 5  # 1-based, as Excel counts

COL_ID, COL_KIND, COL_OUTPUT, COL_ADDRESS, COL_PV, COL_REPORTED = 1, 6, 7, 8, 10, 13

# 発電設備区分 as written in the files -> kaze's kind. A new value stops the
# run: it has to be looked at and added here, not guessed.
KINDS = {
    "太陽光": "solar",
    "陸上風力": "wind_onshore",
    "陸上風力（リプレース）": "wind_onshore",
    "洋上風力": "wind_offshore",
    "水力": "hydro",
    "水力（既設導水路活用型リプレース）": "hydro",
    "地熱": "geothermal",
    "地熱（地下設備流用型リプレース）": "geothermal",
    "地熱（全設備更新型リプレース）": "geothermal",
    "バイオマス": "biomass",
    "その他": "other",
}
_REPORTED = re.compile(r"^(\d{4})年(\d{1,2})月$")
NOT_REPORTED = "-"


class FormatError(KazeError, ValueError):
    """A portal file isn't laid out the way kaze knows, or a value can't be read."""


@dataclass(frozen=True)
class Facility:
    id: str
    kind: str          # solar, wind_onshore, … (see KINDS)
    output_kw: float   # 発電出力（kW）
    pv_kw: float | None  # 太陽電池の合計出力（kW）, solar only
    operating: bool    # operation start reported (運転開始報告年月 has a month)
    started: str | None  # that month as YYYY-MM, else None
    address: str       # representative address (代表住所); not written anywhere


def _cell(row: tuple, i: int):
    return row[i] if i < len(row) else None


def _number(value, what: str, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FormatError(f"{where}: {what} is {value!r}, not a number")
    if value < 0:
        raise FormatError(f"{where}: {what} is negative ({value})")
    return float(value)


def check_header(rows: list[tuple], name: str = "file") -> None:
    """Raise FormatError unless rows 3 and 4 are the known header."""
    if len(rows) < 4:
        raise FormatError(f"{name}: fewer than 4 rows, no header")
    head = tuple(_cell(rows[2], i) for i in range(len(HEADER)))
    if head != HEADER:
        diff = [f"column {i + 1}: {got!r} (expected {exp!r})"
                for i, (got, exp) in enumerate(zip(head, HEADER)) if got != exp]
        raise FormatError(f"{name}: unknown header, " + "; ".join(diff[:4]))
    for i, exp in SUBHEADER.items():
        if _cell(rows[3], i) != exp:
            raise FormatError(f"{name}: row 4 column {i + 1} is {_cell(rows[3], i)!r}, expected {exp!r}")


def parse_row(row: tuple, where: str) -> Facility:
    """One sheet row -> Facility, or FormatError naming the row."""
    fid = _cell(row, COL_ID)
    kind_ja = _cell(row, COL_KIND)
    if kind_ja not in KINDS:
        raise FormatError(f"{where}: unknown 発電設備区分 {kind_ja!r} (add it to KINDS)")
    kind = KINDS[kind_ja]
    output = _number(_cell(row, COL_OUTPUT), "発電出力（kW）", where)
    pv_raw = _cell(row, COL_PV)
    if kind == "solar":
        pv = _number(pv_raw, "太陽電池の合計出力（kW）", where)
    else:
        if pv_raw not in (NOT_REPORTED, None):
            raise FormatError(f"{where}: {kind_ja} with a panel output {pv_raw!r}")
        pv = None
    reported = _cell(row, COL_REPORTED)
    if reported == NOT_REPORTED:
        operating, started = False, None
    else:
        m = _REPORTED.match(str(reported or ""))
        if not m or not 1 <= int(m.group(2)) <= 12:
            raise FormatError(f"{where}: 運転開始報告年月 is {reported!r}, expected YYYY年M月 or '-'")
        operating, started = True, f"{m.group(1)}-{int(m.group(2)):02d}"
    address = _cell(row, COL_ADDRESS)
    if not isinstance(address, str) or not address.strip():
        raise FormatError(f"{where}: no address")
    return Facility(id=str(fid).strip(), kind=kind, output_kw=output, pv_kw=pv,
                    operating=operating, started=started, address=address.strip())


def parse_rows(rows, name: str = "file") -> list[Facility]:
    """Rows of the 認定設備 sheet (as tuples, title row first) -> facilities.

    Rows without a facility id are skipped (the sheet has none in the
    middle, but a trailing empty row shouldn't count). A facility id that
    appears twice is an error."""
    rows = iter(rows)
    head = []
    for _ in range(FIRST_DATA_ROW - 1):
        try:
            head.append(tuple(next(rows)))
        except StopIteration:
            break
    check_header(head, name)
    out: list[Facility] = []
    seen: set[str] = set()
    for n, row in enumerate(rows, start=FIRST_DATA_ROW):
        row = tuple(row)
        fid = _cell(row, COL_ID)
        if fid is None or str(fid).strip() == "":
            continue
        f = parse_row(row, f"{name} row {n}")
        if f.id in seen:
            raise FormatError(f"{name} row {n}: facility {f.id} appears twice")
        seen.add(f.id)
        out.append(f)
    return out


def read_file(path: Path) -> list[Facility]:
    """Read one prefecture's .xlsx (first sheet must be 認定設備)."""
    import openpyxl  # imported here so the rest of kaze doesn't need it

    path = Path(path)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # a zip that isn't a workbook, a truncated download, …
        raise FormatError(f"{path.name}: not a readable .xlsx ({type(e).__name__}: {e})") from None
    try:
        if not wb.worksheets or wb.worksheets[0].title != SHEET:
            titles = [ws.title for ws in wb.worksheets]
            raise FormatError(f"{path.name}: first sheet is {titles[:1]}, expected {SHEET!r}")
        return parse_rows(wb.worksheets[0].iter_rows(values_only=True), path.name)
    finally:
        wb.close()
