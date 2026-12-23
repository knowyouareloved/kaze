"""The day explorer's data: every half hour of every area, cut into small files.

`kaze.publish` gives the page monthly averages. This module gives it the half
hours themselves, so a reader can open any day and see what the grid did:

    site/data/days/index.json          areas, holidays, each area's biggest half hour
    site/data/days/09/index.json       one row per day for Kyushu (the calendar)
    site/data/days/09/2026-05.json     Kyushu's half hours in may 2026
    site/data/trust.json               how the numbers compare with the official ones
    site/data/days/record.svg          the default day as a picture, for no javascript

**Why one file per area and month.** All half hours together are about 17 MB.
A reader looks at a few days, so the page loads the one month it needs (about
20 kB over the wire). A finished month never changes, so the daily run rewrites
one file per area and git stays quiet.

**Why differences and not values.** Demand at 10:30 is close to demand at 10:00,
so the step between them is a shorter number than the value. Storing steps
instead of values makes the same data about 20% smaller, with nothing lost:

    values   7806, 7892, 7956, 7962
    steps    7806,   86,   64,    6      (the first step is from 0)

The page adds them up again. A blank in the operator's file is `null` here and
doesn't move the running total.

**What is rounded:** each value to a whole MW. The files are whole MW already,
except the two columns that count switched-off thermal and biomass since april
2026, and the page doesn't use those.

No timestamp in any output: same inputs, same bytes, no commit. Run it:

    python -m kaze.sitedata
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from calendar import isleap
from pathlib import Path

import pandas as pd

from kaze import calendar as kc

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "data" / "grid" / "curtailment.json"
REVISIONS = ROOT / "data" / "grid" / "revisions.json"
FINALITY = ROOT / "data" / "grid" / "finality.json"
OUT = ROOT / "site" / "data"

SLOTS_A_DAY = 48
HALF_HOUR = 0.5                   # MW averages over a half hour x 0.5 = MWh

# name in the file -> the tidy columns added up. storage and trade keep their
# sign: pumped and battery are negative while storing, export positive when
# power leaves the area.
SERIES: dict[str, list[str]] = {
    "demand": ["demand_mw"],
    "nuclear": ["nuclear_mw"],
    "hydro": ["hydro_mw", "geothermal_mw"],
    "biomass": ["biomass_mw"],
    "thermal": ["thermal_lng_mw", "thermal_coal_mw", "thermal_oil_mw", "thermal_other_mw"],
    "wind": ["wind_mw"],
    "other": ["other_mw"],
    "solar": ["solar_mw"],
    "pumped": ["pumped_hydro_mw"],
    "battery": ["battery_mw"],
    "export": ["interconnector_mw"],
    "solar_off": ["solar_curtailed_mw"],
    "wind_off": ["wind_curtailed_mw"],
}
# demand + what left = what was made + what came in, so these add up to demand
MADE = ["nuclear", "hydro", "biomass", "thermal", "wind", "other", "solar", "pumped", "battery"]



# --- the half hours ----------------------------------------------------------

def series_table(df: pd.DataFrame) -> pd.DataFrame:
    """The tidy half hours as whole MW, one column per SERIES. A column the
    operator leaves blank stays blank (NA), it doesn't become 0."""
    out = pd.DataFrame({"start": df["start"].to_numpy()}, index=df.index)
    for name, cols in SERIES.items():
        out[name] = df[cols].sum(axis=1, min_count=1).round().astype("Int64")
    return out


def steps(values: list[int | None]) -> list[int | None]:
    """[7806, 7892, None, 7962] -> [7806, 86, None, 70]"""
    out: list[int | None] = []
    last = 0
    for v in values:
        if v is None:
            out.append(None)
        else:
            out.append(v - last)
            last = v
    return out


def undo_steps(diffs: list[int | None]) -> list[int | None]:
    """What the page's script does; here so a test can do the round trip."""
    out: list[int | None] = []
    last = 0
    for d in diffs:
        if d is not None:
            last += d
        out.append(None if d is None else last)
    return out


def month_file(area: str, month: str, rows: pd.DataFrame, final: bool) -> dict:
    """One area and month. The page finds a half hour by counting from the 1st,
    so a gap would silently shift everything after it: that's an error."""
    first = pd.Timestamp(f"{month}-01", tz=rows["start"].dt.tz)
    want = pd.date_range(first, periods=len(rows), freq="30min")
    if not (rows["start"].array == want).all():
        i = int((rows["start"].array != want).argmax())
        raise ValueError(f"area {area}, {month}: expected the half hour {want[i]}, got {rows['start'].iloc[i]}")
    series = {}
    for name in SERIES:
        values = [None if pd.isna(v) else int(v) for v in rows[name]]
        if any(v is not None for v in values):
            series[name] = steps(values)
    return {"area": area, "month": month, "final": final, "slots": len(rows), "series": series}


