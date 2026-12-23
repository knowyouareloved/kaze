"""Facilities -> capacity tables per municipality, prefecture and area (day 17).

Writes into data/capacity/:
- municipality.csv  one row per municipality × kind × status (operating or
                    not reported), with facility count, output_kw and pv_kw.
                    Facilities whose address matched no municipality stay
                    in their prefecture with an empty code and name.
- prefecture.csv    the same per prefecture, with its grid area and whether
                    the prefecture is known to be split between operators.
- area.csv          the same per grid area.
- manifest.json     the release date, and every raw file's name, size,
                    SHA-256 and row count, plus how addresses were matched.
- CAPACITY.md       the report.

Every row says which release it is from (as_of). Only sums and counts are
written: no facility, name or address leaves the build.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..errors import KazeError
from .municipality import PREF_CODE, PREFECTURES, Matcher
from .read import Facility

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "capacity"
SOURCES = OUT / "sources.json"
WEATHER_SOURCES = ROOT / "data" / "weather" / "sources.json"
OKINAWA = ("沖縄県", "10")

AREA_NAMES = {
    "01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
    "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa",
}
STATUSES = ("operating", "not_reported")
# panels more than 3× the inverter output is far beyond usual oversizing; such
# rows are kept as published and counted in the report
PV_RATIO_FLAG = 3.0
FIELDS_M = ["as_of", "pref_code", "prefecture", "area", "muni_code", "municipality",
            "kind", "status", "facilities", "output_kw", "pv_kw"]
FIELDS_P = ["as_of", "pref_code", "prefecture", "area", "split", "kind", "status",
            "facilities", "output_kw", "pv_kw"]
FIELDS_A = ["as_of", "area", "area_name", "kind", "status", "facilities", "output_kw", "pv_kw",
            "output_kw_in_split_prefectures"]


class AreaError(KazeError, ValueError):
    """The prefecture -> area rule doesn't make sense."""


