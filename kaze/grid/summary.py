"""First look at the grid data: how much of each area's demand solar covers,
by month and by hour of the day (roadmap day 06).

Reads every area folder under `data/grid/raw/` with `kaze.grid.parse`, and
writes

- `data/grid/summary.json`: per area, per month (YYYY-MM) and hour of day
  (JST, from each slot's start), the solar share of demand, plus monthly
  totals and what the validator said about the area;
- `site/heatmaps/solar-share-<area>.svg`: an hour × month heatmap per area.

Definitions (all from the tidy columns, energy-weighted, never a mean of ratios):

    solar_share           = Σ solar_mw ÷ Σ demand_mw
    potential_solar_share = Σ (solar_mw + solar_curtailed_mw) ÷ Σ demand_mw

over the slots in the cell. `solar_mw` is *after* curtailment, so the first
is what solar actually delivered and the second what it could have. A share
above 100% is possible: at noon an area can make more solar than it uses and
export or pump the rest. MWh = MW × 0.5 per half-hour slot.

The output has no timestamp, so re-running on the same raw files gives the
same bytes (and no commit). Run it:

    python -m kaze.grid.summary
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from html import escape
from pathlib import Path

import pandas as pd

from kaze import data
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "grid" / "raw"
SOURCES = ROOT / "data" / "grid" / "sources.json"
OUT_JSON = ROOT / "data" / "grid" / "summary.json"
OUT_SVG = ROOT / "site" / "heatmaps"

AREA_NAMES_EN = {
    "01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
    "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa",
}

DEFINITIONS = {
    "solar_share": "sum(solar_mw) / sum(demand_mw) over the cell's half-hour slots; solar is after curtailment",
    "potential_solar_share": "sum(solar_mw + solar_curtailed_mw) / sum(demand_mw); what solar could have covered",
    "hour": "hour of day in JST of each slot's start (slots 00:00 and 00:30 are hour 0)",
    "mwh": "MW averages x 0.5 h per slot, summed",
    "final": "true only if every slot in the month comes from a file marked 確報 (final); only Kyushu marks its files",
}


def _share(num: float, den: float) -> float | None:
    if not den or math.isnan(den) or math.isnan(num):
        return None
    return round(num / den, 4)


def summarize(df: pd.DataFrame) -> dict:
    """Tidy table of one area -> the area's block of summary.json."""
    if df.empty:
        raise ValueError("empty table")
    if df["area"].nunique() != 1:
        raise ValueError("summarize() takes one area at a time")
    d = df.assign(
        month=df["start"].dt.strftime("%Y-%m"),
        hour=df["start"].dt.hour,
        potential=df["solar_mw"] + df["solar_curtailed_mw"],
    )
    months = sorted(d["month"].unique())
    cells = d.groupby(["month", "hour"]).agg(solar=("solar_mw", "sum"), potential=("potential", "sum"),
                                             demand=("demand_mw", "sum"))
    share, potential = [], []
    for m in months:
        row_s, row_p = [], []
        for h in range(24):
            if (m, h) in cells.index:
                c = cells.loc[(m, h)]
                row_s.append(_share(c["solar"], c["demand"]))
                row_p.append(_share(c["potential"], c["demand"]))
            else:
                row_s.append(None)
                row_p.append(None)
        share.append(row_s)
        potential.append(row_p)

    by_month = []
    for m, g in d.groupby("month"):
        per_day = g.groupby("date")["slot"].nunique()
        by_month.append({
            "month": m,
            "days": int(per_day.size),
            "complete_days": int((per_day == gp.SLOTS_PER_DAY).sum()),
            "final": bool(g["final"].all()),
            "solar_mwh": round(float(g["solar_mw"].sum()) * 0.5),
            "solar_curtailed_mwh": round(float(g["solar_curtailed_mw"].sum()) * 0.5),
            "demand_mwh": round(float(g["demand_mw"].sum()) * 0.5),
            "solar_share": _share(g["solar_mw"].sum(), g["demand_mw"].sum()),
            "potential_solar_share": _share(g["potential"].sum(), g["demand_mw"].sum()),
        })
    peak = max(((v, m, h) for m, row in zip(months, share) for h, v in enumerate(row) if v is not None),
               default=(None, None, None))
    return {
        "months": months,
        "hours": list(range(24)),
        "solar_share": share,
        "potential_solar_share": potential,
        "by_month": by_month,
        "peak_cell": {"solar_share": peak[0], "month": peak[1], "hour": peak[2]},
    }


def build(raw: Path = RAW, sources: Path = SOURCES, store: Path | None = None) -> dict:
    """Validate and summarise every area folder that has monthly CSVs. Since
    day 08 the rows come through `kaze.data.load()` (the Parquet store,
    refreshed from `raw` first); an area with a file that doesn't parse is
    still skipped whole."""
    credits = {}
    if sources.exists():
        meta = json.loads(sources.read_text(encoding="utf-8"))
        credits = {a: v.get("credit", "") for a, v in meta.get("areas", {}).items()}
    out: dict = {"definitions": DEFINITIONS, "areas": {}, "skipped": {}}
    data.build(raw, store)
    for area, why in data.areas(raw, store).items():
        if why:
            out["skipped"][area] = why
            continue
        df = data.load(area, raw=raw, store=store, refresh=False)
        rep = gp.validate(df)
        block: dict = {
            "name": AREA_NAMES_EN.get(area, area),
            "credit": credits.get(area, ""),
            "files": int(df["source_file"].nunique()),
            "first": str(df["start"].min()),
            "last": str(df["start"].max()),
            "rows": len(df),
            "validation": {"errors": rep.errors, "warnings": len(rep.warnings)},
        }
        block.update(summarize(df))
        out["areas"][area] = block
    return out


