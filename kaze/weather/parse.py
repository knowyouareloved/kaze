"""Read Open-Meteo archive responses (raw JSON, exactly as downloaded) into a
tidy hourly table, and check that a raw month is what kaze asked for.

One file = one point, one calendar month (JST):
`data/weather/raw/observed/<area>/<point>/<YYYY-MM>.json`.

The tidy table (`OBS_COLUMNS`) has one row per point per hour:

- `time`: tz-aware JST, the time Open-Meteo labels the row with.
  **Radiation is the mean over the hour that ends at `time`**; temperature
  and cloud cover are the value at `time`. Matching this to the grid's
  30-minute slots is `kaze.align`'s job (day 21), so nothing is shifted here.
- `ghi_wm2` (global horizontal, `shortwave_radiation`), `dni_wm2` (direct
  normal), `dhi_wm2` (diffuse horizontal): W/m².
- `temp_c` (2 m air temperature, °C), `cloud_pct` (total cloud cover, %).

The checks (`check_month`) are the weather version of the day 09 contract:
the units are the ones asked for, the offset is JST, the month is complete
and hourly, nothing is null, values are physically possible, and there is
no sunshine at 1–3 am. Errors mean the file isn't served by `load_observed`.
"""
from __future__ import annotations

import calendar
import json
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from kaze.errors import KazeError
from kaze.weather import points as wp

JST = "Asia/Tokyo"
JST_OFFSET_S = 9 * 3600
RAW = wp.ROOT / "data" / "weather" / "raw" / "observed"

# Open-Meteo hourly variable -> tidy column
COLUMNS: dict[str, str] = {
    "shortwave_radiation": "ghi_wm2",
    "direct_normal_irradiance": "dni_wm2",
    "diffuse_radiation": "dhi_wm2",
    "temperature_2m": "temp_c",
    "cloud_cover": "cloud_pct",
}
VALUE_COLUMNS = list(COLUMNS.values())
OBS_COLUMNS = ["time", "area", "point", *VALUE_COLUMNS, "source_file"]
RADIATION = ["ghi_wm2", "dni_wm2", "dhi_wm2"]

# physically possible values. Above the top of the atmosphere (about 1,361
# W/m² plus Earth's orbit, at most ~1,412) nothing reaches the ground.
LIMITS: dict[str, tuple[float, float]] = {
    "ghi_wm2": (0.0, 1412.0),
    "dni_wm2": (0.0, 1412.0),
    "dhi_wm2": (0.0, 1412.0),
    "temp_c": (-50.0, 50.0),
    "cloud_pct": (0.0, 100.0),
}
# hours (JST labels) whose radiation covers 0:00–3:00 JST: the sun is down
# everywhere in Japan then, all year
NIGHT_LABELS = (1, 2, 3)
NIGHT_TOL_WM2 = 1.0
DIFFUSE_TOL_WM2 = 2.0


class ParseError(KazeError, ValueError):
    """A response that isn't the weather kaze asked for."""


@dataclass
class Report:
    name: str
    rows: int = 0
    grid: tuple[float, float, float] | None = None  # cell lat, lon, elevation
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def text(self) -> str:
        lines = [f"{self.name}: {self.rows} rows, {len(self.errors)} error(s), {len(self.warnings)} warning(s)"]
        lines += [f"  error: {e}" for e in self.errors] + [f"  warning: {w}" for w in self.warnings]
        return "\n".join(lines)


# ---------------------------------------------------------------- paths

def month_name(year: int, month: int) -> str:
    if not 1 <= month <= 12:
        raise ValueError(f"month {month} out of range")
    return f"{year:04d}-{month:02d}.json"


def month_path(area: str, point: str, year: int, month: int, raw: Path = RAW) -> Path:
    return Path(raw) / area / point / month_name(year, month)


def month_of(path: Path) -> tuple[int, int]:
    """'.../2026-11.json' -> (2026, 11)."""
    stem = Path(path).stem
    try:
        y, m = stem.split("-")
        return int(y), int(m)
    except ValueError:
        raise ParseError(f"{path}: not a YYYY-MM.json file name") from None


# ---------------------------------------------------------------- reading

def _norm_unit(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).replace(" ", "")


def _not_json(constant: str) -> float:
    """Python's json also reads NaN and Infinity, which JSON doesn't have."""
    raise ValueError(f"{constant} isn't a JSON value")


def load_json(data: bytes, name: str = "response") -> dict:
    try:
        raw = json.loads(data.decode("utf-8"), parse_constant=_not_json)
    except ValueError as e:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        raise ParseError(f"{name}: not JSON ({e})") from None
    if not isinstance(raw, dict):
        raise ParseError(f"{name}: JSON is not an object")
    if raw.get("error"):
        raise ParseError(f"{name}: Open-Meteo error: {raw.get('reason', 'no reason given')}")
    return raw


