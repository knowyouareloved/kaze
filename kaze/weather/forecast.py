"""Archived weather forecasts (roadmap day 16): what the forecast said 1 and 2
days before each hour, for the same 46 points as the observed weather, and the
one rule a model has to follow to use them: **only what was issued before the
cut-off.**

Files: `data/weather/raw/forecast/<area>/<point>/<YYYY-MM>.json`, one Open-Meteo
Previous Model Runs response per point per month, exactly as downloaded, kept
apart from `raw/observed/` (ERA5 reanalysis, i.e. what happened).

The tidy table (`FC_COLUMNS`) is long: one row per point, hour and lead.

- `time`: tz-aware JST, the hour the value is *for* (valid time). Radiation is
  the mean over the hour ending at `time`, as in the observed table.
- `lead_days`: 1 or 2. Open-Meteo's `<var>_previous_day1` is the value predicted
  24 hours before `time` (the run behind it started at least 24 hours before).
- `available_by`: `time - 24 h × lead_days + publish_lag_hours`, the latest time
  the value can have become known. The lag is an assumption in
  `data/weather/sources.json` ("forecast"), generous on purpose.

`as_of(df, issue_time)` keeps only rows with `available_by <= issue_time` and,
for each point and hour, the freshest of those (smallest lead).
`for_day(day, issue_time)` is the slice a day-ahead model may see for day D:
the 24 hours that lie inside D (labels D 01:00 … D+1 00:00, because radiation
labelled 00:00 is the hour that *ended* at midnight). Nothing here reads the
observed files, and nothing here looks at when a file was downloaded: the
archive was fetched later, but each value carries the time it was issued.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from kaze.errors import KazeError
from kaze.weather import parse as wpp
from kaze.weather import points as wp

JST = wpp.JST
RAW = wp.ROOT / "data" / "weather" / "raw" / "forecast"
VALUE_COLUMNS = wpp.VALUE_COLUMNS
FC_COLUMNS = ["time", "area", "point", "model", "lead_days", *VALUE_COLUMNS, "available_by", "source_file"]

ParseError = wpp.ParseError
Report = wpp.Report
month_name = wpp.month_name


class LeakageError(KazeError, ValueError):
    """A forecast row that wasn't known at the issue time was about to be used."""


# ---------------------------------------------------------------- config

def load_config(path: Path | None = None) -> dict:
    """The "forecast" block of data/weather/sources.json, checked."""
    path = Path(path or wp.SOURCES)
    cfg = json.loads(path.read_text(encoding="utf-8"))["forecast"]
    leads = cfg.get("leads") or []
    if not leads or any(int(n) < 1 for n in leads):
        # previous_day0 is the newest run, close to an analysis of what happened
        raise ValueError("forecast leads must be whole days >= 1 (previous_day0 is not a forecast)")
    if float(cfg.get("publish_lag_hours", -1)) < 0:
        raise ValueError("forecast publish_lag_hours must be >= 0")
    if not 0 <= int(cfg.get("issue_hour_jst", -1)) <= 23:
        raise ValueError("forecast issue_hour_jst must be 0..23")
    return cfg


def month_path(area: str, point: str, year: int, month: int, raw: Path = RAW) -> Path:
    return wpp.month_path(area, point, year, month, raw)


def lag(cfg: dict) -> pd.Timedelta:
    return pd.Timedelta(hours=float(cfg["publish_lag_hours"]))


def available_by(time: pd.Series | pd.Timestamp, lead_days: int, cfg: dict):
    """The latest time a lead-`lead_days` value for `time` can have been known."""
    return time - pd.Timedelta(days=int(lead_days)) + lag(cfg)


# ---------------------------------------------------------------- reading

def _key(hourly: dict, var: str, lead: int, model: str | None) -> str | None:
    for k in (f"{var}_previous_day{lead}", f"{var}_previous_day{lead}_{model}" if model else None):
        if k and k in hourly:
            return k
    return None


def parse_bytes(data: bytes, area: str, point: str, source_file: str = "",
                config: dict | None = None) -> pd.DataFrame:
    """One raw Previous Model Runs response -> the long table (FC_COLUMNS).
    Raises ParseError if a variable, lead or unit isn't the one asked for."""
    cfg = config or load_config()
    name = source_file or "response"
    raw = wpp.load_json(data, name)
    model = cfg.get("model")
    hourly, units = wpp.block(raw, "hourly", name), wpp.block(raw, "hourly_units", name)
    t = wpp.hour_labels(hourly, name)
    off = raw.get("utc_offset_seconds")
    if off != wpp.JST_OFFSET_S:
        raise ParseError(f"{name}: utc_offset_seconds is {off!r}, expected {wpp.JST_OFFSET_S} (JST)")
    frames = []
    for lead in (int(n) for n in cfg["leads"]):
        out: dict[str, object] = {"time": t}
        for var, col in wpp.COLUMNS.items():
            k = _key(hourly, var, lead, model)
            if k is None:
                raise ParseError(f"{name}: no hourly {var}_previous_day{lead} in the response")
            want = cfg.get("units", {}).get(var)
            got = units.get(k)
            if want is not None and (got is None or wpp._norm_unit(got) != wpp._norm_unit(want)):
                raise ParseError(f"{name}: {k} is in {got!r}, expected {want!r}")
            out[col] = wpp.floats(hourly[k], len(t), k, name)
        f = pd.DataFrame(out)
        f["lead_days"] = lead
        f["available_by"] = available_by(f["time"], lead, cfg)
        frames.append(f)
    df = pd.concat(frames, ignore_index=True)
    df["area"] = area
    df["point"] = point
    df["model"] = model or ""
    df["source_file"] = source_file
    df.attrs["grid"] = wpp.cell(raw)
    return df[FC_COLUMNS]


