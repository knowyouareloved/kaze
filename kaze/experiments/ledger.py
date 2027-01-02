"""The experiment ledger (roadmap day 27): every backtest run is one line in `experiments/ledger.jsonl`.

    from kaze.experiments import ledger as xl
    e = xl.record(predictions, name="physics, k over 28 days", model="Physics",
                  params={"window_days": 28, "min_days": 14}, settings=result.settings, table=table)
    xl.compare(xl.read())                       # one row per run, only the settings that differ
    print(xl.render(xl.compare(xl.read())))     # the same as `kaze report`

**What a line holds** (one JSON object, keys sorted, no NaN: a missing number is null):

- `id`: `r<UTC time>-<6 hex>`, the hex from the hash of everything else in the line
- `at` (UTC, ISO), `name` (what the run is, in words), `batch` (runs made together to be compared),
  `notes`
- `model` and `params`: the model's class and the settings it was made with
- `settings`: the harness's own settings (`Result.settings`: target, first, last, cut-off, window,
  refit_every, …) without its timing, which goes to `seconds`
- `data`: `hash` = `frame_hash()` of the exact table handed to the harness, its rows, areas and date
  range, plus whatever the caller knows about where it came from (e.g. the feature table's cache key)
- `code`: the git commit, whether tracked files under `kaze/`, `pyproject.toml` or `uv.lock` had
  changes not committed yet (`dirty`), and `source` = the sha256 of every `kaze/**/*.py`, so a dirty
  run can still be told apart from a clean one
- `env`: python, pandas, numpy, pyarrow, duckdb versions and the platform
- `eval`: the rows the metrics are over: slots, area-days, first and last day, and `hash` = the hash of
  the sorted (area, day) list. Two runs are only like for like when their `eval.hash` is equal;
  `compare()` says so when it isn't.
- `metrics`: `all` and one block per grouping asked for (`area`, `season`): rows, days, MAE, nMAE, bias,
  RMSE, exactly as `kaze.backtest.score()` defines them

**Append-only.** `append()` only ever adds a line at the end; nothing here rewrites or deletes one.
A run that turned out wrong stays in the ledger, and the run that replaces it says why in `notes`.
`read()` refuses a file with a broken line, a line without the required keys or two lines with one
id, and says which line.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import platform
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from kaze.backtest import harness as bh
from kaze.errors import KazeError

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "experiments" / "ledger.jsonl"
SCHEMA = 1
METRICS = ("rows", "days", "mae", "nmae", "bias", "rmse")
REQUIRED = ("id", "at", "schema", "name", "model", "params", "settings", "data", "code", "eval", "metrics")
CODE_PATHS = ("kaze", "pyproject.toml", "uv.lock")


class LedgerError(KazeError, ValueError):
    """The ledger file, or a line about to go into it, isn't what it should be."""


# ------------------------------------------------------------------ hashes

def frame_hash(df: pd.DataFrame) -> str:
    """sha256 of a table's content: its row count, column names (sorted) and values.

    Numbers (bool and int included) are hashed as little-endian float64 with one NaN and
    one zero (so -0.0 = 0.0 and 1 = 1.0 = True); anything else as its text, a missing value
    as its own marker. Row order counts: the harness's inputs come in one fixed order
    (the feature table's area, date, slot), and a reordered table is another input.
    The text of a date or time is whatever pandas prints, so the pandas version is kept
    in `env` beside it.
    """
    h = hashlib.sha256(f"kaze-frame-v1\0{len(df)}\n".encode())
    for c in sorted(df.columns, key=str):
        s = df[c]
        h.update(b"\x1ecol\0" + str(c).encode("utf-8") + b"\0")
        if pd.api.types.is_bool_dtype(s) or (pd.api.types.is_numeric_dtype(s)
                                              and not isinstance(s.dtype, pd.CategoricalDtype)):
            v = pd.to_numeric(s, errors="coerce").astype("float64").to_numpy(dtype="<f8", copy=True)
            v[np.isnan(v)] = np.nan
            v = v + 0.0                   # -0.0 → 0.0
            h.update(b"n" + v.tobytes())
        else:
            miss = s.isna().to_numpy()
            txt = s.astype(str).to_numpy(dtype=object)
            txt[miss] = "\x00"
            h.update(b"t" + "\x1f".join(txt.tolist()).encode("utf-8"))
    return h.hexdigest()