def block(raw: dict, key: str, name: str) -> dict:
    """`raw[key]` ("hourly" or "hourly_units"), which has to be an object. A
    missing one is empty: the caller then says which variable it lacks."""
    value = raw.get(key) or {}
    if not isinstance(value, dict):
        raise ParseError(f"{name}: {key} is {type(value).__name__}, expected an object")
    return value


def floats(values: object, hours: int, var: str, name: str) -> list[float]:
    """One hourly variable -> numbers, null as NaN. Anything else in the list,
    or a list of another length, is a ParseError: a bad response has to end up
    in the report of its month, not stop the run that fetched it."""
    if not isinstance(values, list):
        raise ParseError(f"{name}: {var} is {type(values).__name__}, expected a list")
    if len(values) != hours:
        raise ParseError(f"{name}: {var} has {len(values)} values for {hours} times")
    out = []
    for v in values:
        if v is None:
            out.append(float("nan"))
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e300:
            out.append(float(v))
        else:
            raise ParseError(f"{name}: {var} has a value that isn't a number: {str(v)[:40]!r}")
    return out


def hour_labels(hourly: dict, name: str) -> pd.Series:
    """The response's `time` list as tz-aware JST timestamps."""
    if "time" not in hourly:
        raise ParseError(f"{name}: no hourly time")
    times = hourly["time"]
    if not isinstance(times, list) or not all(isinstance(t, str) for t in times):
        raise ParseError(f"{name}: time isn't a list of texts")
    try:
        return pd.to_datetime(pd.Series(times, dtype=object), format="%Y-%m-%dT%H:%M").dt.tz_localize(JST)
    except (ValueError, TypeError) as e:
        raise ParseError(f"{name}: time isn't ISO 8601 local time ({e})") from None


def cell(raw: dict) -> tuple[float, float, float] | None:
    """The grid cell the server answered for: latitude, longitude, elevation."""
    lat, lon, elevation = raw.get("latitude"), raw.get("longitude"), raw.get("elevation")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and isinstance(elevation, (int, float)):
        return float(lat), float(lon), float(elevation)
    return None


def _series(hourly: dict, var: str, model: str | None, name: str) -> list:
    for key in (var, f"{var}_{model}" if model else None):
        if key and key in hourly:
            return hourly[key]
    raise ParseError(f"{name}: no hourly {var!r} in the response")


def _unit(units: dict, var: str, model: str | None) -> str | None:
    for key in (var, f"{var}_{model}" if model else None):
        if key and key in units:
            return units[key]
    return None


def parse_bytes(data: bytes, area: str, point: str, source_file: str = "",
                config: dict | None = None) -> pd.DataFrame:
    """One raw response -> tidy hourly table (OBS_COLUMNS). Raises
    ParseError if a variable or its unit isn't the one kaze asked for."""
    cfg = config or wp.load_config()
    name = source_file or "response"
    raw = load_json(data, name)
    model = cfg.get("model")
    hourly, units = block(raw, "hourly", name), block(raw, "hourly_units", name)
    times = hour_labels(hourly, name)
    out: dict[str, object] = {"time": times}
    for var, col in COLUMNS.items():
        want = cfg.get("units", {}).get(var)
        got = _unit(units, var, model)
        if want is not None and (got is None or _norm_unit(got) != _norm_unit(want)):
            raise ParseError(f"{name}: {var} is in {got!r}, expected {want!r}")
        out[col] = floats(_series(hourly, var, model, name), len(times), var, name)
    off = raw.get("utc_offset_seconds")
    if off != JST_OFFSET_S:
        raise ParseError(f"{name}: utc_offset_seconds is {off!r}, expected {JST_OFFSET_S} (JST)")
    df = pd.DataFrame(out)
    df["area"] = area
    df["point"] = point
    df["source_file"] = source_file
    df.attrs["grid"] = cell(raw)
    return df[OBS_COLUMNS]


def parse_file(path: str | Path, config: dict | None = None) -> pd.DataFrame:
    """A file under RAW: area and point come from its folders."""
    path = Path(path)
    return parse_bytes(path.read_bytes(), area=path.parent.parent.name, point=path.parent.name,
                       source_file=f"{path.parent.parent.name}/{path.parent.name}/{path.name}", config=config)


# ---------------------------------------------------------------- checking

def check_month(data: bytes, year: int, month: int, area: str = "", point: str = "",
                name: str = "", config: dict | None = None) -> Report:
    """Everything a raw month has to be before kaze uses it."""
    return read_month(data, year, month, area, point, name, config)[0]


