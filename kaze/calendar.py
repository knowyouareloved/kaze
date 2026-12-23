"""Calendar features: what kind of day is it in Japan? (roadmap day 11)

Curtailment happens when there's a lot of sun and not much demand, and demand
depends on whether people work. This module turns a date into what's known
about it long before the forecast is issued:

    from kaze import calendar as kc
    kc.days("2026-04-25", "2026-05-10", area="09")   # one row per date
    kc.for_slots(df["start"], area="09")             # one row per half hour

Columns (`FEATURES`):

- `dow`           0 = Monday … 6 = Sunday
- `weekend`       Saturday or Sunday
- `holiday`       a day off under the holiday act, substitute days included
- `new_year`      29 December to 3 January, when government offices close by law
- `day_off`       weekend, holiday or new_year
- `golden_week`   first to last holiday between 29 April and 6 May, plus the days
                  off touching either end (2026: 29 April to 6 May)
- `obon`          13 to 16 August. Not a legal holiday, so not a `day_off`
- `bridge`        a working day with a day off or obon on both sides
- `prev_day_off`, `next_day_off`   is the day before / after a day off
- `days_off_run`  how many days off in a row this day belongs to (0 = working day)
- `school_break`  1.0 / 0.0, or NaN where no date is documented (needs `area`)

`holiday_name` comes along for reading, not as a feature.

Where the dates come from: holidays are never computed here, they are read from
the Cabinet Office's own list, `data/calendar/raw/syukujitsu.csv`, kept as
downloaded. That matters, because special laws moved them in 2019, 2020 and
2021. The list ends with 2027 for now; asking past it raises `CoverageError`
instead of quietly returning "no holidays". Everything else is cited in
`data/calendar/sources.json`, and school breaks, one documented place per grid
area, are in `data/calendar/school_breaks.json`.

    python -m kaze.calendar --fetch     # refresh the holiday list (the workflow does this)
    python -m kaze.calendar --report    # write data/CALENDAR.md
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import functools
import io
import json
import sys
from pathlib import Path

import pandas as pd

from kaze.errors import KazeError

ROOT = Path(__file__).resolve().parent.parent
CAL_DIR = ROOT / "data" / "calendar"
HOLIDAY_CSV = CAL_DIR / "raw" / "syukujitsu.csv"
SCHOOL_JSON = CAL_DIR / "school_breaks.json"
REPORT = ROOT / "data" / "CALENDAR.md"
HOLIDAY_URL = "https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv"
HEADER = ["国民の祝日・休日月日", "国民の祝日・休日名称"]
TZ = "Asia/Tokyo"

NEW_YEAR = ((12, 29), (1, 3))
GOLDEN_WEEK_CORE = ((4, 29), (5, 6))
OBON = ((8, 13), (8, 16))

FEATURES = ["dow", "weekend", "holiday", "new_year", "day_off", "golden_week", "obon", "bridge",
            "prev_day_off", "next_day_off", "days_off_run", "school_break"]


class CalendarError(KazeError, ValueError):
    """The holiday list isn't what it should be."""


class CoverageError(CalendarError):
    """A date outside the years the holiday list covers."""


# ---------------------------------------------------------------- the holiday list

def parse_holidays(data: bytes) -> dict[dt.date, str]:
    """The Cabinet Office csv (Shift-JIS, `YYYY/M/D,name`) -> {date: name}.
    Raises CalendarError if it looks wrong: another header, a bad date, dates
    out of order, a missing year, or a year that looks incomplete."""
    try:
        rows = list(csv.reader(io.StringIO(data.decode("cp932"))))
    except UnicodeDecodeError as exc:
        raise CalendarError(f"holiday list isn't Shift-JIS: {exc}") from exc
    if not rows or rows[0] != HEADER:
        raise CalendarError(f"unexpected header {rows[0] if rows else 'in an empty file'}")
    out: dict[dt.date, str] = {}
    last = None
    for n, row in enumerate(rows[1:], start=2):
        if not row:
            continue
        try:
            day = dt.datetime.strptime(row[0], "%Y/%m/%d").date()
            name = row[1].strip()
        except (ValueError, IndexError) as exc:
            raise CalendarError(f"line {n}: can't read {row!r}") from exc
        if not name:
            raise CalendarError(f"line {n}: {day} has no name")
        if last and day <= last:
            raise CalendarError(f"line {n}: {day} comes after {last}")
        out[day] = name
        last = day
    years = sorted({d.year for d in out})
    if not years:
        raise CalendarError("no holidays in the list")
    if years != list(range(years[0], years[-1] + 1)):
        raise CalendarError(f"a year is missing between {years[0]} and {years[-1]}")
    for y in years:
        # 1 January and labour thanksgiving day (23 November) bracket every year since 1955
        if out.get(dt.date(y, 1, 1)) != "元日" or dt.date(y, 11, 23) not in out:
            raise CalendarError(f"{y} looks incomplete: no 1 January or 23 November")
    return out