def keys_hash(rows: pd.DataFrame, keys: Iterable[str] = ("area", "date")) -> str:
    """sha256 of the sorted, distinct `keys` tuples of `rows` (which area-days a score is over)."""
    keys = list(keys)
    k = rows[keys].astype(str).drop_duplicates().sort_values(keys)
    text = "\n".join("|".join(r) for r in k.itertuples(index=False, name=None))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_hash(root: Path = ROOT) -> str:
    """sha256 of every `kaze/**/*.py` (path and bytes), in path order."""
    h = hashlib.sha256()
    for p in sorted((Path(root) / "kaze").rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


def code_version(root: Path = ROOT) -> dict:
    """{"commit": sha or None, "dirty": bool or None, "source": source_hash()}."""
    root = Path(root)
    out: dict[str, Any] = {"commit": None, "dirty": None, "source": source_hash(root)}
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                                check=True, timeout=30).stdout.strip()
        st = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no", "--", *CODE_PATHS],
                            cwd=root, capture_output=True, text=True, check=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    out["commit"], out["dirty"] = commit or None, bool(st.strip())
    return out


def environment() -> dict:
    """Versions that can change a number: python, pandas, numpy, pyarrow, duckdb; and the platform."""
    import importlib.metadata as md
    out = {"python": platform.python_version(), "platform": f"{platform.system()} {platform.machine()}"}
    for p in ("pandas", "numpy", "pyarrow", "duckdb", "pvlib"):
        try:
            out[p] = md.version(p)
        except md.PackageNotFoundError:
            out[p] = None
    return out


# ------------------------------------------------------------------ a line

def _clean(x):
    """JSON-safe: NaN/inf → None, numpy scalars → python, dates → ISO text, tuples → lists."""
    if isinstance(x, Mapping):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not math.isfinite(float(x)) else float(x)
    if isinstance(x, (dt.date, dt.datetime, pd.Timestamp)):
        return x.isoformat()
    return x


def metrics(predictions: pd.DataFrame, by: Iterable[str] = ("area",)) -> dict:
    """{"all": {rows, days, mae, nmae, bias, rmse}, "<group>": {value: {...}}} via `score()`."""
    p = predictions
    by = list(by)
    if "season" in by and "season" not in p.columns:
        from kaze.physics.baseline import season
        p = p.assign(season=[season(pd.Timestamp(d).date()) for d in p["date"]])
    s = bh.score(p)
    out = {"all": {m: (s.iloc[0][m] if len(s) else None) for m in METRICS}}
    for g in by:
        sg = bh.score(p, by=g)
        out[g] = {str(r[g]): {m: r[m] for m in METRICS} for r in sg.to_dict("records")}
    return _clean(out)


def eval_rows(predictions: pd.DataFrame) -> dict:
    d = predictions.dropna(subset=["actual", "pred"])
    dates = pd.to_datetime(d["date"]) if len(d) else pd.Series([], dtype="datetime64[ns]")
    return {"slots": len(d), "area_days": int(d[["area", "date"]].drop_duplicates().shape[0]),
            "first": str(dates.min().date()) if len(d) else None,
            "last": str(dates.max().date()) if len(d) else None,
            "hash": keys_hash(d)}


def data_info(table: pd.DataFrame, **extra) -> dict:
    """What the harness was handed: content hash, rows, areas, date range (+ `extra`, e.g. a cache key)."""
    dates = pd.to_datetime(table["date"]) if "date" in table.columns and len(table) else None
    out = {"hash": frame_hash(table), "rows": len(table), "columns": len(table.columns),
           "areas": sorted(map(str, table["area"].unique())) if "area" in table.columns else None,
           "first": str(dates.min().date()) if dates is not None else None,
           "last": str(dates.max().date()) if dates is not None else None}
    out.update(extra)
    return _clean(out)


def _id(body: dict, at: dt.datetime) -> str:
    h = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return f"r{at.strftime('%Y%m%dT%H%M%SZ')}-{h[:6]}"