def read_month(data: bytes, year: int, month: int, area: str = "", point: str = "",
               name: str = "", config: dict | None = None) -> tuple[Report, pd.DataFrame | None]:
    """`check_month`'s report together with the table it judged (None when it
    couldn't be parsed), so loading a month doesn't parse it twice."""
    rep = Report(name or f"{area}/{point}/{month_name(year, month)}")
    try:
        df = parse_bytes(data, area, point, rep.name, config)
    except ParseError as e:
        rep.errors.append(str(e))
        return rep, None
    rep.rows = len(df)
    rep.grid = df.attrs["grid"]
    days = calendar.monthrange(year, month)[1]
    first = pd.Timestamp(year=year, month=month, day=1, tz=JST)
    want = pd.date_range(first, periods=days * 24, freq="h")
    if len(df) != len(want) or not (df["time"].reset_index(drop=True) == want.to_series().reset_index(drop=True)).all():
        extra = df["time"][~df["time"].isin(want)]
        gone = want.difference(pd.DatetimeIndex(df["time"]))
        rep.errors.append(f"not the hours of {year}-{month:02d}: {len(df)} rows for {len(want)} hours"
                          + (f", {len(gone)} missing (e.g. {gone[0]})" if len(gone) else "")
                          + (f", {len(extra)} outside the month (e.g. {extra.iloc[0]})" if len(extra) else ""))
    for c in VALUE_COLUMNS:
        n = int(df[c].isna().sum())
        if n:
            first_na = df.loc[df[c].isna(), "time"].iloc[0]
            rep.errors.append(f"{n} null {c} value(s), first at {first_na}")
        lo, hi = LIMITS[c]
        bad = df[(df[c] < lo) | (df[c] > hi)]
        if len(bad):
            rep.errors.append(f"{len(bad)} {c} value(s) outside {lo:g}…{hi:g}, e.g. {bad[c].iloc[0]:g} at "
                              f"{bad['time'].iloc[0]}")
    night = df[df["time"].dt.hour.isin(NIGHT_LABELS) & (df["ghi_wm2"] > NIGHT_TOL_WM2)]
    if len(night):
        rep.warnings.append(f"{len(night)} hour(s) with sunshine between 0:00 and 3:00 JST, e.g. "
                            f"{night['ghi_wm2'].iloc[0]:g} W/m² at {night['time'].iloc[0]}")
    over = df[df["dhi_wm2"] > df["ghi_wm2"] + DIFFUSE_TOL_WM2]
    if len(over):
        rep.warnings.append(f"{len(over)} hour(s) where diffuse > global, e.g. at {over['time'].iloc[0]}")
    return rep, df


def check_file(path: str | Path, config: dict | None = None) -> Report:
    return read_file(path, config)[0]


def read_file(path: str | Path, config: dict | None = None) -> tuple[Report, pd.DataFrame | None]:
    """`read_month` for a file under RAW: area, point and month come from its path."""
    path = Path(path)
    y, m = month_of(path)
    return read_month(path.read_bytes(), y, m, path.parent.parent.name, path.parent.name,
                      f"{path.parent.parent.name}/{path.parent.name}/{path.name}", config)


# ---------------------------------------------------------------- loading

def files(raw: Path = RAW, area: str | list[str] | None = None, point: str | None = None) -> list[Path]:
    """Every raw month on disk, sorted by area, point, month."""
    areas = [area] if isinstance(area, str) else area
    out = []
    for p in sorted(Path(raw).glob("*/*/*.json")):
        if areas and p.parent.parent.name not in areas:
            continue
        if point and p.parent.name != point:
            continue
        out.append(p)
    return out


def load_observed(area: str | list[str] | None = None, point: str | None = None, start=None, end=None,
                  *, raw: Path = RAW, strict: bool = True, config: dict | None = None) -> pd.DataFrame:
    """The tidy hourly table for every raw month on disk (optionally one area
    or point, and `start` <= time < `end`). With strict=True a month that
    fails `check_month` raises; with strict=False it is left out."""
    cfg = config or wp.load_config()
    frames = []
    for p in files(raw, area, point):
        rep, month = read_file(p, cfg)
        if month is None or not rep.ok:
            if strict:
                raise ParseError(rep.text())
            continue
        frames.append(month)
    if not frames:
        return pd.DataFrame({c: pd.Series(dtype="float64" if c in VALUE_COLUMNS else "object")
                             for c in OBS_COLUMNS})
    df = pd.concat(frames, ignore_index=True)
    if start is not None:
        df = df[df["time"] >= _ts(start)]
    if end is not None:
        df = df[df["time"] < _ts(end)]
    return df.sort_values(["area", "point", "time"]).reset_index(drop=True)


def _ts(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize(JST) if t.tzinfo is None else t.tz_convert(JST)