@functools.lru_cache(maxsize=4)
def _holidays_from(path: Path, mtime_ns: int) -> dict[dt.date, str]:
    return parse_holidays(path.read_bytes())


def holidays(path: Path | None = None) -> dict[dt.date, str]:
    """{date: japanese name} for every holiday in the committed list."""
    path = Path(path or HOLIDAY_CSV)
    return dict(_holidays_from(path, path.stat().st_mtime_ns))


def coverage(hol: dict[dt.date, str] | None = None) -> tuple[dt.date, dt.date]:
    """First and last date the list can answer for (whole years)."""
    hol = hol or holidays()
    return dt.date(min(hol).year, 1, 1), dt.date(max(hol).year, 12, 31)


def fetch(session, path: Path | None = None, url: str = HOLIDAY_URL) -> tuple[str, list[str]]:
    """Download the list, check it, and write it only if its bytes changed.
    Returns the status and one line per date that was added, removed or renamed."""
    from kaze.files import write_if_changed
    from kaze.grid.fetch import FetchError, fetch_one

    path = Path(path or HOLIDAY_CSV)
    data = fetch_one(session, url)
    if data is None:
        raise FetchError(f"{url}: HTTP 404")
    new = parse_holidays(data)   # raises before anything is written
    old = parse_holidays(path.read_bytes()) if path.exists() else {}
    if old and coverage(new)[1] < coverage(old)[1]:
        raise CalendarError(f"the new list ends {coverage(new)[1]}, the committed one {coverage(old)[1]}")
    diff = [f"{d}: {old.get(d, '-')} -> {new.get(d, '-')}"
            for d in sorted(set(old) | set(new)) if old.get(d) != new.get(d)]
    return write_if_changed(path, data), diff if old else []


# ---------------------------------------------------------------- school breaks

@functools.lru_cache(maxsize=1)
def _school() -> dict:
    return json.loads(SCHOOL_JSON.read_text(encoding="utf-8"))


def _in_span(day: dt.date, first: tuple[int, int], last: tuple[int, int]) -> bool:
    """Is (month, day) between first and last, both included? Handles spans over new year."""
    md = (day.month, day.day)
    return first <= md <= last if first <= last else md >= first or md <= last


def _md(text: str) -> tuple[int, int]:
    month, day = text.split("-")
    return int(month), int(day)


def school_break(day: dt.date, area: str, cfg: dict | None = None) -> float:
    """1.0 in a documented school break, 0.0 outside, NaN where the dates
    aren't documented for that area or period."""
    cfg = cfg or _school()
    if area not in cfg["areas"]:
        raise ValueError(f"unknown area {area!r}; known: {sorted(cfg['areas'])}")
    rule = cfg["areas"][area]
    iso = day.isoformat()
    if rule is None or any(p["from"] <= iso <= p["to"] for p in cfg["undocumented_periods"]):
        return float("nan")
    if any(_in_span(day, _md(a), _md(b)) for a, b in rule["breaks"].values()):
        return 1.0
    if any(_in_span(day, _md(a), _md(b)) for a, b in rule.get("undated", {}).values()):
        return float("nan")
    return 0.0


# ---------------------------------------------------------------- one row per day

def _as_date(value) -> dt.date:
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        raise ValueError("missing date")
    if ts.tzinfo is not None:
        ts = ts.tz_convert(TZ)
    return ts.date()


def golden_week(year: int, hol: dict[dt.date, str] | None = None) -> tuple[dt.date, dt.date]:
    """First and last day of golden week (kaze's definition, see the module doc)."""
    hol = hol or holidays()
    core = [d for d in hol if d.year == year and _in_span(d, *GOLDEN_WEEK_CORE)]
    if not core:
        raise CoverageError(f"no holidays for {year}")
    one = dt.timedelta(days=1)
    first, last = min(core), max(core)
    while (first - one).weekday() >= 5 or first - one in hol:
        first -= one
    while (last + one).weekday() >= 5 or last + one in hol:
        last += one
    return first, last


