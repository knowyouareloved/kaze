"""Curtailment ledger (roadmap day 07): how much solar and wind each area
switched off, by month, fiscal year and hour of day, checked against the
figures the government and OCCTO publish.

Reads every area folder under `data/grid/raw/` with `kaze.grid.parse` and writes

- `data/grid/curtailment.json`: the ledger per area, plus the checks;
- `data/grid/CURTAILMENT.md`: the same as readable tables.

Definitions (energy-weighted, never a mean of ratios; MWh = MW × 0.5 per slot):

    solar_rate = Σ solar_curtailed ÷ (Σ solar + Σ solar_curtailed)
    wind_rate  = Σ wind_curtailed  ÷ (Σ wind  + Σ wind_curtailed)
    vre_rate   = Σ (solar + wind)_curtailed ÷ Σ (solar + wind + both curtailed)

`solar_mw` and `wind_mw` are *after* curtailment, so generated + curtailed is
what the plants could have made. `vre_rate` is the government's definition
(出力制御率 = 変動再エネ出力制御量 ÷ (変動再エネ出力制御量 + 変動再エネ発電量)),
which is why the checks use it.

Two kinds of curtailed day are counted:

- `curtailed_days`: any slot of the day has solar or wind curtailed > 0;
- `material_days`: the day's solar + wind curtailed energy is at least
  `MATERIAL_DAY_MWH`. With 20 MWh this reproduces OCCTO's published Kyushu
  day count for FY2024 month by month (any threshold in (17, 60] MWh does);
  the smaller days are a few slots of a few MW that OCCTO doesn't count as a
  supply-demand curtailment day. That threshold was *chosen by looking* at
  one area and one year, so it's a finding to re-check, not a law.

Published reference figures live in `data/grid/published_curtailment.json`,
each with its source, page and how it was read. Nothing in this module
hard-codes a published number.

The output has no timestamp, so the same raw files give the same bytes. Run:

    python -m kaze.grid.curtailment
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

from kaze import data
from kaze.grid import parse as gp
from kaze.grid.summary import AREA_NAMES_EN

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "grid" / "raw"
PUBLISHED = ROOT / "data" / "grid" / "published_curtailment.json"
OUT_JSON = ROOT / "data" / "grid" / "curtailment.json"
OUT_MD = ROOT / "data" / "grid" / "CURTAILMENT.md"

MATERIAL_DAY_MWH = 20.0

DEFINITIONS = {
    "solar_rate": "sum(solar_curtailed) / (sum(solar) + sum(solar_curtailed)); solar is after curtailment",
    "wind_rate": "sum(wind_curtailed) / (sum(wind) + sum(wind_curtailed))",
    "vre_rate": "(solar + wind curtailed) / (solar + wind + solar + wind curtailed); the government's 出力制御率",
    "curtailed_days": "days on which any slot has solar or wind curtailed > 0",
    "material_days": f"days whose solar + wind curtailed energy is >= {MATERIAL_DAY_MWH:g} MWh "
                     "(reproduces OCCTO's Kyushu FY2024 day count; see the module docstring)",
    "curtailed_hours": "number of half-hour slots with solar or wind curtailed > 0, times 0.5",
    "fiscal_year": "april to march, named by the year it starts in (FY2024 = 2024-04 .. 2025-03)",
    "complete": "fiscal year: all 12 months present and every day has 48 slots",
    "final": "every slot comes from a file marked 確報 (final); only Kyushu marks its files",
    "hour": "hour of day in JST of each slot's start",
}


def rate(curtailed: float, generated: float) -> float | None:
    """curtailed ÷ (generated + curtailed), rounded to 5 places; None if nothing could be made."""
    den = generated + curtailed
    if not den or math.isnan(den):
        return None
    return round(curtailed / den, 5)


def fiscal_year(ts: pd.Series) -> pd.Series:
    """Japanese fiscal year (april start) of each timestamp."""
    return ts.dt.year - (ts.dt.month < 4).astype(int)


def _prepare(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        raise ValueError("empty table")
    if df["area"].nunique() != 1:
        raise ValueError("the ledger takes one area at a time")
    curt = df["solar_curtailed_mw"].fillna(0) + df["wind_curtailed_mw"].fillna(0)
    return df.assign(
        month=df["start"].dt.strftime("%Y-%m"),
        fy=fiscal_year(df["start"]),
        hour=df["start"].dt.hour,
        solar=df["solar_mw"].fillna(0),
        solar_c=df["solar_curtailed_mw"].fillna(0),
        wind=df["wind_mw"].fillna(0),
        wind_c=df["wind_curtailed_mw"].fillna(0),
        vre_c=curt,
        curtailed_slot=curt > 0,
    )


def _totals(g: pd.DataFrame, min_day_mwh: float) -> dict:
    """The ledger fields for any group of slots (a month, a fiscal year)."""
    s, sc, w, wc = (float(g[c].sum()) for c in ("solar", "solar_c", "wind", "wind_c"))
    day_mwh = g.groupby("date")["vre_c"].sum() * 0.5
    per_day = g.groupby("date")["slot"].nunique()
    peak = g.loc[g["solar_c"].idxmax()] if sc > 0 else None
    return {
        "days": int(per_day.size),
        "complete_days": int((per_day == gp.SLOTS_PER_DAY).sum()),
        "final": bool(g["final"].all()),
        "solar_mwh": round(s * 0.5),
        "solar_curtailed_mwh": round(sc * 0.5),
        "wind_mwh": round(w * 0.5),
        "wind_curtailed_mwh": round(wc * 0.5),
        "solar_rate": rate(sc, s),
        "wind_rate": rate(wc, w),
        "vre_rate": rate(sc + wc, s + w),
        "curtailed_days": int((day_mwh > 0).sum()),
        "material_days": int((day_mwh >= min_day_mwh).sum()),
        "curtailed_hours": float(g["curtailed_slot"].sum()) * 0.5,
        "max_solar_curtailed_mw": None if peak is None else round(float(peak["solar_c"]), 1),
        "max_solar_curtailed_at": None if peak is None else peak["start"].isoformat(),
    }


def ledger(df: pd.DataFrame, min_day_mwh: float = MATERIAL_DAY_MWH) -> dict:
    """Tidy table of one area -> the area's block of curtailment.json."""
    d = _prepare(df)
    by_month = [{"month": m, **_totals(g, min_day_mwh)} for m, g in d.groupby("month")]
    by_fy = []
    for fy, g in d.groupby("fy"):
        t = _totals(g, min_day_mwh)
        months = sorted(g["month"].unique())
        expected = pd.date_range(f"{fy}-04-01", f"{fy + 1}-03-31", freq="D").size
        t["months"] = len(months)
        t["complete"] = len(months) == 12 and t["complete_days"] == t["days"] == expected
        by_fy.append({"fiscal_year": int(fy), **t})
    hours = d.groupby("hour").agg(sc=("solar_c", "sum"), s=("solar", "sum"),
                                  slots=("curtailed_slot", "sum"))
    total_sc = float(d["solar_c"].sum())
    by_hour = []
    for h in range(24):
        if h in hours.index:
            r = hours.loc[h]
            by_hour.append({
                "hour": h,
                "solar_rate": rate(float(r["sc"]), float(r["s"])),
                "share_of_curtailed": round(float(r["sc"]) / total_sc, 4) if total_sc else None,
                "curtailed_slots": int(r["slots"]),
            })
        else:
            by_hour.append({"hour": h, "solar_rate": None, "share_of_curtailed": None, "curtailed_slots": 0})
    return {"by_month": by_month, "by_fiscal_year": by_fy, "by_hour": by_hour}