def prefecture_areas(weather_sources: Path = WEATHER_SOURCES) -> dict[str, str]:
    """Prefecture -> grid area: the weather points' assignment (one point per
    prefecture, day 15) plus Okinawa = 10. All 47 prefectures, once each."""
    raw = json.loads(Path(weather_sources).read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for p in raw["points"]["list"]:
        pref = p.get("name_ja")
        if pref not in PREF_CODE:
            raise AreaError(f"weather point {p.get('id')}: {pref!r} isn't a prefecture")
        if pref in out:
            raise AreaError(f"{pref} has two weather points")
        out[pref] = str(p["area"])
    out.setdefault(*OKINAWA)
    missing = [p for p in PREFECTURES if p not in out]
    if missing:
        raise AreaError(f"no area for {missing}")
    return {p: out[p] for p in PREFECTURES}


def split_prefectures(sources: Path = SOURCES, areas: dict[str, str] | None = None) -> set[str]:
    """Prefectures served by more than one operator (data/capacity/sources.json),
    checked against the area each one is assigned to."""
    raw = json.loads(Path(sources).read_text(encoding="utf-8"))
    out = set()
    for s in raw["areas"]["split_prefectures"]:
        pref = s["prefecture"]
        if pref not in PREF_CODE:
            raise AreaError(f"split prefecture {pref!r} unknown")
        if areas is not None and areas[pref] != s["assigned_to"]:
            raise AreaError(f"{pref}: sources.json says area {s['assigned_to']}, the rule gives {areas[pref]}")
        out.add(pref)
    return out


@dataclass
class Sums:
    facilities: int = 0
    output_kw: float = 0.0
    pv_kw: float = 0.0

    def add(self, f: Facility) -> None:
        self.facilities += 1
        self.output_kw += f.output_kw
        if f.pv_kw is not None:
            self.pv_kw += f.pv_kw


_DIGIT = re.compile(r"[0-9０-９]")  # kanji numerals stay: they are in names like 一宮市 or 九十九里町


def address_head(prefecture: str, address: str, n: int = 8) -> str:
    """The start of an address after its prefecture, cut before the first
    number (so no lot or house number goes into the report), at most n chars."""
    rest = address[len(prefecture):] if address.startswith(prefecture) else address
    m = _DIGIT.search(rest)
    return rest[: m.start() if m else len(rest)][:n]


def _status(f: Facility) -> str:
    return "operating" if f.operating else "not_reported"


def _kw(x: float) -> str:
    # kW with one decimal is what the files carry; avoid float noise in sums
    return f"{round(x, 1):.1f}"


def _pv(kind: str, x: float) -> str:
    return _kw(x) if kind == "solar" else ""


@dataclass
class Result:
    as_of: dt.date
    municipality: list[dict]
    prefecture: list[dict]
    area: list[dict]
    match: dict          # how addresses matched: counts per method, per prefecture
    unmatched: list[dict]  # prefecture + start of the address (before any number) + count
    rows_per_file: dict[str, int]
    largest_kw: dict[str, float]  # kind -> largest single facility's output
    solar_high_ratio: int  # solar facilities whose panels are > PV_RATIO_FLAG × their output


def aggregate(release: dt.date, facilities: dict[str, list[Facility]], matcher: Matcher,
              areas: dict[str, str], split: set[str]) -> Result:
    """facilities: prefecture -> its file's facilities."""
    muni: dict[tuple, Sums] = defaultdict(Sums)
    pref: dict[tuple, Sums] = defaultdict(Sums)
    area: dict[tuple, Sums] = defaultdict(Sums)
    area_split: dict[tuple, float] = defaultdict(float)
    how_total: dict[str, int] = defaultdict(int)
    unmatched: dict[tuple, int] = defaultdict(int)
    names: dict[str, str] = {}
    rows_per_file = {}
    largest: dict[str, float] = defaultdict(float)
    high_ratio = 0
    for p in PREFECTURES:
        fs = facilities.get(p)
        if fs is None:
            raise AreaError(f"no facilities given for {p}")
        rows_per_file[p] = len(fs)
        a = areas[p]
        for f in fs:
            largest[f.kind] = max(largest[f.kind], f.output_kw)
            if f.kind == "solar" and f.pv_kw is not None and f.pv_kw > PV_RATIO_FLAG * f.output_kw:
                high_ratio += 1
            m, how = matcher.match(p, f.address)
            how_total[how] += 1
            st = _status(f)
            if m is None:
                unmatched[(p, address_head(p, f.address))] += 1
                code = ""
            else:
                code = m.code
                names[code] = m.name
            muni[(p, code, f.kind, st)].add(f)
            pref[(p, f.kind, st)].add(f)
            area[(a, f.kind, st)].add(f)
            if p in split:
                area_split[(a, f.kind, st)] += f.output_kw
    iso = release.isoformat()
    m_rows = [
        {"as_of": iso, "pref_code": PREF_CODE[p], "prefecture": p, "area": areas[p],
         "muni_code": code, "municipality": names.get(code, ""), "kind": k, "status": st,
         "facilities": s.facilities, "output_kw": _kw(s.output_kw), "pv_kw": _pv(k, s.pv_kw)}
        for (p, code, k, st), s in sorted(muni.items(), key=lambda kv: (PREF_CODE[kv[0][0]], kv[0][1] or "~", kv[0][2], kv[0][3]))
    ]
    p_rows = [
        {"as_of": iso, "pref_code": PREF_CODE[p], "prefecture": p, "area": areas[p],
         "split": "yes" if p in split else "no", "kind": k, "status": st,
         "facilities": s.facilities, "output_kw": _kw(s.output_kw), "pv_kw": _pv(k, s.pv_kw)}
        for (p, k, st), s in sorted(pref.items(), key=lambda kv: (PREF_CODE[kv[0][0]], kv[0][1], kv[0][2]))
    ]
    a_rows = [
        {"as_of": iso, "area": a, "area_name": AREA_NAMES[a], "kind": k, "status": st,
         "facilities": s.facilities, "output_kw": _kw(s.output_kw), "pv_kw": _pv(k, s.pv_kw),
         "output_kw_in_split_prefectures": _kw(area_split.get((a, k, st), 0.0))}
        for (a, k, st), s in sorted(area.items())
    ]
    un = [{"prefecture": p, "starts_with": head, "facilities": n}
          for (p, head), n in sorted(unmatched.items(), key=lambda kv: (-kv[1], PREF_CODE[kv[0][0]], kv[0][1]))]
    return Result(as_of=release, municipality=m_rows, prefecture=p_rows, area=a_rows,
                  match=dict(how_total), unmatched=un, rows_per_file=rows_per_file,
                  largest_kw=dict(largest), solar_high_ratio=high_ratio)


def to_csv(rows: list[dict], fields: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def manifest(result: Result, downloads, code_list_sha: str, fetched_at: str) -> dict:
    return {
        "as_of": result.as_of.isoformat(),
        "fetched_at": fetched_at,
        "page": "https://www.fit-portal.go.jp/PublicInfo",
        "raw_committed": False,
        "files": [{"prefecture": d.prefecture, "file": d.file_name, "bytes": d.bytes,
                   "sha256": d.sha256, "facilities": result.rows_per_file[d.prefecture]}
                  for d in downloads],
        "municipality_code_list_sha256": code_list_sha,
        "address_match": {k: result.match.get(k, 0) for k in ("name", "county", "alias", "none")},
        "largest_facility_kw": {k: result.largest_kw[k] for k in sorted(result.largest_kw)},
        "solar_panels_over_3x_output": result.solar_high_ratio,
        "unmatched": result.unmatched[:50],
    }


def _mw(kw: float) -> str:
    return f"{kw / 1000:,.1f}"


def report(result: Result, man: dict) -> str:
    """CAPACITY.md: what the release says per area, and how far to trust it."""
    total = sum(result.rows_per_file.values())
    match = man["address_match"]
    lines = [
        "# Certified solar capacity per grid area (FIT/FIP portal)",
        "",
        "Rebuilt by `python -m kaze.capacity` (workflow `fetch-capacity.yml`). Do not edit by hand.",
        "",
        f"- release: **as of {result.as_of.isoformat()}** (the portal's 「時点」), "
        f"downloaded {man['fetched_at']}",
        f"- {len(man['files'])} prefecture files, {total:,} facilities of every kind, "
        f"{sum(f['bytes'] for f in man['files']) / 1e6:,.1f} MB of Excel (not committed; sizes and SHA-256 in `manifest.json`)",
        f"- addresses matched to a municipality: {match['name'] + match['county'] + match['alias']:,} "
        f"({match['county']:,} after skipping a county, {match['alias']:,} through a documented alias); "
        f"**{match['none']:,} not matched** (kept in their prefecture, listed below)",
        "",
        "## Solar per area",
        "",
        "MW = sum of the facilities' kW ÷ 1000. *output* is the certified output (発電出力), *panels* the panels' "
        "total (太陽電池の合計出力). *in split prefectures* is how much of the operating output sits in a prefecture "
        "that more than one operator serves, so part of it may belong to a neighbouring area.",
        "",
        "| area | operating facilities | operating output MW | operating panels MW | not reported: facilities | not reported: output MW | operating output in split prefectures |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    by = {(r["area"], r["status"]): r for r in result.area if r["kind"] == "solar"}
    for a, name in AREA_NAMES.items():
        op = by.get((a, "operating"))
        nr = by.get((a, "not_reported"))
        if not op and not nr:
            continue
        op_out = float(op["output_kw"]) if op else 0.0
        sp = float(op["output_kw_in_split_prefectures"]) if op else 0.0
        share = f"{sp / op_out:.0%}" if op_out else "–"
        lines.append(
            f"| {a} {name} | {op['facilities'] if op else 0:,} | {_mw(op_out)} | "
            f"{_mw(float(op['pv_kw'])) if op else '0.0'} | {nr['facilities'] if nr else 0:,} | "
            f"{_mw(float(nr['output_kw'])) if nr else '0.0'} | {_mw(sp)} MW ({share}) |")
    lines += [
        "",
        "## Other kinds (operating output, MW)",
        "",
        "| area | " + " | ".join(k for k in ("wind_onshore", "wind_offshore", "hydro", "biomass", "geothermal", "other")) + " |",
        "|---|" + "---:|" * 6,
    ]
    for a, name in AREA_NAMES.items():
        cells = []
        for k in ("wind_onshore", "wind_offshore", "hydro", "biomass", "geothermal", "other"):
            r = next((r for r in result.area if r["area"] == a and r["kind"] == k and r["status"] == "operating"), None)
            cells.append(_mw(float(r["output_kw"])) if r else "–")
        lines.append(f"| {a} {name} | " + " | ".join(cells) + " |")
    big = ", ".join(f"{k} {_mw(v)} MW" for k, v in sorted(result.largest_kw.items()))
    lines += [
        "",
        f"Largest single facility per kind: {big}. One row can be a whole plant, so the other kinds' "
        "totals say little about renewable output; kaze uses the solar rows.",
        "",
        "## Addresses not matched to a municipality",
        "",
    ]
    if result.unmatched:
        lines += ["| prefecture | address starts with | facilities |", "|---|---|---:|"]
        lines += [f"| {u['prefecture']} | {u['starts_with']} | {u['facilities']} |" for u in result.unmatched[:30]]
        if len(result.unmatched) > 30:
            lines.append(f"| … | {len(result.unmatched) - 30} more | |")
    else:
        lines.append("none.")
    lines += [
        "",
        "## Before using these numbers",
        "",
        "- **Solar under 20 kW is not in the list** (the portal leaves it out), so rooftop solar on houses is missing. "
        "These are certified non-residential facilities, not all the solar there is.",
        "- 'operating' means the operator reported a start of operation (運転開始報告年月). The portal warns that a lapsed "
        "certification can stay listed until the lapse is confirmed, and that paper applications may lag "
        "(see `sources.json`).",
        f"- {result.solar_high_ratio:,} solar facilities list panels of more than {PV_RATIO_FLAG:g}× their output; "
        "they are kept as published.",
        "- Each facility counts once, at its representative address (代表住所). A facility on lots in two municipalities "
        "is counted in the first.",
        "- A prefecture goes to one grid area (the one that serves its prefectural office, as for the weather points). "
        "Shizuoka, Gifu, Mie, Fukui and Hyogo are served by more than one operator, so the last column is the part that "
        "may sit in the wrong area; TEPCO's service area also excludes remote islands, which stay in their prefecture.",
        "- Only certified facilities under FIT/FIP: projects outside the scheme aren't here.",
        "",
        "Source: 再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成 "
        "(METI/ANRE, processed by kaze). Municipalities: 総務省「全国地方公共団体コード」を加工して作成.",
        "",
    ]
    return "\n".join(lines)


def write(result: Result, man: dict, out: Path = OUT) -> list[str]:
    """Write the tables, manifest and report; return the files that changed."""
    from .portal import write_if_changed

    out = Path(out)
    files = {
        "municipality.csv": to_csv(result.municipality, FIELDS_M),
        "prefecture.csv": to_csv(result.prefecture, FIELDS_P),
        "area.csv": to_csv(result.area, FIELDS_A),
        "manifest.json": json.dumps(man, ensure_ascii=False, indent=1) + "\n",
        "CAPACITY.md": report(result, man),
    }
    return [name for name, text in files.items() if write_if_changed(out / name, text.encode("utf-8"))]
