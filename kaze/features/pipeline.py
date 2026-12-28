"""Build the feature table, cached by the hash of its inputs (roadmap day 22).

    from kaze.features import features
    f = features("09", "2026-05-01", "2026-06-01")   # Kyushu, May 2026
    f = features()                                   # every area, every day

`build()` does the work and says where the result is; `features()` reads it.

**The cache.** A build first works out a key: the sha256 of everything that
can change the result,

- the bytes of every grid store partition of the areas asked for (the store is
  rebuilt byte for byte from the raw files, `kaze.data.store`, so equal bytes
  mean equal rows),
- the bytes of the weather forecast Parquet (below), the weights, the calendar
  table and each area's lag in days,
- the query text, this package's source, and the DuckDB and pyarrow versions
  (a newer writer may write other bytes),
- the area list, the date range, the issue hour and the curtailment threshold.

If `data/features/cache/features-<key>.parquet` exists, it is the answer and
nothing is computed. Otherwise the query runs and the file is written whole or
not at all (`kaze.files`). Equal inputs give an equal file, byte for byte
(`tests/test_features.py` builds it twice into two empty caches and compares).

Two things make that true. Rows come out in one fixed order (area, date,
slot). And DuckDB runs on **one thread**: with several, a sum over floats can
be added up in a different order and come out a last bit apart, so the same
inputs would give different bytes. One thread is fast enough at this size
(`data/features/FEATURES.md` has the timings).

**The weather input.** The archived forecasts are JSON files, one per point and
month (`data/weather/raw/forecast/`). `forecast_parquet()` reads them once with
the tested parser (`kaze.weather.forecast.load_forecast`) into one Parquet file
in the cache, named by the hash of the raw files and the parser's source, and
the SQL reads that. Times are stored as JST wall clock, like the grid store.

The cache folder is not in git (`.gitignore`: `cache/`). Old entries are pruned
to the newest `KEEP` feature files and the newest forecast file.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import inspect
import io
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from kaze import calendar as kc
from kaze import files as kf
from kaze.data import store as ds
from kaze.errors import KazeError
from kaze.features import sql as fs
from kaze.grid.curtailment import MATERIAL_DAY_MWH
from kaze.physics import baseline as bl
from kaze.weather import forecast as fc

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "features" / "cache"
KEEP = 8
THREADS = 1   # see "Two things make that true" above
WX_COLUMNS = ["time", "area", "point", "lead_days", "ghi_wm2", "dni_wm2", "dhi_wm2", "temp_c",
              "cloud_pct", "available_by"]
WX_SCHEMA = pa.schema([
    ("time", pa.timestamp("us")), ("area", pa.string()), ("point", pa.string()), ("lead_days", pa.int32()),
    ("ghi_wm2", pa.float64()), ("dni_wm2", pa.float64()), ("dhi_wm2", pa.float64()),
    ("temp_c", pa.float64()), ("cloud_pct", pa.float64()), ("available_by", pa.timestamp("us")),
])


class FeatureError(KazeError, ValueError):
    """The feature table can't be built honestly from what was given."""


# ------------------------------------------------------------------ hashing

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _frame_sha(df: pd.DataFrame) -> str:
    """A content hash of a small lookup table (its CSV text, rows in a fixed order)."""
    buf = io.StringIO()
    df.to_csv(buf, index=False, lineterminator="\n", float_format="%.17g")
    return _sha(buf.getvalue().encode("utf-8"))


def code_version() -> str:
    """This package's source and the writers' versions: a change in any of them is a new key."""
    from kaze.features import pipeline as me
    parts = [inspect.getsource(fs), inspect.getsource(me),
             f"duckdb {duckdb.__version__}", f"pyarrow {pa.__version__}"]
    return _sha("\n".join(parts).encode("utf-8"))


# ------------------------------------------------------------------ the weather input

def _parser_version() -> str:
    from kaze.weather import parse as wpp
    return _sha((inspect.getsource(fc) + inspect.getsource(wpp) + pa.__version__).encode("utf-8"))


def raw_forecast_key(raw: Path = fc.RAW) -> str:
    """The hash of every raw forecast file (name and bytes) and the parser."""
    h = hashlib.sha256(_parser_version().encode())
    for p in sorted(Path(raw).rglob("*.json")):
        if p.name == "manifest.json":
            continue
        h.update(str(p.relative_to(raw)).encode("utf-8") + b"\0" + _file_sha(p).encode() + b"\n")
    return h.hexdigest()