def days(start, end, area: str | None = None, hol: dict[dt.date, str] | None = None) -> pd.DataFrame:
    """One row per date in [start, end), JST. `area` fills `school_break`
    (NaN without it). Raises CoverageError outside the holiday list."""
    hol = hol or holidays()
    first, last = _as_date(start), _as_date(end) - dt.timedelta(days=1)
    if last < first:
        raise ValueError(f"empty range: {start} to {end}")
    lo, hi = coverage(hol)
    if first < lo or last > hi:
        raise CoverageError(f"{first} to {last} is outside the holiday list ({lo} to {hi}); "
                            f"refresh it with python -m kaze.calendar --fetch")

    # runs of days off can start before or end after the range, so look a bit further.
    # past the end of the list this is still right: a run over new year ends by 5 January
    # at the latest, before the next holiday, and weekends and 1-3 January need no list
    pad = 20
    idx = [first + dt.timedelta(days=i) for i in range(-pad, (last - first).days + 1 + pad)]
    weekend = [d.weekday() >= 5 for d in idx]
    holiday = [d in hol for d in idx]
    new_year = [_in_span(d, *NEW_YEAR) for d in idx]
    off = [a or b or c for a, b, c in zip(weekend, holiday, new_year)]
    obon = [_in_span(d, *OBON) for d in idx]
    quiet = [a or b for a, b in zip(off, obon)]
    gw = {y: golden_week(y, hol) for y in range(first.year, last.year + 1)}

    run = [0] * len(idx)
    i = 0
    while i < len(idx):
        j = i
        while j < len(idx) and off[j]:
            j += 1
        run[i:j] = [j - i] * (j - i)
        i = max(j, i + 1)

    rows = []
    for k in range(pad, len(idx) - pad):
        d = idx[k]
        rows.append({
            "date": d, "dow": d.weekday(), "weekend": weekend[k], "holiday": holiday[k],
            "holiday_name": hol.get(d), "new_year": new_year[k], "day_off": off[k],
            "golden_week": gw[d.year][0] <= d <= gw[d.year][1], "obon": obon[k],
            "bridge": not quiet[k] and quiet[k - 1] and quiet[k + 1],
            "prev_day_off": off[k - 1], "next_day_off": off[k + 1], "days_off_run": run[k],
            "school_break": school_break(d, area) if area else float("nan"),
        })
    return pd.DataFrame(rows)


def for_slots(start: pd.Series, area: str | None = None) -> pd.DataFrame:
    """The features for each half hour, on the same index as `start` (timezone-aware
    timestamps, like the `start` column `kaze.data.load()` returns). The date is the
    one in Japan: 15:00 UTC already belongs to the next day."""
    if not isinstance(start.dtype, pd.DatetimeTZDtype):
        raise ValueError("start must be timezone-aware (kaze.data.load() gives JST)")
    if start.isna().any():
        raise ValueError("start has missing values")
    if start.empty:
        return pd.DataFrame(columns=FEATURES, index=start.index)
    dates = start.dt.tz_convert(TZ).dt.date
    table = days(dates.min(), dates.max() + dt.timedelta(days=1), area).set_index("date")[FEATURES]
    out = table.loc[dates]
    out.index = start.index
    return out


# ---------------------------------------------------------------- does it matter? (data/CALENDAR.md)

KINDS = ["saturday", "sunday", "weekday holiday", "new year", "golden week, working day", "bridge day",
         "obon weekday"]
WINDOW = 21            # days either side that a day is compared with
MIN_NORMAL = 5         # ... and how many ordinary working days it needs there
CURTAILED_MWH = 20     # a "curtailment day" (day 07: the threshold that matches OCCTO's count)


def kind(row) -> str:
    """One label per day, the most specific first."""
    if row.new_year:
        return "new year"
    if row.dow == 6:
        return "sunday"
    if row.dow == 5:
        return "saturday"
    if row.holiday:
        return "weekday holiday"
    if row.obon:
        return "obon weekday"
    if row.golden_week:
        return "golden week, working day"
    if row.bridge:
        return "bridge day"
    return "working day"


def demand_by_kind(daily: pd.DataFrame, cal: pd.DataFrame) -> pd.DataFrame:
    """`daily`: date, demand_mw (daily mean). For each day, demand ÷ the median of the
    ordinary working days within WINDOW days. Returns median ratio and count per kind."""
    df = daily.merge(cal, on="date", how="left", validate="one_to_one").sort_values("date")
    df["kind"] = [kind(r) for r in df.itertuples()]
    when = pd.to_datetime(df["date"]).reset_index(drop=True)
    demand = df["demand_mw"].reset_index(drop=True)
    normal = (df["kind"] == "working day").reset_index(drop=True)
    ratio = []
    for i in range(len(df)):
        near = normal & ((when - when[i]).abs() <= pd.Timedelta(days=WINDOW))
        ratio.append(demand[i] / demand[near].median() if near.sum() >= MIN_NORMAL else float("nan"))
    df["ratio"] = ratio
    return df.dropna(subset=["ratio"]).groupby("kind")["ratio"].agg(["median", "count"])


