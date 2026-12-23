"""`data/weather/WEATHER.md`: which point-months are on disk, whether each
passes the checks, which grid cell Open-Meteo answered with, and how much of
the backfill is left. Rebuilt by `fetch-weather.yml` after every run."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

from kaze.grid.fetch import month_range, parse_month
from kaze.weather import fetch as wf
from kaze.weather import parse as wpp
from kaze.weather import points as wp

AREA_NAMES = {"01": "Hokkaido", "02": "Tohoku", "03": "Tokyo", "04": "Chubu", "05": "Hokuriku",
              "06": "Kansai", "07": "Chugoku", "08": "Shikoku", "09": "Kyushu", "10": "Okinawa"}


def _mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB"


@dataclass
class _Coverage:
    """What is on disk for one point."""
    point: wp.Point
    months: list[tuple[int, int]]
    ok: int
    grid: tuple[float, float, float] | None
    bytes: int


def build(today: dt.date, raw: Path = wpp.RAW, points: list[wp.Point] | None = None,
          cfg: dict | None = None, budget: int | None = None) -> str:
    cfg = cfg or wp.load_config()
    points = points if points is not None else wp.load_points()
    first = parse_month(cfg["first_month"])
    last = wf.last_closed_month(today, int(cfg["delay_days"]))
    expected = month_range(first, last)
    manifest = wf.read_manifest(raw)

    per_point: dict[str, _Coverage] = {}
    failing: list[wpp.Report] = []
    warned: list[wpp.Report] = []
    for p in points:
        fs = wpp.files(raw, p.area, p.id)
        months = sorted(wpp.month_of(f) for f in fs)
        ok = 0
        grid = None
        for f in fs:
            rep = wpp.check_file(f, cfg)
            if rep.ok:
                ok += 1
                grid = rep.grid or grid
            else:
                failing.append(rep)
            if rep.warnings:
                warned.append(rep)
        size = sum(f.stat().st_size for f in fs)
        per_point[p.id] = _Coverage(p, months, ok, grid, size)

    todo = wf.plan(points, cfg, today, raw, manifest)
    n_files = sum(len(v.months) for v in per_point.values())
    n_ok = sum(v.ok for v in per_point.values())
    n_bytes = sum(v.bytes for v in per_point.values())
    n_expected = len(expected) * len(points)

    out = ["# weather: observed (ERA5 via Open-Meteo)", "",
           "_built by `python -m kaze.weather --report`; do not edit by hand. "
           "what the files are, the point list and the credit: `data/weather/sources.json`._", "",
           f"Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `{cfg['model']}`, "
           "processed by kaze. Generated using Copernicus Climate Change Service information.", "",
           "## coverage", "",
           f"as of {today.isoformat()} (JST): {len(points)} points, months {expected[0][0]}-{expected[0][1]:02d} "
           f"→ {last[0]}-{last[1]:02d} ({len(expected)} months, the newest closed month after the "
           f"{cfg['delay_days']}-day delay).", "",
           f"- point-months on disk: **{n_files:,} of {n_expected:,}** ({n_files / n_expected:.1%}), "
           f"{n_ok:,} passing the checks, {_mb(n_bytes)} of raw JSON",
           f"- still to fetch: {sum(t.reason != 'recheck' for t in todo):,} point-months"
           + (f" (about {-(-sum(t.reason != 'recheck' for t in todo) // budget)} more runs at {budget} a run)"
              if budget else "")
           + f"; due for their one re-check: {sum(t.reason == 'recheck' for t in todo):,}",
           "- each run asks for the newest missing months first, so 2024 onwards (where the 30-minute grid "
           "data is) fills before the older history.", "",
           "| area | points | point-months | of | passing | first | last | raw |",
           "|---|---:|---:|---:|---:|---|---|---:|"]
    for a in sorted({p.area for p in points}):
        vs = [v for v in per_point.values() if v.point.area == a]
        months = sorted({m for v in vs for m in v.months})
        out.append(f"| {a} {AREA_NAMES.get(a, '')} | {len(vs)} | {sum(len(v.months) for v in vs):,} | "
                   f"{len(expected) * len(vs):,} | {sum(v.ok for v in vs):,} | "
                   + (f"{months[0][0]}-{months[0][1]:02d} | {months[-1][0]}-{months[-1][1]:02d}" if months else " | ")
                   + f" | {_mb(sum(v.bytes for v in vs))} |")

    out += ["", "## points", "",
            "asked = the coordinates kaze sends (the prefectural office, approximate); "
            "cell = the ERA5 grid cell Open-Meteo answered with (latitude, longitude, elevation in m), "
            "read from the newest passing file.", "",
            "| point | area | asked | cell | months on disk |", "|---|---|---|---|---:|"]
    for v in per_point.values():
        p = v.point
        g = v.grid
        cell = f"{g[0]:.3f}, {g[1]:.3f}, {g[2]:.0f} m" if g else "not fetched yet"
        out.append(f"| {p.id} ({p.office}) | {p.area} | {p.lat:.2f}, {p.lon:.2f} | {cell} | {len(v.months)} |")

    out += ["", "## checks", "",
            "every file on disk is checked by `kaze.weather.parse.check_month`: units as asked, JST offset, "
            "every hour of the month once, no nulls, values physically possible (radiation 0–1,412 W/m², "
            "cloud 0–100 %, temperature −50…50 °C); warnings for sunshine between 0:00 and 3:00 JST and "
            "diffuse above global.", ""]
    if failing:
        out.append(f"**{len(failing)} file(s) fail** and are not served by `load_observed()`:")
        out += [f"- `{r.name}`: {'; '.join(r.errors)}" for r in failing[:50]]
    else:
        out.append(f"all {n_files:,} files pass." if n_files else "no files yet: the first run of "
                   "`fetch-weather.yml` on main fetches them.")
    if warned:
        out += ["", f"{len(warned)} file(s) with warnings:"]
        out += [f"- `{r.name}`: {'; '.join(r.warnings)}" for r in warned[:50]]
    return "\n".join(out) + "\n"


def write(path: Path, today: dt.date, **kw) -> str:
    text = build(today, **kw)
    Path(path).write_text(text, encoding="utf-8")
    return text