def parse_file(path: str | Path, config: dict | None = None) -> pd.DataFrame:
    path = Path(path)
    return parse_bytes(path.read_bytes(), area=path.parent.parent.name, point=path.parent.name,
                       source_file=f"{path.parent.parent.name}/{path.parent.name}/{path.name}", config=config)


# ---------------------------------------------------------------- checking

def check_month(data: bytes, year: int, month: int, area: str = "", point: str = "",
                name: str = "", config: dict | None = None) -> Report:
    """What a raw forecast month has to be before kaze uses it: every hour of
    the month once per lead, units and JST as asked, values possible. A lead
    that is null all month is an error (the model doesn't serve it); some
    nulls are a warning, because a regional model's runs don't all reach
    2 days ahead, and a missing value stays missing (never filled from
    another lead or from the observed weather)."""
    return read_month(data, year, month, area, point, name, config)[0]


def read_month(data: bytes, year: int, month: int, area: str = "", point: str = "",
               name: str = "", config: dict | None = None) -> tuple[Report, pd.DataFrame | None]:
    """`check_month`'s report together with the table it judged (None when it
    couldn't be parsed), so loading a month doesn't parse it twice."""
    cfg = config or load_config()
    rep = Report(name or f"{area}/{point}/{month_name(year, month)}")
    try:
        df = parse_bytes(data, area, point, rep.name, cfg)
    except ParseError as e:
        rep.errors.append(str(e))
        return rep, None
    rep.rows = len(df)
    rep.grid = df.attrs["grid"]
    days = calendar.monthrange(year, month)[1]
    want = pd.date_range(pd.Timestamp(year=year, month=month, day=1, tz=JST), periods=days * 24, freq="h")
    for lead in (int(n) for n in cfg["leads"]):  # every lead asked for, even one with no rows
        part = df[df["lead_days"] == lead]
        got = pd.DatetimeIndex(part["time"])
        if len(got) != len(want) or not (got == want).all():
            gone = want.difference(got)
            extra = got.difference(want)
            rep.errors.append(f"lead {lead}: not the hours of {year}-{month:02d}: {len(got)} rows for "
                              f"{len(want)} hours" + (f", {len(gone)} missing (e.g. {gone[0]})" if len(gone) else "")
                              + (f", {len(extra)} outside the month (e.g. {extra[0]})" if len(extra) else ""))
        for c in VALUE_COLUMNS:
            n = int(part[c].isna().sum())
            if not len(part):
                continue
            if n == len(part):
                rep.errors.append(f"lead {lead}: {c} is null for the whole month")
            elif n:
                first_na = part.loc[part[c].isna(), "time"].iloc[0]
                rep.warnings.append(f"lead {lead}: {n} null {c} value(s), first at {first_na}")
            lo, hi = wpp.LIMITS[c]
            bad = part[(part[c] < lo) | (part[c] > hi)]
            if len(bad):
                rep.errors.append(f"lead {lead}: {len(bad)} {c} value(s) outside {lo:g}…{hi:g}, e.g. "
                                  f"{bad[c].iloc[0]:g} at {bad['time'].iloc[0]}")
        night = part[part["time"].dt.hour.isin(wpp.NIGHT_LABELS) & (part["ghi_wm2"] > wpp.NIGHT_TOL_WM2)]
        if len(night):
            rep.warnings.append(f"lead {lead}: {len(night)} hour(s) with sunshine between 0:00 and 3:00 JST")
    return rep, df


def check_file(path: str | Path, config: dict | None = None) -> Report:
    return read_file(path, config)[0]


def read_file(path: str | Path, config: dict | None = None) -> tuple[Report, pd.DataFrame | None]:
    """`read_month` for a file under RAW: area, point and month come from its path."""
    path = Path(path)
    y, m = wpp.month_of(path)
    return read_month(path.read_bytes(), y, m, path.parent.parent.name, path.parent.name,
                       f"{path.parent.parent.name}/{path.parent.name}/{path.name}", config)


def files(raw: Path = RAW, area: str | list[str] | None = None, point: str | None = None) -> list[Path]:
    return wpp.files(raw, area, point)


# ---------------------------------------------------------------- loading