def entry(predictions: pd.DataFrame, *, name: str, model: str, params: Mapping | None = None,
          settings: Mapping | None = None, table: pd.DataFrame | None = None, data: Mapping | None = None,
          by: Iterable[str] = ("area",), batch: str | None = None, notes: str = "",
          code: Mapping | None = None, env: Mapping | None = None, at: dt.datetime | None = None) -> dict:
    """One ledger line for a run, scored on `predictions` (area, date, actual, pred; the rows to score).

    `data` is `data_info(table)` unless given. `code` and `env` default to this checkout.
    """
    for c in ("area", "date", "actual", "pred"):
        if c not in predictions.columns:
            raise LedgerError(f"the predictions have no {c!r} column")
    if not name or not model:
        raise LedgerError("a run needs a name and a model")
    if data is None:
        if table is None:
            raise LedgerError("say what the run was fitted on: give the table or data=…")
        data = data_info(table)
    at = (at or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).replace(microsecond=0)
    settings = dict(settings or {})
    seconds = settings.pop("seconds", None)
    body = _clean({"schema": SCHEMA, "at": at.isoformat().replace("+00:00", "Z"), "name": name,
                   "batch": batch, "notes": notes, "model": model, "params": dict(params or {}),
                   "settings": settings, "seconds": seconds, "data": dict(data),
                   "code": dict(code) if code is not None else code_version(),
                   "env": dict(env) if env is not None else environment(),
                   "eval": eval_rows(predictions), "metrics": metrics(predictions, by)})
    return {"id": _id(body, at), **body}


# ------------------------------------------------------------------ the file

def append(e: Mapping, ledger: Path = LEDGER) -> dict:
    """Add one line at the end of the ledger (made if missing). Never rewrites a line."""
    missing = [k for k in REQUIRED if k not in e]
    if missing:
        raise LedgerError(f"a ledger line needs {missing}")
    ledger = Path(ledger)
    if ledger.exists() and any(x["id"] == e["id"] for x in read(ledger)):
        raise LedgerError(f"id {e['id']} is already in {ledger}")
    line = json.dumps(_clean(dict(e)), sort_keys=True, ensure_ascii=False, allow_nan=False)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger, "a+b") as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                raise LedgerError(f"{ledger} doesn't end with a newline: its last line may be cut off")
        f.write(line.encode("utf-8") + b"\n")
    return dict(e)


def record(predictions: pd.DataFrame, *, ledger: Path = LEDGER, **kwargs) -> dict:
    """`entry()` then `append()`: score a run and write it down. Returns the line."""
    return append(entry(predictions, **kwargs), ledger)


def read(ledger: Path = LEDGER) -> list[dict]:
    """Every line, oldest first. A missing file is an empty ledger."""
    ledger = Path(ledger)
    if not ledger.exists():
        return []
    out, seen = [], set()
    for n, raw in enumerate(ledger.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            raise LedgerError(f"{ledger}:{n}: empty line")
        try:
            e = json.loads(raw)
        except json.JSONDecodeError as err:
            raise LedgerError(f"{ledger}:{n}: not JSON ({err.msg})") from err
        if not isinstance(e, dict):
            raise LedgerError(f"{ledger}:{n}: not an object")
        missing = [k for k in REQUIRED if k not in e]
        if missing:
            raise LedgerError(f"{ledger}:{n}: no {missing}")
        if e["id"] in seen:
            raise LedgerError(f"{ledger}:{n}: id {e['id']} twice")
        seen.add(e["id"])
        out.append(e)
    return out


def select(entries: list[dict], *, ids: Iterable[str] | None = None, batch: str | None = None,
           name: str | None = None, last: int | None = None) -> list[dict]:
    """Runs by id (a prefix is enough if it picks one run), batch, a piece of the name, or the newest `last`."""
    out = list(entries)
    if ids:
        picked = []
        for i in ids:
            hit = [e for e in out if e["id"] == i] or [e for e in out if e["id"].startswith(i)]
            if len(hit) != 1:
                raise LedgerError(f"id {i!r}: {len(hit)} runs match")
            picked.append(hit[0])
        out = picked
    if batch is not None:
        out = [e for e in out if e.get("batch") == batch]
    if name is not None:
        out = [e for e in out if name.lower() in e["name"].lower()]
    if last is not None:
        out = out[-last:] if last > 0 else []
    return out


# ------------------------------------------------------------------ comparing runs

def _flat(d: Mapping, prefix: str) -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, Mapping):
            out.update(_flat(v, key + "."))
        else:
            out[key] = json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, list) else v
    return out