def _wx_table(df: pd.DataFrame) -> pa.Table:
    missing = [c for c in WX_COLUMNS if c not in df.columns]
    if missing:
        raise FeatureError(f"forecast table lacks column(s) {missing}")
    d = df[WX_COLUMNS].copy()
    for c in ("time", "available_by"):
        t = pd.to_datetime(d[c])
        if t.dt.tz is None:
            raise FeatureError(f"forecast {c} must be timezone-aware")
        d[c] = t.dt.tz_convert(fc.JST).dt.tz_localize(None).astype("datetime64[us]")
    d["area"] = d["area"].astype(str)
    d["point"] = d["point"].astype(str)
    d["lead_days"] = d["lead_days"].astype("int32")
    d = d.sort_values(["area", "point", "time", "lead_days"], kind="stable", ignore_index=True)
    return pa.Table.from_pandas(d, schema=WX_SCHEMA, preserve_index=False).replace_schema_metadata(None)


def write_forecast(df: pd.DataFrame, path: Path) -> Path:
    """Write a tidy forecast table (`kaze.weather.forecast.FC_COLUMNS`) as the SQL's `wx` input."""
    path = Path(path)
    with kf.replacing(path, sync=False) as tmp:
        pq.write_table(_wx_table(df), tmp, compression="zstd")
    return path


def forecast_parquet(raw: Path = fc.RAW, cache: Path = CACHE) -> Path:
    """The raw forecasts as one Parquet file, reused while the raw files and the parser are unchanged."""
    cache = Path(cache)
    path = cache / f"forecast-{raw_forecast_key(raw)}.parquet"
    if not path.exists():
        t0 = time.perf_counter()
        write_forecast(fc.load_forecast(raw=raw), path)
        log.info("forecast parquet written in %.1f s: %s", time.perf_counter() - t0, path.name)
        for old in cache.glob("forecast-*.parquet"):
            if old != path:
                old.unlink(missing_ok=True)
    return path


# ------------------------------------------------------------------ the lookup tables

def lag_days(area: str, delay_hours: float, *, issue_hour: int | None = None) -> int:
    """Days from a target day D back to the newest grid day a forecast for D may use
    (`kaze.physics.baseline.last_known_day`). The same for every D: no daylight saving in Japan."""
    cfg = fc.load_config()
    if issue_hour is not None:
        cfg = {**cfg, "issue_hour_jst": issue_hour}
    lags = set()
    for day in (pd.Timestamp("2024-01-15").date(), pd.Timestamp("2026-07-15").date()):
        lags.add((day - bl.last_known_day(day, delay_hours, cfg=cfg)).days)
    if len(lags) != 1:
        raise FeatureError(f"area {area}: the lag isn't the same on every day ({sorted(lags)})")
    return lags.pop()


def lag_table(areas: list[str], delay: dict[str, float], issue_hour: int) -> pd.DataFrame:
    return pd.DataFrame({"area": areas,
                         "lag_days": [lag_days(a, float(delay.get(a, 0.0)), issue_hour=issue_hour)
                                      for a in areas]}).astype({"lag_days": "int32"})


def calendar_table(areas: list[str], start, end) -> pd.DataFrame:
    """`kaze.calendar.days()` per area: one row per area and date."""
    frames = []
    for a in areas:
        d = kc.days(start, end, a)
        d.insert(0, "area", a)
        frames.append(d[["area", "date", *fs.CAL_COLUMNS]])
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[s]")
    for c in fs.CAL_COLUMNS:
        if c in ("dow", "days_off_run"):
            out[c] = out[c].astype("int32")
        elif c == "school_break":
            out[c] = out[c].astype("float64")
        else:
            out[c] = out[c].astype(bool)
    return out


def weight_table(weights: pd.DataFrame) -> pd.DataFrame:
    w = weights[["area", "point", "weight"]].copy()
    w["area"] = w["area"].astype(str)
    w["point"] = w["point"].astype(str)
    w["weight"] = w["weight"].astype(float)
    return w.sort_values(["area", "point"], ignore_index=True)


# ------------------------------------------------------------------ the build