# ------------------------------------------------------------ published figures

_KWH = re.compile(r"^\s*([\d,]+(?:\.\d+)?)\s*(億|万)?\s*kWh\s*$")
_UNIT = {"億": 1e8, "万": 1e4, None: 1.0}


def parse_kwh(text: str) -> tuple[float, float]:
    """'7.5億kWh' -> (7.5e8, 1e7): the value in kWh and the size of its last
    printed digit, so a comparison can allow for the publisher's rounding."""
    m = _KWH.match(text)
    if not m:
        raise ValueError(f"not an energy figure: {text!r}")
    num, unit = m.group(1).replace(",", ""), _UNIT[m.group(2)]
    decimals = len(num.split(".")[1]) if "." in num else 0
    return float(num) * unit, unit / 10 ** decimals


def _pct_decimals(text: str) -> int:
    return len(text.split(".")[1]) if "." in text else 0


def compare_fiscal_year(ledgers: dict, published: dict) -> list[dict]:
    """Our vre_rate and curtailed energy vs each published fiscal-year figure."""
    fy_rows = {(a, r["fiscal_year"]): r for a, b in ledgers.items() for r in b["by_fiscal_year"]}
    out = []
    for p in published.get("fiscal_year", []):
        entry = {"areas": p["areas"], "fiscal_year": p["fiscal_year"], "source": p["source"],
                 "published_rate_pct": p.get("rate_pct"), "published_curtailed": p["curtailed"],
                 "note": p.get("note", ""), "why_ours_differs": p.get("why_ours_differs", "")}
        found = [fy_rows.get((a, p["fiscal_year"])) for a in p["areas"]]
        if any(r is None for r in found):
            entry["status"] = "no data"
            entry["why"] = "no files for " + ", ".join(a for a, r in zip(p["areas"], found) if r is None)
            out.append(entry)
            continue
        rows = [r for r in found if r is not None]
        complete = all(r["complete"] for r in rows)
        cur_mwh = sum(r["solar_curtailed_mwh"] + r["wind_curtailed_mwh"] for r in rows)
        gen_mwh = sum(r["solar_mwh"] + r["wind_mwh"] for r in rows)
        ours_rate = rate(cur_mwh, gen_mwh)
        pub_kwh, precision = parse_kwh(p["curtailed"])
        ours_kwh = cur_mwh * 1000.0
        # the publisher's rounding: ± half the last printed digit, unless the
        # entry says otherwise (a sum of two rounded figures can be off by two halves)
        allowed = float(p.get("tolerance_kwh", precision / 2))
        energy_ok = abs(ours_kwh - pub_kwh) <= allowed + 1e-6
        entry.update({
            "complete": complete,
            "ours_curtailed_mwh": cur_mwh,
            "ours_rate_pct": None if ours_rate is None else round(ours_rate * 100, 3),
            "published_curtailed_mwh": pub_kwh / 1000.0,
            "diff_mwh": round(cur_mwh - pub_kwh / 1000.0),
            "energy_agrees": energy_ok,
        })
        if p.get("rate_pct") is not None and ours_rate is not None:
            dec = _pct_decimals(p["rate_pct"])
            entry["rate_agrees"] = abs(ours_rate * 100 - float(p["rate_pct"])) <= 0.5 * 10 ** -dec + 1e-9
        else:
            entry["rate_agrees"] = None
        if not complete:
            entry["status"] = "incomplete year"
        elif energy_ok and entry["rate_agrees"] is not False:
            entry["status"] = "agrees"
        else:
            entry["status"] = "differs"
        out.append(entry)
    return out