# --- one row per day ---------------------------------------------------------

def daily(t: pd.DataFrame) -> pd.DataFrame:
    """MWh of solar delivered and switched off per day, and the largest half
    hour of solar switched off (MW)."""
    g = t.groupby(t["start"].dt.date)
    return pd.DataFrame({
        "slots": g.size(),
        "solar": g["solar"].sum() * HALF_HOUR,
        "off": g["solar_off"].sum() * HALF_HOUR,
        "peak": g["solar_off"].max(),
    })


def record(t: pd.DataFrame) -> dict:
    """The half hour with the most solar switched off. A tie goes to the earlier
    one. An area that never switched any off gets its sunniest half hour, so the
    page still has a day to open."""
    column = "solar_off" if t["solar_off"].max() > 0 else "solar"
    row = t.loc[t[column].astype("float64").idxmax()]
    start = row["start"]
    return {"day": start.strftime("%Y-%m-%d"), "slot": start.hour * 2 + start.minute // 30,
            "solar_off_mw": int(row["solar_off"]), "solar_mw": int(row["solar"])}


def fiscal_year(day: dt.date) -> int:
    return day.year if day.month >= 4 else day.year - 1


def same_days(d: pd.DataFrame) -> list[dict]:
    """Solar curtailment rate from 1 april to the newest full day, and over the
    same days of each earlier fiscal year. A year that is still running can't be
    compared with a finished one (spring is when most of it happens), but it can
    be compared with the same months of last year."""
    full = d[d["slots"] == SLOTS_A_DAY]
    if full.empty:
        return []
    end = full.index[-1]
    out = []
    for year in sorted({fiscal_year(day) for day in full.index}):
        start = dt.date(year, 4, 1)
        that_year = end.year + year - fiscal_year(end)
        # 29 february only exists every fourth year
        leap_day = (end.month, end.day) == (2, 29) and not isleap(that_year)
        stop = end.replace(year=that_year, day=28 if leap_day else end.day)
        part = full.loc[start:stop]
        if len(part) != (stop - start).days + 1:
            continue                      # the files start after 1 april, or a day is missing
        solar, off = float(part["solar"].sum()), float(part["off"].sum())
        out.append({"fiscal_year": year, "to": stop.isoformat(), "days": len(part),
                    "solar_mwh": round(solar), "solar_off_mwh": round(off),
                    "rate": round(off / (solar + off), 5) if solar + off > 0 else None})
    return out


def area_files(area: str, name: str, df: pd.DataFrame) -> tuple[dict, dict, dict[str, dict]]:
    """(entry for the main index, the area's index, {month: file})."""
    df = df.sort_values("start")
    t = series_table(df)
    month = t["start"].dt.strftime("%Y-%m")
    final = df.groupby(month)["final"].all()
    months = {m: month_file(area, m, rows, bool(final[m])) for m, rows in t.groupby(month)}
    d = daily(t)
    gaps = len(d) - ((d.index[-1] - d.index[0]).days + 1)
    if gaps:
        raise ValueError(f"area {area}: {-gaps} days missing between {d.index[0]} and {d.index[-1]}")
    index = {
        "area": area,
        "first": d.index[0].isoformat(),
        "solar_mwh": [round(v) for v in d["solar"]],
        "solar_off_mwh": [round(v) for v in d["off"]],
        "peak_off_mw": [0 if pd.isna(v) else int(v) for v in d["peak"]],
    }
    entry = {
        "name": name,
        "first": d.index[0].isoformat(),
        "last": d.index[-1].isoformat(),
        "last_day_slots": int(d["slots"].iloc[-1]),
        # months the operator itself marks final (確報). only Kyushu ever does
        "final_months": [m for m in months if final[m]],
        "record": record(t),
        "same_days": same_days(d),
    }
    return entry, index, months


def holidays(first: dt.date, last: dt.date) -> dict[str, str]:
    """Days off that aren't a weekend: {date: the name on the official list}."""
    days = kc.days(first, last + dt.timedelta(days=1))
    days = days[(days["holiday"] | days["new_year"]) & ~days["weekend"]]
    return {str(r.date)[:10]: r.holiday_name if isinstance(r.holiday_name, str) else "年末年始"
            for r in days.itertuples()}


# --- how far to trust it -----------------------------------------------------