def compare(entries: list[dict], *, by: str | None = None, metric: str = "nmae") -> pd.DataFrame:
    """One row per run: id, name, model, every setting that differs between these runs (params.*,
    settings.*), the short hashes of the input table (`data`), of the area-days scored (`eval`) and the
    commit (`code`, `*` = uncommitted changes), then the metrics over every scored slot (slots,
    area-days, mae, nmae, bias, rmse), or with `by` ("area", "season") one `metric` column per group
    and `all <metric>`.

    `df.attrs["same_rows"]` / `["same_data"]` / `["same_code"]` say whether every run was scored on
    the same area-days, fitted on the same table, with the same source.
    """
    if not entries:
        return pd.DataFrame(columns=["id", "name", "model"])
    flat = [{**_flat({"model": e["model"]}, ""), **_flat(e["params"], "params."),
             **_flat(e["settings"], "settings.")} for e in entries]
    keys = list(dict.fromkeys(k for f in flat for k in f if k != "model"))
    differ = [k for k in keys if len({json.dumps(f.get(k), sort_keys=True, default=str) for f in flat}) > 1]
    rows = []
    for e, f in zip(entries, flat):
        r = {"id": e["id"], "name": e["name"], "model": e["model"]}
        r.update({k: f.get(k) for k in differ})
        commit = (e["code"].get("commit") or "?")[:7] + ("*" if e["code"].get("dirty") else "")
        r.update({"data": e["data"]["hash"][:8], "eval": e["eval"]["hash"][:8], "code": commit})
        if by is None:
            a = e["metrics"]["all"]
            r.update({"slots": a.get("rows"), "area-days": a.get("days"),
                      **{m: a.get(m) for m in ("mae", "nmae", "bias", "rmse")}})
        else:
            groups = e["metrics"].get(by)
            if groups is None:
                raise LedgerError(f"run {e['id']} has no metrics by {by!r}")
            r.update({str(g): v.get(metric) for g, v in sorted(groups.items())})
            r[f"all {metric}"] = e["metrics"]["all"].get(metric)
        rows.append(r)
    df = pd.DataFrame(rows)
    df.attrs["same_rows"] = len({e["eval"]["hash"] for e in entries}) == 1
    df.attrs["same_data"] = len({e["data"]["hash"] for e in entries}) == 1
    df.attrs["same_code"] = len({e["code"]["source"] for e in entries}) == 1
    df.attrs["by"], df.attrs["metric"] = by, metric
    return df


INFO = ("id", "name", "model", "data", "eval", "code")


def _fmt(metric: str, v) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    if metric in ("slots", "area-days", "rows", "days"):
        return f"{int(v):,}"
    if metric in ("mae", "rmse"):
        return f"{v:,.0f}"
    if metric == "bias":
        return f"{100 * v:+.2f}%"
    if metric == "nmae":
        return f"{100 * v:.2f}%"       # two decimals: runs of one batch are often this close
    return f"{v:g}" if isinstance(v, float) else str(v)


def render(df: pd.DataFrame) -> str:
    """`compare()` as a markdown table, with a line saying whether the runs are like for like."""
    if df.empty:
        return "_no runs._\n"
    by, metric = df.attrs.get("by"), df.attrs.get("metric", "nmae")
    cols = list(df.columns)
    config = [c for c in cols if c in INFO or c.startswith(("params.", "settings."))]
    L = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" if c in config else "---:" for c in cols) + "|"]
    for r in df.to_dict("records"):
        cells = []
        for c in cols:
            v = r[c]
            if c in config:
                missing = v is None or (isinstance(v, float) and math.isnan(v))
                cells.append("–" if missing else (f"{v:g}" if isinstance(v, float) else str(v)))
            else:
                cells.append(_fmt(c if by is None else metric, v))
        L.append("| " + " | ".join(cells) + " |")
    notes = ["every run is scored on the same area-days (equal `eval` hash): like for like."
             if df.attrs.get("same_rows") else
             "**not like for like:** the runs are scored on different area-days (`eval` hash).",
             "same input table." if df.attrs.get("same_data") else "**the input tables differ** (`data` hash).",
             "same code." if df.attrs.get("same_code") else "the code differs between runs (`code`)."]
    what = "metrics over every scored slot" if by is None else f"{metric} by {by}"
    return "\n".join(L) + f"\n\n{what}. " + " ".join(notes) + "\n"


__all__ = ["LEDGER", "METRICS", "SCHEMA", "LedgerError", "append", "code_version", "compare", "data_info",
           "entry", "environment", "eval_rows", "frame_hash", "keys_hash", "metrics", "read", "record",
           "render", "select", "source_hash"]