def compare_days(ledgers: dict, published: dict) -> list[dict]:
    """Our curtailed and material days per month vs a published monthly day count."""
    out = []
    for p in published.get("days", []):
        months = {r["month"]: r for r in ledgers.get(p["area"], {}).get("by_month", [])}
        rows = []
        for m, n in p["by_month"].items():
            r = months.get(m)
            rows.append({"month": m, "published": n,
                         "curtailed_days": None if r is None else r["curtailed_days"],
                         "material_days": None if r is None else r["material_days"]})
        have = [r for r in rows if r["curtailed_days"] is not None]
        out.append({
            "area": p["area"], "fiscal_year": p["fiscal_year"], "source": p["source"],
            "scope": p.get("scope", ""), "why_ours_differs": p.get("why_ours_differs", ""), "months": rows,
            "published_total": sum(r["published"] for r in rows),
            "curtailed_days_total": sum(r["curtailed_days"] for r in have) if have else None,
            "material_days_total": sum(r["material_days"] for r in have) if have else None,
            "material_matches_every_month": bool(have) and len(have) == len(rows)
            and all(r["material_days"] == r["published"] for r in rows),
        })
    return out


def compare_part_year(ledgers: dict, published: dict) -> list[dict]:
    """Our curtailed energy over a run of months vs an operator's own total for
    the same months. A fiscal year can agree by luck, or differ without saying
    when; part of a year narrows it down (see notes/r1 on Hokuriku)."""
    out = []
    for p in published.get("part_year", []):
        rows = [r for r in ledgers.get(p["area"], {}).get("by_month", []) if p["from"] <= r["month"] <= p["to"]]
        entry = {"area": p["area"], "from": p["from"], "to": p["to"], "source": p["source"],
                 "published_curtailed": p["curtailed"]}
        months = len(pd.period_range(p["from"], p["to"], freq="M"))
        if len(rows) < months or any(r["complete_days"] < r["days"] for r in rows):
            out.append({**entry, "status": "no data"})
            continue
        ours = sum(r["solar_curtailed_mwh"] + r["wind_curtailed_mwh"] for r in rows)
        pub_kwh, precision = parse_kwh(p["curtailed"])
        # the publisher's rounding, plus ours: each month's solar and wind are stored in whole MWh
        allowed = precision / 2 + 500 * 2 * len(rows)
        out.append({**entry, "ours_curtailed_mwh": ours, "diff_mwh": round(ours - pub_kwh / 1000),
                    "status": "agrees" if abs(ours * 1000 - pub_kwh) <= allowed else "differs"})
    return out


