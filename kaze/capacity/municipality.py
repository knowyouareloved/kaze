"""Addresses -> municipalities, with MIC's official code list (roadmap day 17).

A facility address in the portal's files starts with its prefecture, then
(for towns and villages) usually a county, then the municipality:
「三重県桑名郡木曽岬町大字…」, 「東京都江東区辰巳…」. Splitting on 市/区/町/村
by rule gets names like 四日市市, 大町市, 東村山市 or 大和郡山市 wrong, so kaze
looks the name up instead: the longest municipality in MIC's list that the
rest of the address starts with, inside the facility's prefecture. If none
does, a leading county ('…郡') is skipped and it tries again; then the
documented aliases (old names, older characters) in data/capacity/sources.json.
What still doesn't match is kept under its prefecture with no municipality
and counted in the report, never dropped.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import KazeError

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "data" / "capacity" / "sources.json"
RAW = ROOT / "data" / "capacity" / "raw" / "municipalities.xlsx"

# the 47 prefectures in JIS X 0401 order (code = position, 01..47)
PREFECTURES = (
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県",
    "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県",
    "山梨県", "長野県", "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府",
    "兵庫県", "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県",
    "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県",
    "鹿児島県", "沖縄県",
)
PREF_CODE = {name: f"{i:02d}" for i, name in enumerate(PREFECTURES, start=1)}
# a county in front of a town or village: 「桑名郡」, 「余市郡」 (its name may hold 市 or
# 村, so only 郡 ends it). Only tried when the address doesn't start with a name.
_COUNTY = re.compile(r"^.{1,5}?郡")
_CODE = re.compile(r"^\d{6}$")
CODE_SHEET_PREFIX = "R"  # e.g. 'R6.1.1現在の団体'
CODE_HEADER = ("団体コード", "都道府県名\n（漢字）", "市区町村名\n（漢字）")


class MunicipalityError(KazeError, ValueError):
    """The code list or the aliases don't make sense."""


@dataclass(frozen=True)
class Municipality:
    code: str  # 6 digits, MIC's 団体コード (with check digit)
    prefecture: str
    name: str


@dataclass
class Matcher:
    """Longest-prefix lookup of municipalities within each prefecture."""
    by_pref: dict[str, list[Municipality]]
    aliases: dict[tuple[str, str], str] = field(default_factory=dict)  # (pref, written) -> official name

    def __post_init__(self):
        for pref in self.by_pref:
            self.by_pref[pref] = sorted(self.by_pref[pref], key=lambda m: -len(m.name))
        self._by_name = {(m.prefecture, m.name): m for ms in self.by_pref.values() for m in ms}
        for (pref, written), name in self.aliases.items():
            if (pref, name) not in self._by_name:
                raise MunicipalityError(f"alias {pref}{written} -> {name}: {name} isn't in the code list")
        self._aliases = sorted(self.aliases.items(), key=lambda kv: -len(kv[0][1]))

    def _prefix(self, pref: str, rest: str) -> Municipality | None:
        for m in self.by_pref.get(pref, ()):
            if rest.startswith(m.name):
                return m
        return None

    def match(self, prefecture: str, address: str) -> tuple[Municipality | None, str]:
        """(municipality or None, how): how is 'name', 'county', 'alias' or 'none'."""
        if prefecture not in PREF_CODE:
            raise MunicipalityError(f"unknown prefecture {prefecture!r}")
        a = address.strip().replace(" ", "").replace("\u3000", "")
        rest = a[len(prefecture):] if a.startswith(prefecture) else a
        m = self._prefix(prefecture, rest)
        if m:
            return m, "name"
        county = _COUNTY.match(rest)
        if county:
            m = self._prefix(prefecture, rest[county.end():])
            if m:
                return m, "county"
        for tail in ([rest, rest[county.end():]] if county else [rest]):
            for (pref, written), name in self._aliases:
                if pref == prefecture and tail.startswith(written):
                    return self._by_name[(pref, name)], "alias"
        return None, "none"

    def municipalities(self) -> list[Municipality]:
        return [m for ms in self.by_pref.values() for m in ms]


def from_rows(rows, name: str = "code list") -> list[Municipality]:
    """Rows of MIC's first sheet (header first) -> municipalities.

    Prefecture rows (no municipality name) are checked against the JIS order
    and skipped."""
    rows = iter(rows)
    try:
        head = tuple(next(rows))
    except StopIteration:
        raise MunicipalityError(f"{name}: empty") from None
    if tuple(head[:3]) != CODE_HEADER:
        raise MunicipalityError(f"{name}: unknown header {head[:3]!r}")
    out: list[Municipality] = []
    seen: set[str] = set()
    for n, r in enumerate(rows, start=2):
        r = tuple(r) + (None, None, None)
        code, pref, muni = r[0], r[1], r[2]
        if code is None and pref is None:
            continue
        code = str(code).strip()
        if not _CODE.match(code):
            raise MunicipalityError(f"{name} row {n}: code {code!r} isn't 6 digits")
        if pref not in PREF_CODE or code[:2] != PREF_CODE[pref]:
            raise MunicipalityError(f"{name} row {n}: {pref!r} doesn't go with code {code}")
        if code in seen:
            raise MunicipalityError(f"{name} row {n}: code {code} appears twice")
        seen.add(code)
        if muni:
            out.append(Municipality(code=code, prefecture=pref, name=str(muni).strip()))
    missing = [p for p in PREFECTURES if not any(m.prefecture == p for m in out)]
    if missing:
        raise MunicipalityError(f"{name}: no municipalities for {missing[:5]}")
    return out


def read_code_list(path: Path = RAW) -> list[Municipality]:
    import openpyxl

    path = Path(path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        if not ws.title.startswith(CODE_SHEET_PREFIX):
            raise MunicipalityError(f"{path.name}: first sheet is {ws.title!r}")
        return from_rows(ws.iter_rows(values_only=True), path.name)
    finally:
        wb.close()


def load_aliases(path: Path = SOURCES) -> dict[tuple[str, str], str]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for a in raw["aliases"]["list"]:
        key = (a["prefecture"], a["written"])
        if key in out:
            raise MunicipalityError(f"alias {key} listed twice")
        if not a.get("why"):
            raise MunicipalityError(f"alias {key} has no 'why'")
        out[key] = a["is"]
    return out


def matcher(munis: list[Municipality], aliases: dict[tuple[str, str], str] | None = None) -> Matcher:
    by_pref: dict[str, list[Municipality]] = {}
    for m in munis:
        by_pref.setdefault(m.prefecture, []).append(m)
    return Matcher(by_pref=by_pref, aliases=dict(aliases or {}))