@dataclass(frozen=True)
class Built:
    path: Path
    key: str
    hit: bool            # True: read from the cache, nothing computed
    rows: int
    seconds: float
    areas: tuple[str, ...]
    start: str
    end: str


def _partitions(store: Path, areas: list[str]) -> list[Path]:
    return sorted(p for a in areas for p in Path(store).glob(f"area={a}/year=*/month=*/{ds.PART}"))


def _date(value, what: str) -> pd.Timestamp:
    t = pd.Timestamp(value)
    if t.tzinfo is not None:
        t = t.tz_convert(fc.JST).tz_localize(None)
    if t != t.normalize():
        raise FeatureError(f"{what} {value!r}: must be a date (midnight), the table is by whole days")
    return t


def _store_range(store: Path, areas: list[str]) -> tuple[pd.Timestamp, pd.Timestamp]:
    con = duckdb.connect()
    try:
        lo, hi = con.execute(
            f"SELECT min(date), max(date) FROM read_parquet(?, hive_partitioning = true, "
            f"hive_types = {ds.HIVE_TYPES})", [[str(p) for p in _partitions(store, areas)]]).fetchone()
    finally:
        con.close()
    return pd.Timestamp(lo), pd.Timestamp(hi) + pd.Timedelta(days=1)


def _prune(cache: Path, keep: int | None = None) -> None:
    keep = KEEP if keep is None else keep
    found = sorted(cache.glob("features-*.parquet"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for old in found[keep:]:
        old.unlink(missing_ok=True)


def build(area: str | list[str] | None = None, start=None, end=None, *,
          raw: Path = ds.RAW, store: Path | None = None, refresh: bool = True,
          forecast: pd.DataFrame | Path | None = None, weather_raw: Path = fc.RAW,
          weights: pd.DataFrame | None = None, delay: dict[str, float] | None = None,
          issue_hour: int | None = None, material_mwh: float = MATERIAL_DAY_MWH,
          cache: Path = CACHE, use_cache: bool = True) -> Built:
    """Build (or find) the feature table for `area` (code, list, or None for every
    area in the store) and the target days in [start, end) (dates; None = the
    store's first day / the day after its last).

    forecast: a tidy forecast table, a Parquet file written by `write_forecast`,
              or None to read the raw forecasts (`forecast_parquet`).
    weights / delay: day 18's weights and each area's publishing delay in hours;
              None reads the committed ones (`kaze.weather.index.load_weights`,
              `kaze.physics.baseline.delays`).
    use_cache: False computes even if a cached file exists (and overwrites it).
    """
    t0 = time.perf_counter()
    raw = Path(raw)
    store = Path(store) if store is not None else ds.store_for(raw)
    cache = Path(cache)
    if refresh:
        ds.build(raw, store)
    state = ds.load_state(store) if (store / ds.STATE).exists() else {}
    have = sorted({p.parts[-4].removeprefix("area=") for p in store.glob(f"area=*/year=*/month=*/{ds.PART}")})
    if not have:
        raise ds.StoreError(f"the store at {store} is empty; run: python -m kaze.data")
    areas = sorted([area] if isinstance(area, str) else (list(area) if area is not None else have))
    unknown = [a for a in areas if a not in have]
    if unknown:
        raise FeatureError(f"no grid data in the store for area(s) {unknown}")
    errs = {k: v for k, v in state.get("errors", {}).items()
            if not k.startswith("hourly") and k.split("/")[0].removeprefix("area=") in areas}
    if errs:
        k, v = min(errs.items())
        raise ds.StoreError(f"{len(errs)} raw file(s) failed to parse, first {k}: {v}")

    lo, hi = _store_range(store, areas)
    start = _date(start, "start") if start is not None else lo
    end = _date(end, "end") if end is not None else hi
    if end <= start:
        raise FeatureError(f"empty range: {start.date()} to {end.date()}")

    cfg = fc.load_config()
    issue_hour = int(cfg["issue_hour_jst"] if issue_hour is None else issue_hour)
    if not 0 <= issue_hour <= 23:
        raise FeatureError(f"issue hour {issue_hour}: 0 to 23")
    delay = bl.delays() if delay is None else delay
    if weights is None:
        from kaze.weather import index as wi
        weights = wi.load_weights()

    if forecast is None:
        wx_path = forecast_parquet(weather_raw, cache)
    elif isinstance(forecast, pd.DataFrame):
        tmp = write_forecast(forecast, cache / "forecast-given.tmp.parquet")
        wx_path = cache / f"forecast-given-{_file_sha(tmp)}.parquet"
        tmp.replace(wx_path)
    else:
        wx_path = Path(forecast)

    lags = lag_table(areas, delay, issue_hour)
    cal = calendar_table(areas, start.date(), end.date())
    w = weight_table(weights[weights["area"].astype(str).isin(areas)])
    parts = _partitions(store, areas)
    sql = fs.features_sql()
    params = {"start": start.date(), "end": end.date(), "issue_hour": issue_hour,
              "material": float(material_mwh)}
    inputs = {
        "code": code_version(), "sql": _sha(sql.encode("utf-8")),
        "params": {"areas": areas, **{k: str(v) for k, v in params.items()}},
        "grid": {str(p.relative_to(store)): _file_sha(p) for p in parts},
        "weather": _file_sha(wx_path), "weights": _frame_sha(w), "calendar": _frame_sha(cal),
        "lags": _frame_sha(lags),
    }
    key = _sha(json.dumps(inputs, sort_keys=True).encode("utf-8"))
    path = cache / f"features-{key}.parquet"
    if use_cache and path.exists():
        rows = pq.ParquetFile(path).metadata.num_rows
        return Built(path, key, True, rows, time.perf_counter() - t0, tuple(areas),
                     str(start.date()), str(end.date()))

    con = duckdb.connect()
    try:
        con.execute(f"SET threads = {int(THREADS)}")  # determinism: see the module doc
        con.execute(f"CREATE VIEW grid AS SELECT * FROM read_parquet({[str(p) for p in parts]!r}, "
                    f"hive_partitioning = true, hive_types = {ds.HIVE_TYPES})")
        con.execute(f"CREATE VIEW wx AS SELECT * FROM read_parquet('{str(wx_path).replace(chr(39), chr(39) * 2)}')")
        for name, frame in (("lags", lags), ("cal", cal), ("weights", w)):
            con.register(f"_{name}", frame)
            cast = " REPLACE (CAST(date AS DATE) AS date)" if name == "cal" else ""
            con.execute(f"CREATE TABLE {name} AS SELECT *{cast} FROM _{name}")
            con.unregister(f"_{name}")
        unknown_points = con.execute(
            "SELECT DISTINCT area, point FROM wx WHERE area IN (SELECT area FROM lags) "
            "AND (area, point) NOT IN (SELECT area, point FROM weights) ORDER BY 1, 2").fetchall()
        if unknown_points:
            raise FeatureError(f"no weight for forecast point(s) {unknown_points}")
        table = con.sql(sql, params=params).to_arrow_table()
    finally:
        con.close()
    if table.column_names != fs.COLUMNS:
        raise FeatureError(f"query returned {table.column_names}, expected {fs.COLUMNS}")
    table = table.replace_schema_metadata(None)
    with kf.replacing(path, sync=False) as tmp:
        pq.write_table(table, tmp, compression="zstd")
    _prune(cache)
    seconds = time.perf_counter() - t0
    log.info("features %s: %d rows in %.2f s", key[:12], table.num_rows, seconds)
    return Built(path, key, False, table.num_rows, seconds, tuple(areas), str(start.date()), str(end.date()))


def read(built: Built | Path) -> pd.DataFrame:
    """A built feature table as a DataFrame (date as a python date, times naive JST)."""
    path = built.path if isinstance(built, Built) else Path(built)
    return pq.read_table(path).to_pandas()


def features(area: str | list[str] | None = None, start=None, end=None, **kwargs) -> pd.DataFrame:
    """The feature table (see `build` for the arguments)."""
    return read(build(area, start, end, **kwargs))


def versions() -> dict[str, str]:
    return {"duckdb": duckdb.__version__, "pyarrow": pa.__version__, "pandas": pd.__version__,
            "kaze": importlib.metadata.version("kaze") if _installed() else "source"}


def _installed() -> bool:
    try:
        importlib.metadata.version("kaze")
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


__all__ = ["CACHE", "KEEP", "FeatureError", "Built", "build", "read", "features", "forecast_parquet",
           "write_forecast", "raw_forecast_key", "lag_days", "lag_table", "calendar_table", "weight_table",
           "code_version", "versions"]