# ------------------------------------------------------------------ build

def build(raw: Path = RAW, published_path: Path = PUBLISHED,
          min_day_mwh: float = MATERIAL_DAY_MWH, store: Path | None = None) -> dict:
    """Since day 08 the data comes through `kaze.data.load()` (the Parquet
    store, refreshed from `raw` first); an area with a file that doesn't parse
    is still skipped whole, as before."""
    out: dict = {"definitions": DEFINITIONS, "material_day_mwh": min_day_mwh, "areas": {}, "skipped": {}}
    data.build(raw, store)
    for area, why in data.areas(raw, store).items():
        if why:
            out["skipped"][area] = why
            continue
        df = data.load(area, raw=raw, store=store, refresh=False)
        out["areas"][area] = {"name": AREA_NAMES_EN.get(area, area),
                              "first": str(df["start"].min()), "last": str(df["start"].max()),
                              **ledger(df, min_day_mwh)}
    published = {}
    if published_path.exists():
        published = json.loads(published_path.read_text(encoding="utf-8"))
    out["checks"] = {
        "sources": published.get("sources", {}),
        "fiscal_year": compare_fiscal_year(out["areas"], published),
        "days": compare_days(out["areas"], published),
    }
    if published.get("part_year"):
        out["checks"]["part_year"] = compare_part_year(out["areas"], published)
    return out


# ---------------------------------------------------------------- report

def _pct(v: float | None, places: int = 2) -> str:
    return "–" if v is None else f"{v * 100:.{places}f}%"


def row_rate(r: dict, kind: str) -> float | None:
    """A ledger row's rate worked out again from its MWh, unrounded, for display.

    The stored rates are rounded to 5 places, and formatting one of those as a
    percentage with 2 decimals rounds a second time: Kyushu's FY2025 solar rate
    is 5.935...%, stored as 0.05935 and shown as 5.93%. kind: solar, wind or vre."""
    parts = ("solar", "wind") if kind == "vre" else (kind,)
    cur = sum(r[f"{k}_curtailed_mwh"] for k in parts)
    den = sum(r[f"{k}_mwh"] for k in parts) + cur
    if r.get(f"{kind}_rate") is None or not den:
        return None
    return cur / den


def _gwh(mwh: float) -> str:
    return f"{mwh / 1000:,.1f}"