def corrected_months(finality: dict) -> list[dict]:
    """Months whose switched-off energy an operator changed after they were over.
    That's the correction a reader of this page can trip over: single values look
    settled after two days, and then a whole month is published again."""
    return [{"area": m["area"], "month": f"{m['file'][11:15]}-{m['file'][15:17]}", "days_after": m["days_after_month_end"],
             "mwh_before": round(m["curtailed_mwh_before"]), "mwh_after": round(m["curtailed_mwh_after"])}
            for m in finality["closed_months"] if m["curtailed_mwh_before"] != m["curtailed_mwh_after"]]


def jst_date(moment: str) -> str:
    return pd.Timestamp(moment).tz_convert("Asia/Tokyo").strftime("%Y-%m-%d")


def trust(ledger: dict, revisions: dict, finality: dict) -> dict:
    """The official comparison (day 07), the revision record (day 10) and the
    months corrected late (v2), cut down to what the page says about them."""
    checks = []
    for c in ledger["checks"]["fiscal_year"]:
        # the row for Kansai + Shikoku together has energy but no published rate
        checks.append({k: c.get(k) for k in ("areas", "fiscal_year", "ours_rate_pct", "published_rate_pct",
                                             "ours_curtailed_mwh", "published_curtailed_mwh", "status")})
    return {
        "official": {
            "source": {k: ledger["checks"]["sources"]["anre_2026_03_16"][k] for k in ("publisher", "title", "date", "url")},
            "rows": checks,
        },
        "revisions": {
            "fetches": len(revisions["fetches"]),
            "first_fetch": jst_date(revisions["fetches"][0]),
            "last_fetch": jst_date(revisions["fetches"][-1]),
            "corrected_months": corrected_months(finality),
            # months that had been over for a while when kaze first saw them
            "older_files": finality["older_files"]["files"],
            "older_files_changed": finality["older_files"]["files_changed"],
        },
        "median_delay_hours": {code: a["delay"]["median_hours"] for code, a in revisions["areas"].items()},
    }


# --- the picture for readers without javascript ------------------------------

INK = {"bg": "#0b0e1f", "text": "#f1f0ea", "muted": "#a9adc0", "solar": "#338ced", "solar_off": "#e76624",
       "rest": "#3d4463"}


def record_svg(name: str, day: str, rows: pd.DataFrame, width: int = 960, height: int = 480) -> str:
    """One day as a stacked step chart: everything else, solar delivered, solar
    switched off, and the demand line. Static, no script."""
    left, top, bottom = 8, 96, 32
    v = rows[list(SERIES)].astype("float64").fillna(0.0)
    rest = v[[c for c in MADE if c != "solar"]].clip(lower=0).sum(axis=1) + (-v["export"]).clip(lower=0)
    solar = v["solar"].clip(lower=0)
    levels = [("rest", pd.Series(0.0, index=v.index), rest), ("solar", rest, rest + solar),
              ("solar_off", rest + solar, rest + solar + v["solar_off"])]
    peak = max(float(levels[-1][2].max()), float(v["demand"].max()))
    w = (width - 2 * left) / SLOTS_A_DAY

    def x(i: int) -> float:
        return round(left + i * w, 1)

    def y(mw: float) -> float:
        return round(top + (height - top - bottom) * (1 - mw / peak), 1)

    def step(values: pd.Series, backwards: bool = False) -> str:
        pts = [p for i, mw in enumerate(values) for p in ((x(i), y(mw)), (x(i + 1), y(mw)))]
        return " ".join(f"{a},{b}" for a, b in (reversed(pts) if backwards else pts))

    delivered, off = v["solar"].sum() * HALF_HOUR / 1000, v["solar_off"].sum() * HALF_HOUR / 1000
    date = dt.date.fromisoformat(day)
    title = f"{name}, {date.day} {date.strftime('%B').lower()} {date.year}"
    says = f"{delivered:.1f} GWh of solar delivered, {off:.1f} GWh switched off"
    font = 'font-family="Space Grotesk, system-ui, sans-serif"'
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" {font}>',
           f"<title>{title}: {says}</title>",
           f'<rect width="{width}" height="{height}" fill="{INK["bg"]}"/>',
           f'<text x="{left}" y="34" font-size="26" font-weight="600" fill="{INK["text"]}">{title}</text>',
           f'<text x="{left}" y="64" font-size="18" fill="{INK["muted"]}">{says}</text>']
    for key, low, high in levels:
        out.append(f'<polygon fill="{INK[key]}" stroke="{INK["bg"]}" stroke-width="1" '
                   f'points="{step(high)} {step(low, backwards=True)}"/>')
    out.append(f'<polyline fill="none" stroke="{INK["text"]}" stroke-width="2.5" points="{step(v["demand"])}"/>')
    noon = SLOTS_A_DAY // 2 - 2
    for key, low, high in levels:
        label = {"rest": "everything else", "solar": "solar delivered", "solar_off": "solar switched off"}[key]
        if y(low.iloc[noon]) - y(high.iloc[noon]) > 24:
            # near the top of its band, clear of the demand line that crosses lower down
            mid = y(high.iloc[noon]) + 24 if key == "solar" else (y(low.iloc[noon]) + y(high.iloc[noon])) / 2 + 6
            ink = INK["text"] if key == "rest" else "#0b0e1f"
            out.append(f'<text x="{x(noon)}" y="{mid}" font-size="17" font-weight="600" text-anchor="middle" '
                       f'fill="{ink}">{label}</text>')
    out.append(f'<text x="{x(1)}" y="{y(v["demand"].iloc[1]) - 10}" font-size="16" fill="{INK["text"]}">demand</text>')
    for h in range(0, 24, 6):
        out.append(f'<text x="{x(h * 2)}" y="{height - 8}" font-size="15" fill="{INK["muted"]}">{h:02d}:00</text>')
    return "\n".join([*out, "</svg>"]) + "\n"