def empty() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="float64" if c in VALUE_COLUMNS else "object") for c in FC_COLUMNS})
    df["lead_days"] = df["lead_days"].astype("int64")
    df["time"] = pd.Series(dtype=f"datetime64[ns, {JST}]")
    df["available_by"] = pd.Series(dtype=f"datetime64[ns, {JST}]")
    return df


def load_forecast(area: str | list[str] | None = None, point: str | None = None, start=None, end=None,
                  *, raw: Path = RAW, strict: bool = True, config: dict | None = None) -> pd.DataFrame:
    """Every archived forecast on disk as the long table, all leads, valid
    times `start` <= time < `end`. This is the raw material, NOT what a model
    may see: use `as_of` or `for_day` for that."""
    cfg = config or load_config()
    frames = []
    for p in files(raw, area, point):
        rep, month = read_file(p, cfg)
        if month is None or not rep.ok:
            if strict:
                raise ParseError(rep.text())
            continue
        frames.append(month)
    if not frames:
        return empty()
    df = pd.concat(frames, ignore_index=True)
    if start is not None:
        df = df[df["time"] >= wpp._ts(start)]
    if end is not None:
        df = df[df["time"] < wpp._ts(end)]
    return df.sort_values(["area", "point", "time", "lead_days"]).reset_index(drop=True)


# ---------------------------------------------------------------- the cut-off

def jst_day(day) -> dt.date:
    """The date `day` stands for, in Japan: a date is itself, a time without a
    zone is JST, and any other time is first moved to JST (2026-12-20 15:00
    UTC is already the 21st)."""
    if isinstance(day, dt.date) and not isinstance(day, dt.datetime):
        return day
    return wpp._ts(day).date()


def issue_time(day, cfg: dict | None = None) -> pd.Timestamp:
    """kaze's default issue time for a forecast of `day`: the evening before
    (`issue_hour_jst`, JST)."""
    cfg = cfg or load_config()
    return pd.Timestamp(dt.datetime.combine(jst_day(day) - dt.timedelta(days=1), dt.time(int(cfg["issue_hour_jst"]))),
                        tz=JST)


def as_of(df: pd.DataFrame, issue: pd.Timestamp | str | dt.datetime) -> pd.DataFrame:
    """Only what was known at `issue`: rows with available_by <= issue and no
    missing value, then for each point and hour the freshest one (smallest
    lead). A missing value is never replaced by a newer lead."""
    t = wpp._ts(issue)
    known = df[(df["available_by"] <= t) & df[VALUE_COLUMNS].notna().all(axis=1)]
    out = (known.sort_values(["area", "point", "time", "lead_days"])
           .drop_duplicates(["area", "point", "time"], keep="first")
           .reset_index(drop=True))
    assert_known(out, t)
    return out


def assert_known(df: pd.DataFrame, issue) -> None:
    """Raise LeakageError if any row was not known at `issue`. Every model
    input built from forecasts goes through this (day 22's features too)."""
    t = wpp._ts(issue)
    # "not known to be in time", so that a row without a time is late too
    late = df[~(df["available_by"] <= t)]
    if len(late):
        r = late.iloc[0]
        raise LeakageError(f"{len(late)} forecast row(s) not known at {t}: e.g. {r['point']} {r['time']} "
                           f"lead {r['lead_days']} known from {r['available_by']}")


def day_hours(day) -> tuple[pd.Timestamp, pd.Timestamp]:
    """(start, end] of the hour labels that lie inside `day`: D 01:00 … D+1 00:00."""
    d = pd.Timestamp(jst_day(day), tz=JST)
    return d, d + pd.Timedelta(days=1)


def for_day(day, issue=None, df: pd.DataFrame | None = None, *, config: dict | None = None,
            **load_kw) -> pd.DataFrame:
    """What a day-ahead model may see about `day`'s weather when it predicts
    at `issue` (default: kaze's issue time, the evening before)."""
    cfg = config or load_config()
    issue = issue_time(day, cfg) if issue is None else wpp._ts(issue)
    lo, hi = day_hours(day)
    if df is None:
        df = load_forecast(start=lo + pd.Timedelta(hours=1), end=hi + pd.Timedelta(hours=1), config=cfg, **load_kw)
    part = df[(df["time"] > lo) & (df["time"] <= hi)]
    return as_of(part, issue)


def lead_rule(cfg: dict | None = None) -> list[tuple[int, int | None]]:
    """For each hour label of tomorrow (1..24, 24 = midnight at the end), the
    lead a day-ahead model gets with the default issue time and lag: the
    smallest lead whose values are known by then, or None."""
    cfg = cfg or load_config()
    day = pd.Timestamp("2000-01-02", tz=JST)
    issue = issue_time(day.date(), cfg)
    out = []
    for h in range(1, 25):
        t = day + pd.Timedelta(hours=h)
        ok = [int(n) for n in sorted(cfg["leads"]) if available_by(t, int(n), cfg) <= issue]
        out.append((h, ok[0] if ok else None))
    return out
