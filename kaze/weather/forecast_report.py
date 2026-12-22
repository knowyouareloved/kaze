"""`data/weather/FORECASTS.md`: the archived forecasts on disk, whether each
file passes, and the cut-off rule (which lead each hour of tomorrow gets).
Rebuilt by `fetch-weather.yml` after every run, like WEATHER.md."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from kaze.grid.fetch import month_range, parse_month
from kaze.weather import fetch as wf
from kaze.weather import forecast as fc
from kaze.weather import points as wp
from kaze.weather.report import AREA_NAMES, _mb


def build(today: dt.date, raw: Path = fc.RAW, points: list[wp.Point] | None = None,
          cfg: dict | None = None, budget: int | None = None) -> str:
    cfg = cfg or fc.load_config()
    points = points if points is not None else wp.load_points()
    first = parse_month(cfg["first_month"])
    last = wf.last_closed_month(today, int(cfg["delay_days"]))
    expected = month_range(first, last)

    per_area: dict[str, dict] = {}
    failing, warned = [], []
    for p in points:
        v = per_area.setdefault(p.area, dict(points=0, files=0, ok=0, bytes=0, months=set()))
        v["points"] += 1
        for f in fc.files(raw, p.area, p.id):
            rep = fc.check_file(f, cfg)
            v["files"] += 1
            v["bytes"] += f.stat().st_size
            v["months"].add(fc.wpp.month_of(f))
            if rep.ok:
                v["ok"] += 1
            else:
                failing.append(rep)
            if rep.warnings:
                warned.append(rep)
    todo = wf.plan(points, cfg, today, raw, month_path=fc.month_path)
    n_files = sum(v["files"] for v in per_area.values())
    n_ok = sum(v["ok"] for v in per_area.values())
    n_expected = len(expected) * len(points)
    leads = ", ".join(str(n) for n in cfg["leads"])

    out = ["# weather: archived forecasts (Open-Meteo Previous Model Runs)", "",
           "_built by `python -m kaze.weather --kind forecast --report`; do not edit by hand. "
           "what the files are and why this API: `data/weather/sources.json` (\"forecast\")._", "",
           f"Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `{cfg['model']}`, "
           f"leads {leads} day(s), processed by kaze.", "",
           "## the cut-off", "",
           f"a forecast for day D is issued at {int(cfg['issue_hour_jst']):02d}:00 JST on D-1 (default; the real "
           "issue time is passed to `as_of()`). a value for hour T at lead N counts as known from "
           f"T − 24 h × N + {float(cfg['publish_lag_hours']):g} h (the lag is an assumption, see sources.json). "
           "so tomorrow's hours get:", "",
           "| hour labels (JST, radiation = the hour ending then) | lead used |", "|---|---|"]
    rule = fc.lead_rule(cfg)
    runs: list[list] = []
    for h, lead in rule:
        if runs and runs[-1][2] == lead:
            runs[-1][1] = h
        else:
            runs.append([h, h, lead])
    for a, b, lead in runs:
        out.append(f"| {a:02d}:00 – {b:02d}:00 | " + (f"{lead} day(s) before" if lead else "none known") + " |")
    out += ["", "`kaze.weather.forecast.as_of()` drops every row not known at the issue time and "
            "`assert_known()` raises if one gets through; `tests/test_weather_forecast.py` changes every "
            "row known after the cut-off and checks that what a model sees doesn't change.", "",
            "## coverage", "",
            f"as of {today.isoformat()} (JST): {len(points)} points, months {expected[0][0]}-{expected[0][1]:02d} "
            f"→ {last[0]}-{last[1]:02d} ({len(expected)} months).", "",
            f"- point-months on disk: **{n_files:,} of {n_expected:,}** ({n_files / n_expected:.1%}), "
            f"{n_ok:,} passing the checks",
            f"- still to fetch: {len(todo):,} point-months"
            + (f" (about {-(-len(todo) // budget)} more runs at {budget} a run)" if budget and todo else ""),
            "- newest months first; a month is asked for once (a forecast doesn't change after it was issued).", "",
            "| area | points | point-months | of | passing | first | last | raw |",
            "|---|---:|---:|---:|---:|---|---|---:|"]
    for a in sorted(per_area):
        v = per_area[a]
        ms = sorted(v["months"])
        out.append(f"| {a} {AREA_NAMES.get(a, '')} | {v['points']} | {v['files']:,} | "
                   f"{len(expected) * v['points']:,} | {v['ok']:,} | "
                   + (f"{ms[0][0]}-{ms[0][1]:02d} | {ms[-1][0]}-{ms[-1][1]:02d}" if ms else " | ")
                   + f" | {_mb(v['bytes'])} |")
    out += ["", "## checks", "",
            "every file is checked by `kaze.weather.forecast.check_month`: units as asked, JST offset, every hour "
            "of the month once per lead, values possible; a lead that is null all month is an error, some "
            "nulls are a warning (a regional model's runs don't all reach 2 days ahead). a missing value "
            "stays missing.", ""]
    if failing:
        out.append(f"**{len(failing)} file(s) fail** and are not served by `load_forecast()`:")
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