# --- writing -----------------------------------------------------------------

def _json(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _rows(obj: dict) -> str:
    """JSON with one line per top-level key, so a diff shows what moved."""
    return "{\n" + ",\n".join(f" {json.dumps(k)}:{_json(v)}" for k, v in obj.items()) + "\n}\n"


def _nested(obj: dict, key: str) -> str:
    """Like _rows, with obj[key] spread over one line per entry."""
    lines = [f" {json.dumps(k)}:{_json(v)}" for k, v in obj.items() if k != key]
    inner = ",\n".join(f"  {json.dumps(k)}:{_json(v)}" for k, v in obj[key].items())
    return "{\n" + ",\n".join([*lines, f' {json.dumps(key)}:{{\n{inner}\n }}']) + "\n}\n"


def _write(path: Path, text: str) -> bool:
    """Write only when the bytes differ. True if it did."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def build(tables: dict[str, pd.DataFrame], names: dict[str, str], ledger: dict, revisions: dict,
          finality: dict) -> dict[str, str]:
    """{path under site/data: text} for every file, from {area: tidy table}."""
    if not tables:
        raise ValueError("no areas to publish")
    files: dict[str, str] = {}
    entries = {}
    for area in sorted(tables):
        entry, index, months = area_files(area, names[area], tables[area])
        entries[area] = entry
        files[f"days/{area}/index.json"] = _rows(index)
        for m, content in months.items():
            files[f"days/{area}/{m}.json"] = _nested(content, "series")
    # open on the area that has switched off the most, on its biggest half hour
    total = {a: float(tables[a]["solar_curtailed_mw"].sum()) for a in entries}
    default = max(sorted(total), key=lambda a: total[a])
    first = min(dt.date.fromisoformat(e["first"]) for e in entries.values())
    last = max(dt.date.fromisoformat(e["last"]) for e in entries.values())
    files["days/index.json"] = _nested(
        {"default_area": default, "settle_days": revisions["settle_days"],
         "holidays": holidays(first, last), "areas": entries}, "areas")
    files["trust.json"] = _rows(trust(ledger, revisions, finality))
    day = entries[default]["record"]["day"]
    t = series_table(tables[default].sort_values("start"))
    files["days/record.svg"] = record_svg(names[default], day, t[t["start"].dt.strftime("%Y-%m-%d") == day])
    return files


def main(argv: list[str] | None = None) -> int:
    from kaze import data                 # here, so the functions above stay usable without the store
    from kaze.grid.summary import AREA_NAMES_EN

    ap = argparse.ArgumentParser(description="the store -> site/data/days/ and site/data/trust.json")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    data.build()
    tables = {}
    for area, why in data.areas().items():
        if why:                           # like the ledger: one unreadable area doesn't stop the others
            print(f"area {area} left out: {why}")
            continue
        tables[area] = data.load(area, refresh=False)
    files = build(tables, AREA_NAMES_EN, *(json.loads(p.read_text(encoding="utf-8")) for p in (LEDGER, REVISIONS, FINALITY)))
    changed = sum(_write(args.out / path, text) for path, text in files.items())
    size = sum(len(t.encode()) for t in files.values())
    print(f"wrote {args.out}: {len(files)} files, {size / 1e6:.1f} MB, {changed} changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