# ---------------------------------------------------------------- heatmap

# sequential blue ramp, light -> dark (validated default palette, steps 100..700).
# one fixed scale for every area (0 -> 80%; the highest cell on 2026-12-11 is
# Chugoku at 73%), so the maps can be compared side by side.
RAMP = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
        "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"]
ZERO = "#f1f3f5"   # share is 0 (night): recedes to the surface
EMPTY = "#ffffff"  # no data for that cell
INK, MUTED = "#1f2328", "#59636e"


def color_for(share: float | None, vmax: float = 1.0) -> str:
    """Share -> fill. None = no data, 0 (or below) = night grey, then the ramp
    in equal steps up to vmax; anything >= vmax gets the darkest step."""
    if share is None:
        return EMPTY
    if share <= 0.005:
        return ZERO
    i = min(len(RAMP) - 1, int(share / vmax * len(RAMP)))
    return RAMP[i]


def heatmap_svg(area: str, block: dict, vmax: float = 0.8, cell: int = 14) -> str:
    """One area's hour (rows) × month (columns) heatmap as a standalone SVG.
    Every cell has a <title> so hovering shows the exact value."""
    months, share = block["months"], block["solar_share"]
    left, top, legend_h = 46, 44, 46
    w = max(left + cell * len(months) + 16, 460)  # room for title and legend
    h = top + cell * 24 + 34 + legend_h
    name = block.get("name", area)
    t = [
        (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
         f'font-family="system-ui, -apple-system, Segoe UI, sans-serif" role="img" '
         f'aria-label="{escape(name)}: solar share of demand by hour and month">'),
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        (f'<text x="{left}" y="18" font-size="13" font-weight="600" fill="{INK}">'
         f'{escape(name)} ({area}): solar share of demand</text>'),
        (f'<text x="{left}" y="34" font-size="10" fill="{MUTED}">hour of day (JST) × month · '
         f'{months[0]} → {months[-1]} · solar after curtailment</text>'),
    ]
    for hr in range(24):
        y = top + hr * cell
        if hr % 3 == 0:
            t.append(f'<text x="{left - 6}" y="{y + cell * 0.75:.1f}" font-size="9" fill="{MUTED}" '
                     f'text-anchor="end">{hr:02d}:00</text>')
    for j, m in enumerate(months):
        x = left + j * cell
        for hr in range(24):
            v = share[j][hr]
            label = "no data" if v is None else f"{v * 100:.1f}%"
            t.append(f'<rect x="{x}" y="{top + hr * cell}" width="{cell - 1}" height="{cell - 1}" rx="1" '
                     f'fill="{color_for(v, vmax)}"><title>{m} {hr:02d}:00–{hr:02d}:59 · {label}</title></rect>')
        if j == 0 or (m.endswith(("-01", "-04", "-07", "-10")) and j >= 4):
            t.append(f'<text x="{x}" y="{top + 24 * cell + 12}" font-size="9" fill="{MUTED}">'
                     f'{m if m.endswith("-01") or j == 0 else m[5:]}</text>')
    # legend
    ly = top + 24 * cell + 28
    t.append(f'<text x="{left}" y="{ly + 9}" font-size="9" fill="{MUTED}">0%</text>')
    sw = 12
    for i, c in enumerate([ZERO, *RAMP]):
        t.append(f'<rect x="{left + 18 + i * sw}" y="{ly}" width="{sw}" height="10" fill="{c}"/>')
    t.append(f'<text x="{left + 22 + 14 * sw}" y="{ly + 9}" font-size="9" fill="{MUTED}">'
             f'≥{vmax * 100:.0f}% of demand</text>')
    t.append(f'<text x="{left}" y="{ly + 26}" font-size="8" fill="{MUTED}">'
             f'{escape(block.get("credit", ""))} · kaze, data/grid/summary.json</text>')
    t.append("</svg>")
    return "\n".join(t) + "\n"


def write(summary: dict, out_json: Path = OUT_JSON, out_svg: Path = OUT_SVG) -> list[Path]:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    written = [out_json]
    out_svg.mkdir(parents=True, exist_ok=True)
    for area, block in summary["areas"].items():
        p = out_svg / f"solar-share-{area}.svg"
        p.write_text(heatmap_svg(area, block), encoding="utf-8")
        written.append(p)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Solar share by area x month x hour -> summary.json + heatmaps.")
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-svg", type=Path, default=OUT_SVG)
    args = ap.parse_args(argv)
    s = build(args.raw)
    for p in write(s, args.out_json, args.out_svg):
        print(f"wrote {p}")
    for area, b in s["areas"].items():
        pk = b["peak_cell"]
        print(f"{area} {b['name']:<9} {b['months'][0]}→{b['months'][-1]}  validation errors: "
              f"{len(b['validation']['errors'])}  peak {pk['solar_share']:.0%} ({pk['month']} {pk['hour']:02d}h)")
    for area, why in s["skipped"].items():
        print(f"{area} skipped: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