def report() -> str:
    """data/CALENDAR.md: the definitions and what each kind of day does to demand."""
    from kaze import data
    from kaze.grid.fetch import AREAS

    lo, hi = coverage()
    school = _school()["areas"]
    effects, curtail, spans = {}, {}, {}
    for area in data.areas():
        df = data.load(area)
        # whole days only: the newest day may still be filling in
        daily = df.groupby("date").agg(demand_mw=("demand_mw", "mean"), slots=("demand_mw", "count"),
                                       cut=("solar_curtailed_mw", lambda s: s.sum() * 0.5)).reset_index()
        daily = daily[daily["slots"] == 48].drop(columns="slots")
        cal = days(daily["date"].min(), daily["date"].max() + dt.timedelta(days=1), area)
        spans[area] = (daily["date"].min(), daily["date"].max(), len(daily))
        effects[area] = demand_by_kind(daily[["date", "demand_mw"]], cal)
        m = daily.merge(cal, on="date")
        spring = m[[d.month in (3, 4, 5) for d in m["date"]]]
        curtail[area] = {off: (int((g["cut"] >= CURTAILED_MWH).sum()), len(g))
                         for off, g in spring.groupby("day_off")}
    return render(lo, hi, school, effects, curtail, spans, {c: a.name for c, a in AREAS.items()})


def render(lo, hi, school, effects, curtail, spans, names) -> str:
    out = ["# Calendar", "",
           "Built by `python -m kaze.calendar --report` from `data/calendar/` and the grid store. "
           "Sources and licences: [`data/calendar/sources.json`](calendar/sources.json).", "",
           f"The holiday list covers {lo} to {hi}. Asking for a later date is an error, not \"no holidays\".", "",
           "## What each kind of day does to demand", "",
           f"Each day's mean demand ÷ the median of the ordinary working days within {WINDOW} days of it. "
           "The table shows the median ratio, with the number of days in brackets. 0.80 = 20% less demand than "
           "an ordinary working day around the same time. Weather isn't taken out, and some kinds have only a "
           "few days, so read the size, not the second decimal.", "",
           "| area | " + " | ".join(KINDS) + " |", "|---|" + "---|" * len(KINDS)]
    for area, e in effects.items():
        cells = [f"{e.loc[k, 'median']:.2f} ({int(e.loc[k, 'count'])})" if k in e.index else "–" for k in KINDS]
        out.append(f"| {area} {names[area]} | " + " | ".join(cells) + " |")
    out += ["", "Days used: " + "; ".join(f"{a} {names[a]} {s} to {t} ({n} days)" for a, (s, t, n) in spans.items())
            + ".", "",
            "## Curtailment in spring, working days vs days off", "",
            f"Days in march, april and may with at least {CURTAILED_MWH} MWh of solar curtailed, ÷ all days of that "
            "kind (the threshold is day 07's, where it matched OCCTO's count for Kyushu).", "",
            "| area | working days | days off |", "|---|---|---|"]
    for area, c in curtail.items():
        if not c:
            continue
        cells = [f"{c[o][0] / c[o][1]:.0%} ({c[o][0]} of {c[o][1]})" if o in c else "–" for o in (False, True)]
        out.append(f"| {area} {names[area]} | " + " | ".join(cells) + " |")
    missing = [f"{a} {names[a]}" for a, c in curtail.items() if not c]
    if missing:
        out += ["", f"No spring in the store yet: {', '.join(missing)}."]
    out += ["", "## School breaks", "",
            "One documented place stands in for each area. Every municipality sets its own dates, so this is a "
            "proxy. Today's dates are applied to every year, except march to august 2020 (covid), which is missing.",
            "", "| area | place | summer | winter | spring |", "|---|---|---|---|---|"]
    for area, s in school.items():
        if s is None:
            out.append(f"| {area} {names[area]} | nothing documented yet | – | – | – |")
            continue
        cells = [" to ".join(s["breaks"][k]) if k in s["breaks"] else "not fixed" for k in ("summer", "winter", "spring")]
        out.append(f"| {area} {names[area]} | [{s['place']}]({s['url']}) | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fetch", action="store_true", help="refresh the Cabinet Office holiday list")
    ap.add_argument("--report", action="store_true", help=f"write {REPORT.relative_to(ROOT)}")
    ap.add_argument("--show", nargs=2, metavar=("START", "END"), help="print the days in [START, END)")
    ap.add_argument("--area", help="grid area code for school breaks, with --show")
    args = ap.parse_args(argv)
    if args.fetch:
        import requests  # only needed for real runs

        with requests.Session() as session:
            status, diff = fetch(session)
        lo, hi = coverage()
        print(f"holiday list: {status}, covers {lo} to {hi}")
        print("\n".join(f"  {line}" for line in diff), end="\n" if diff else "")
    if args.show:
        with pd.option_context("display.width", 200, "display.max_columns", None, "display.max_rows", None):
            print(days(args.show[0], args.show[1], area=args.area).to_string(index=False))
    if args.report:
        REPORT.write_text(report(), encoding="utf-8")
        print(f"wrote {REPORT.relative_to(ROOT)}")
    if not (args.fetch or args.show or args.report):
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