def report_md(led: dict) -> str:
    """The ledger and its checks as markdown tables (generated; edit the code, not the file)."""
    L = ["# curtailment ledger", "",
         "_generated by `python -m kaze.grid.curtailment` from `data/grid/raw/` and "
         "`data/grid/published_curtailment.json`; don't edit by hand._", "",
         "Definitions are in `data/grid/curtailment.json` (`definitions`). Rates are energy-weighted; "
         "`vre` = solar + wind, the government's 出力制御率. GWh are solar + wind unless the column says solar.", ""]
    L += ["## by fiscal year", "",
          "| area | FY | complete | solar GWh | solar curtailed GWh | solar rate | wind rate | vre rate "
          "| curtailed days | material days | curtailed hours |",
          "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for area, b in led["areas"].items():
        for r in b["by_fiscal_year"]:
            L.append(f"| {area} {b['name']} | {r['fiscal_year']} | {'yes' if r['complete'] else 'no'} "
                     f"| {_gwh(r['solar_mwh'])} | {_gwh(r['solar_curtailed_mwh'])} | {_pct(row_rate(r, 'solar'))} "
                     f"| {_pct(row_rate(r, 'wind'))} | {_pct(row_rate(r, 'vre'))} | {r['curtailed_days']} "
                     f"| {r['material_days']} | {r['curtailed_hours']:g} |")
    checks = led.get("checks", {})
    srcs = checks.get("sources", {})
    if checks.get("fiscal_year"):
        L += ["", "## check: fiscal-year totals vs published", "",
              "| areas | FY | ours: vre curtailed GWh | published | ours: vre rate | published rate | status | note |",
              "|---|---|---:|---|---:|---:|---|---|"]
        for c in checks["fiscal_year"]:
            ours_g = _gwh(c["ours_curtailed_mwh"]) if "ours_curtailed_mwh" in c else "–"
            ours_r = f"{c['ours_rate_pct']:.2f}%" if c.get("ours_rate_pct") is not None else "–"
            pub_r = f"{c['published_rate_pct']}%" if c.get("published_rate_pct") is not None else "–"
            why = c.get("why", "")
            note = "; ".join(x for x in (why, c.get("note", ""), c.get("why_ours_differs", "")) if x)
            L.append(f"| {'+'.join(c['areas'])} | {c['fiscal_year']} | {ours_g} | {c['published_curtailed']} "
                     f"| {ours_r} | {pub_r} | **{c['status']}** | {note} |")
    if checks.get("part_year"):
        L += ["", "## check: part of a year vs the operators' own totals", "",
              "| area | months | ours: vre curtailed GWh | published | difference GWh | status |",
              "|---|---|---:|---|---:|---|"]
        for c in checks["part_year"]:
            ours_g = f"{c['ours_curtailed_mwh'] / 1000:,.2f}" if "ours_curtailed_mwh" in c else "–"
            diff_g = f"{c['diff_mwh'] / 1000:+,.2f}" if "diff_mwh" in c else "–"
            L.append(f"| {c['area']} | {c['from']} → {c['to']} | {ours_g} | {c['published_curtailed']} "
                     f"| {diff_g} | **{c['status']}** |")
    for c in checks.get("days", []):
        L += ["", f"## check: curtailed days per month, area {c['area']}, FY{c['fiscal_year']}", "",
              f"published: {c['scope']}", "",
              "| month | published | ours: any curtailment | ours: material days |", "|---|---:|---:|---:|"]
        for r in c["months"]:
            L.append(f"| {r['month']} | {r['published']} | {r['curtailed_days'] if r['curtailed_days'] is not None else '–'} "
                     f"| {r['material_days'] if r['material_days'] is not None else '–'} |")
        L.append(f"| **total** | **{c['published_total']}** | **{c['curtailed_days_total']}** "
                 f"| **{c['material_days_total']}** |")
        L.append("")
        L.append(f"material days (≥ {led['material_day_mwh']:g} MWh) match every month: "
                 f"**{'yes' if c['material_matches_every_month'] else 'no'}**")
        if c.get("why_ours_differs"):
            L += ["", c["why_ours_differs"]]
    if srcs:
        L += ["", "## sources", ""]
        for key, s in srcs.items():
            L.append(f"- `{key}`: {s.get('publisher', '')}, 「{s.get('title', '')}」, {s.get('date', '')}, "
                     f"{s.get('where', '')}. <{s.get('url', '')}> (read {s.get('read_on', '')})")
    if led.get("skipped"):
        L += ["", "## skipped", ""] + [f"- {a}: {why}" for a, why in led["skipped"].items()]
    return "\n".join(L) + "\n"


def write(led: dict, out_json: Path = OUT_JSON, out_md: Path = OUT_MD) -> list[Path]:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(led, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out_md.write_text(report_md(led), encoding="utf-8")
    return [out_json, out_md]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Curtailment ledger by area x month / fiscal year / hour, "
                                             "checked against published figures.")
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--published", type=Path, default=PUBLISHED)
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-md", type=Path, default=OUT_MD)
    ap.add_argument("--min-day-mwh", type=float, default=MATERIAL_DAY_MWH)
    args = ap.parse_args(argv)
    led = build(args.raw, args.published, args.min_day_mwh)
    for p in write(led, args.out_json, args.out_md):
        print(f"wrote {p}")
    for c in led["checks"]["fiscal_year"]:
        ours = f"{c['ours_rate_pct']:.2f}%" if c.get("ours_rate_pct") is not None else "–"
        print(f"FY{c['fiscal_year']} {'+'.join(c['areas']):<6} ours {ours:>7}  published "
              f"{(c['published_rate_pct'] or '–') + '%':>6} {c['published_curtailed']:<12} {c['status']}")
    for c in led["checks"]["days"]:
        print(f"days {c['area']} FY{c['fiscal_year']}: published {c['published_total']}, any "
              f"{c['curtailed_days_total']}, material {c['material_days_total']}, "
              f"every month matches: {c['material_matches_every_month']}")
    for area, why in led["skipped"].items():
        print(f"{area} skipped: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
