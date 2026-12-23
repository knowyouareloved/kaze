"""The data file behind the web page (roadmap day 12).

The page at hiroyukisen.com/kaze is static files in `site/`, served as they
are. Only `site/` is published, so the page can't read `data/` directly. This
module cuts the few numbers it needs out of two committed files

- `data/grid/summary.json` (day 06, solar share of demand by month x hour)
- `data/grid/curtailment.json` (day 07, the curtailment ledger)

and writes them to `site/data/areas.json`. It calculates one thing only:

    curtailed_share = potential_solar_share - solar_share

i.e. the solar that was switched off, as a share of the area's demand in the
same hours. Both inputs are rounded to 4 decimals, so it is right to within
0.01 percentage points.

The two inputs are rebuilt one after the other by the fetch workflow. If one
of those steps failed they describe different data, so an area whose first or
last half hour or months differ between them is an error here, and the page
keeps the last version that was consistent.

No timestamp in the output: same inputs, same bytes, no commit. Run it:

    python -m kaze.publish
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "data" / "grid" / "summary.json"
LEDGER = ROOT / "data" / "grid" / "curtailment.json"
OUT = ROOT / "site" / "data" / "areas.json"

YEARS_SHOWN = 3  # the page's table: the newest fiscal years, the last one still running


def _curtailed_share(potential: list, solar: list) -> list:
    """Cell by cell, potential minus delivered; None (no data) stays None."""
    out: list[float | None] = []
    for p, s in zip(potential, solar, strict=True):
        if p is None or s is None:
            out.append(None)
            continue
        if p < s:
            raise ValueError(f"potential share {p} is below the delivered share {s}")
        out.append(round(p - s, 4))
    return out


def _pick(row: dict, *keys: str) -> dict:
    return {k: row[k] for k in keys}


def area_block(code: str, s: dict, c: dict) -> dict:
    """One area's entry, from its block in the summary and in the ledger."""
    ledger_months = [r["month"] for r in c["by_month"]]
    for what, a, b in (("first slot", s["first"], c["first"]), ("last slot", s["last"], c["last"]),
                       ("months", s["months"], ledger_months)):
        if a != b:
            raise ValueError(f"area {code}: {what} differs between summary.json ({a}) and "
                             f"curtailment.json ({b}); rebuild both before publishing")
    return {
        "code": code,
        "name": s["name"],
        "credit": s["credit"],
        "first": s["first"],
        "last": s["last"],
        "fiscal_years": [
            _pick(r, "fiscal_year", "complete", "solar_mwh", "solar_curtailed_mwh", "solar_rate", "material_days")
            for r in c["by_fiscal_year"]
        ],
        "months": [
            _pick(r, "month", "days", "solar_mwh", "solar_curtailed_mwh", "solar_rate", "material_days")
            for r in c["by_month"]
        ],
        "solar_share": s["solar_share"],
        "curtailed_share": [
            _curtailed_share(p, d) for p, d in zip(s["potential_solar_share"], s["solar_share"], strict=True)
        ],
    }


def build(summary: dict, ledger: dict) -> dict:
    """The whole page file. An area only one of the inputs knows is an error."""
    if set(summary["areas"]) != set(ledger["areas"]):
        odd = sorted(set(summary["areas"]) ^ set(ledger["areas"]))
        raise ValueError(f"areas {odd} are in only one of summary.json and curtailment.json")
    if not summary["areas"]:
        raise ValueError("no areas to publish")
    areas = [area_block(code, summary["areas"][code], ledger["areas"][code]) for code in sorted(summary["areas"])]
    newest = max(r["fiscal_year"] for a in areas for r in a["fiscal_years"])
    return {
        "definitions": {
            "solar_share": "solar delivered / demand, same hours; one row per month, one value per hour of day (JST)",
            "curtailed_share": "solar switched off / demand, same hours; potential_solar_share - solar_share",
            "solar_rate": "solar switched off / (solar delivered + solar switched off)",
            "material_days": f"days with at least {ledger['material_day_mwh']:g} MWh of solar + wind switched off",
            "fiscal_year": "april to march, named by the year it starts in",
        },
        "fiscal_years": list(range(newest - YEARS_SHOWN + 1, newest + 1)),
        "areas": areas,
    }


def dumps(page: dict) -> str:
    """JSON with one line per month or fiscal year, so a daily update is a
    small diff and the file stays small."""
    def compact(obj: object) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    out = ["{"]
    out.append(f' "definitions": {compact(page["definitions"])},')
    out.append(f' "fiscal_years": {compact(page["fiscal_years"])},')
    out.append(' "areas": [')
    for i, a in enumerate(page["areas"]):
        fields = []
        for k, v in a.items():
            if isinstance(v, list):
                rows = ",\n".join("    " + compact(r) for r in v)
                fields.append(f'   {json.dumps(k)}: [\n{rows}\n   ]')
            else:
                fields.append(f"   {json.dumps(k)}: {compact(v)}")
        out.append("  {\n" + ",\n".join(fields) + "\n  }" + ("," if i < len(page["areas"]) - 1 else ""))
    out += [" ]", "}"]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="summary.json + curtailment.json -> site/data/areas.json")
    ap.add_argument("--summary", type=Path, default=SUMMARY)
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    page = build(json.loads(args.summary.read_text(encoding="utf-8")),
                 json.loads(args.ledger.read_text(encoding="utf-8")))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(dumps(page), encoding="utf-8")
    newest = max(a["last"] for a in page["areas"])
    print(f"wrote {args.out}: {len(page['areas'])} areas, {args.out.stat().st_size / 1000:.0f} kB, "
          f"newest half hour {newest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
