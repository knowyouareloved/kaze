"""Capacity-weighted weather: one irradiance index per grid area (day 18).

kaze has one weather point per prefecture (day 15) and the certified solar
capacity per prefecture (day 17). An area's solar output follows the sunshine
where its panels are, not where its points happen to be, so the area's index is
the mean of its points weighted by the solar capacity of each point's
prefecture:

    index(area, hour) = Σ w_p · x_p(hour)      w_p = cap_p / Σ cap   (points p in the area)

The rule, and why:

- **capacity** = the `output_kw` of the point's prefecture in
  `data/capacity/prefecture.csv`, kind `solar`, status `operating` (operation
  start reported). `output_kw` is the certified, grid-side (AC) output, which
  every row has; `pv_kw` (the panels, DC) can be asked for with
  `measure="pv_kw"`. Certified but not reported as operating is left out: many
  such projects are never built.
- **what the weights miss** (the source's limits, `data/capacity/sources.json`):
  solar under 20 kW (almost all rooftops on houses) isn't in the FIT/FIP list,
  so the weights are those of non-residential solar. A prefecture served by two
  operators (静岡, 岐阜, 三重, 福井, 兵庫) counts whole in the area it is
  assigned to; `weights()` flags them (`split`) and the report says how much of
  each area's weight sits in one.
- **one point per prefecture**: the weight sits on the prefectural office's
  grid cell, even where the prefecture's panels are far from it. Municipality
  weights could move that later; today they can't, because the points are per
  prefecture.
- **missing values**: an hour where a point has no value is not quietly
  averaged over the points that remain (that would shift the index towards
  them). By default the index is missing (NaN) unless every point with weight
  is there (`min_coverage=1.0`); `coverage` says how much weight was there.

Every weather column is weighted the same way (GHI, DNI, DHI, temperature,
cloud cover); the irradiance index is `ghi_wm2`. Works on the observed table
(`load_observed`) and on the archived forecasts (`load_forecast`, kept apart by
`model` and `lead_days`, with `available_by` = the latest of its points').

If the capacity table isn't built yet, `load_weights()` refuses, unless asked
for the documented fallback `fallback=True`: equal weights, labelled
`basis = "equal"`.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.errors import KazeError
from kaze.weather import parse as wpp
from kaze.weather import points as wp

CAPACITY = wp.ROOT / "data" / "capacity"
PREF_CSV = CAPACITY / "prefecture.csv"
CAPACITY_SOURCES = CAPACITY / "sources.json"
MEASURES = ("output_kw", "pv_kw")
WEIGHT_COLUMNS = ["area", "point", "prefecture", "capacity_kw", "weight", "split", "basis", "as_of"]
# keys an input row can carry besides time/area/point that keep rows apart
EXTRA_KEYS = ("model", "lead_days")
TOL = 1e-9


class WeightError(KazeError, ValueError):
    """The weights can't be built, or don't make sense."""


def read_prefecture_csv(path: Path = PREF_CSV) -> list[dict]:
    path = Path(path)
    if not path.exists():
        raise WeightError(f"{path} isn't there: the capacity table is built by fetch-capacity.yml (day 17)")
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def capacity_weights(points: list[wp.Point], rows: list[dict], *, kind: str = "solar",
                     status: tuple[str, ...] = ("operating",), measure: str = "output_kw") -> pd.DataFrame:
    """One row per point: its prefecture's capacity and its share of its area's.

    `rows` are prefecture.csv's rows. Refuses a table from more than one
    release, a point whose prefecture isn't in the table or sits in another
    area there, and an area whose points have no capacity at all."""
    if measure not in MEASURES:
        raise WeightError(f"measure {measure!r}: one of {MEASURES}")
    releases = {r["as_of"] for r in rows}
    if len(releases) != 1:
        raise WeightError(f"prefecture table has {len(releases)} releases ({sorted(releases)}), expected one")
    as_of = releases.pop()
    by_pref: dict[str, dict] = {}
    for r in rows:
        p = by_pref.setdefault(r["prefecture"], {"area": r["area"], "split": r.get("split") == "yes", "kw": 0.0})
        if p["area"] != r["area"]:
            raise WeightError(f"{r['prefecture']} is in areas {p['area']} and {r['area']} in the table")
        if r["kind"] == kind and r["status"] in status:
            value = r.get(measure, "")
            if value in ("", None):
                raise WeightError(f"{r['prefecture']} {kind}/{r['status']}: no {measure}")
            kw = float(value)
            if not np.isfinite(kw) or kw < 0:
                raise WeightError(f"{r['prefecture']} {kind}/{r['status']}: {measure} = {value!r}")
            p["kw"] += kw
    out = []
    for pt in points:
        p = by_pref.get(pt.name_ja)
        if p is None:
            raise WeightError(f"point {pt.id}: {pt.name_ja or '(no name_ja)'} isn't in the capacity table")
        if p["area"] != pt.area:
            raise WeightError(f"point {pt.id}: area {pt.area}, but {pt.name_ja} is in area {p['area']} in the table")
        out.append({"area": pt.area, "point": pt.id, "prefecture": pt.name_ja, "capacity_kw": p["kw"],
                    "split": p["split"], "basis": f"capacity ({kind}, {'+'.join(status)}, {measure})",
                    "as_of": as_of})
    df = pd.DataFrame(out, columns=[c for c in WEIGHT_COLUMNS if c != "weight"])
    total = df.groupby("area")["capacity_kw"].transform("sum")
    empty = sorted(df.loc[total <= 0, "area"].unique())
    if empty:
        raise WeightError(f"area(s) {empty}: their points' prefectures have no {kind} capacity")
    df["weight"] = df["capacity_kw"] / total
    return df[WEIGHT_COLUMNS]


def equal_weights(points: list[wp.Point]) -> pd.DataFrame:
    """The fallback: every point in an area counts the same."""
    df = pd.DataFrame([{"area": p.area, "point": p.id, "prefecture": p.name_ja, "capacity_kw": np.nan,
                        "split": False, "basis": "equal", "as_of": ""} for p in points],
                      columns=[c for c in WEIGHT_COLUMNS if c != "weight"])
    df["weight"] = 1.0 / df.groupby("area")["point"].transform("count")
    return df[WEIGHT_COLUMNS]


def load_weights(path: Path = PREF_CSV, points: list[wp.Point] | None = None, *,
                 fallback: bool = False, **kw) -> pd.DataFrame:
    """Capacity weights from `data/capacity/prefecture.csv`; with fallback=True
    equal weights (basis "equal") if that table isn't built yet."""
    points = points if points is not None else wp.load_points()
    if not Path(path).exists() and fallback:
        return equal_weights(points)
    return capacity_weights(points, read_prefecture_csv(path), **kw)


def check_weights(w: pd.DataFrame) -> None:
    """Weights are finite, ≥ 0, one row per point, and sum to 1 in each area."""
    if w["point"].duplicated().any():
        raise WeightError(f"point(s) weighted twice: {sorted(w.loc[w['point'].duplicated(), 'point'])}")
    bad = w[~np.isfinite(w["weight"]) | (w["weight"] < 0)]
    if len(bad):
        raise WeightError(f"weights not finite and ≥ 0: {bad[['point', 'weight']].to_dict('records')}")
    sums = w.groupby("area")["weight"].sum()
    off = sums[(sums - 1).abs() > 1e-6]
    if len(off):
        raise WeightError(f"weights don't sum to 1 in area(s): {off.round(6).to_dict()}")


def area_index(df: pd.DataFrame, weights: pd.DataFrame, columns: list[str] | None = None,
               min_coverage: float = 1.0) -> pd.DataFrame:
    """The weighted mean of each column per area and hour.

    `df` is a long table with time, area, point and the value columns
    (`load_observed()` or `load_forecast()`). Rows whose point has no weight
    raise (a point the weights don't know is a mistake, not noise). The result
    has one row per time × area (× model × lead_days if present), the weighted
    columns, `coverage` (the share of the area's weight with a GHI value, or
    of the first column), `points` (how many points had one) and, for
    forecasts, `available_by` (the latest of the points')."""
    check_weights(weights)
    columns = list(columns or [c for c in wpp.VALUE_COLUMNS if c in df.columns])
    if not 0 < min_coverage <= 1:
        raise WeightError(f"min_coverage {min_coverage}: between 0 (exclusive) and 1")
    keys = ["time", "area", *[k for k in EXTRA_KEYS if k in df.columns]]
    out_cols = [*keys, *columns, "coverage", "points", *(["available_by"] if "available_by" in df.columns else [])]
    if df.empty:
        return pd.DataFrame({c: pd.Series(dtype="float64") for c in out_cols})
    w = weights.set_index("point")
    unknown = sorted(set(df["point"]) - set(w.index))
    if unknown:
        raise WeightError(f"no weight for point(s) {unknown}")
    moved = df["area"].astype(str).to_numpy() != w.loc[df["point"], "area"].to_numpy()
    if moved.any():
        raise WeightError(f"point(s) in another area than their weight: {sorted(set(df.loc[moved, 'point']))}")
    d = df[[*keys, "point", *columns, *(["available_by"] if "available_by" in df.columns else [])]].copy()
    dup = d.duplicated([*keys, "point"])
    if dup.any():
        raise WeightError(f"{int(dup.sum())} row(s) twice for the same point and hour")
    d["_w"] = w.loc[d["point"], "weight"].to_numpy()
    agg = {}
    for c in columns:
        present = d[c].notna()
        d[f"_wx_{c}"] = np.where(present, d["_w"] * d[c].fillna(0.0), 0.0)
        d[f"_wp_{c}"] = np.where(present, d["_w"], 0.0)
        agg[f"_wx_{c}"] = "sum"
        agg[f"_wp_{c}"] = "sum"
    first = columns[0]
    d["_n"] = d[first].notna().astype(int)
    agg["_n"] = "sum"
    if "available_by" in d.columns:
        agg["available_by"] = "max"
    g = d.groupby(keys, sort=True).agg(agg).reset_index()
    for c in columns:
        cov = g[f"_wp_{c}"]
        g[c] = np.where(cov >= min_coverage - TOL, g[f"_wx_{c}"] / cov.where(cov > 0), np.nan)
    g["coverage"] = g[f"_wp_{first}"].clip(upper=1.0)
    g["points"] = g["_n"].astype(int)
    return g[out_cols].reset_index(drop=True)


def load_index(area: str | list[str] | None = None, start=None, end=None, *, weights: pd.DataFrame | None = None,
               fallback: bool = False, min_coverage: float = 1.0, raw: Path = wpp.RAW) -> pd.DataFrame:
    """The capacity-weighted index over the observed weather on disk."""
    w = weights if weights is not None else load_weights(fallback=fallback)
    obs = wpp.load_observed(area, start=start, end=end, raw=raw)
    return area_index(obs, w, min_coverage=min_coverage)


# ------------------------------------------------------------------ report

def compare(obs: pd.DataFrame, weights: pd.DataFrame, column: str = "ghi_wm2") -> pd.DataFrame:
    """Per area: how far the capacity-weighted index is from a plain mean of
    the same points, over the hours where both are complete and the plain
    mean is above zero (daylight). Columns: area, hours, mean_equal,
    mean_weighted, mean_abs_diff, max_abs_diff (W/m² for GHI)."""
    pts = weights[["area", "point", "prefecture"]].copy()
    eq = pts.assign(capacity_kw=np.nan, split=False, basis="equal", as_of="")
    eq["weight"] = 1.0 / eq.groupby("area")["point"].transform("count")
    a = area_index(obs, weights, [column])
    b = area_index(obs, eq[WEIGHT_COLUMNS], [column])
    m = a.merge(b, on=["time", "area"], suffixes=("_w", "_e"))
    m = m[m[f"{column}_w"].notna() & m[f"{column}_e"].notna() & (m[f"{column}_e"] > 0)]
    rows = []
    for area, g in m.groupby("area"):
        diff = (g[f"{column}_w"] - g[f"{column}_e"]).abs()
        rows.append({"area": area, "hours": len(g), "first": g["time"].min(), "last": g["time"].max(),
                     "mean_equal": g[f"{column}_e"].mean(), "mean_weighted": g[f"{column}_w"].mean(),
                     "mean_abs_diff": diff.mean(), "max_abs_diff": diff.max()})
    return pd.DataFrame(rows, columns=["area", "hours", "first", "last", "mean_equal", "mean_weighted",
                                       "mean_abs_diff", "max_abs_diff"])


def _area_name(a: str) -> str:
    from kaze.weather.report import AREA_NAMES
    return AREA_NAMES.get(a, a)


def build_report(weights: pd.DataFrame | None, obs: pd.DataFrame | None = None,
                 points: list[wp.Point] | None = None) -> str:
    """`data/weather/INDEX.md`. weights=None: the capacity table isn't built yet.
    The text depends only on the data (no date of its own), so a rebuild with
    nothing new changes nothing (and the workflows commit nothing)."""
    points = points if points is not None else wp.load_points()
    lines = [
        "# weather: capacity-weighted index per area",
        "",
        ("_built by `python -m kaze.weather --index-report`; do not edit by hand. the rule and its limits: "
        "the docstring of `kaze/weather/index.py`._"),
        "",
        ("Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. "
        "Generated using Copernicus Climate Change Service information. "
        "Capacity: 出典：再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成 "
        "(METI/ANRE certified facility data, processed by kaze)."),
        "",
        "## the rule",
        "",
        ("index(area, hour) = Σ w·x over the area's points, w = the operating certified solar output (kW) of the "
        "point's prefecture ÷ the area's total. One point per prefecture, so each prefecture's capacity sits on "
        "its prefectural office's grid cell. Solar under 20 kW (house rooftops) isn't in the source, so these are "
        "the weights of non-residential solar. An hour where a point is missing has no index (NaN), it isn't "
        "averaged over the rest."),
        "",
    ]
    if weights is None:
        lines += [
            "## weights",
            "",
            ("not built yet: `data/capacity/prefecture.csv` isn't there. "
            "`fetch-capacity.yml` builds it on the 16th and 25th of each month (or by hand) and rebuilds this "
            "file in the same run. Until then `load_weights(fallback=True)` gives equal weights, labelled "
            "`basis = \"equal\"`."),
            "",
            f"{len(points)} points in {len({p.area for p in points})} areas are waiting for their weights.",
            "",
        ]
        return "\n".join(lines)
    check_weights(weights)
    as_of = weights["as_of"].iloc[0]
    lines += [f"## weights (FIT/FIP release as of {as_of}, operating solar, output kW)", ""]
    lines += ["| area | point | prefecture | capacity (MW) | weight | split prefecture |",
              "|---|---|---|---:|---:|---|"]
    for _, r in weights.sort_values(["area", "weight"], ascending=[True, False]).iterrows():
        lines.append(f"| {r['area']} {_area_name(r['area'])} | {r['point']} | {r['prefecture']} | "
                     f"{r['capacity_kw'] / 1000:,.1f} | {r['weight']:.1%} | {'yes' if r['split'] else ''} |")
    lines += ["", "| area | points | largest weight | weight in split prefectures | equal weight would be |",
              "|---|---:|---|---:|---:|"]
    for area, g in weights.groupby("area"):
        top = g.sort_values("weight", ascending=False).iloc[0]
        lines.append(f"| {area} {_area_name(area)} | {len(g)} | {top['point']} {top['weight']:.1%} | "
                     f"{g.loc[g['split'], 'weight'].sum():.1%} | {1 / len(g):.1%} |")
    lines.append("")
    if obs is not None and not obs.empty:
        c = compare(obs, weights)
        lines += ["## capacity-weighted vs plain mean (GHI, daylight hours on disk)", "",
                  "hours where every point of the area has a value and the plain mean is above 0 W/m².", "",
                  "| area | hours | from | to | plain mean | weighted mean | mean abs diff | max abs diff |",
                  "|---|---:|---|---|---:|---:|---:|---:|"]
        for _, r in c.iterrows():
            lines.append(f"| {r['area']} {_area_name(r['area'])} | {r['hours']:,} | {r['first']:%Y-%m-%d} | "
                         f"{r['last']:%Y-%m-%d} | {r['mean_equal']:.1f} | {r['mean_weighted']:.1f} | "
                         f"{r['mean_abs_diff']:.1f} | {r['max_abs_diff']:.1f} |")
        lines += ["", "(W/m². Hokkaido has one point, so the two are the same there.)", ""]
    return "\n".join(lines)


def write_report(path: Path, pref_csv: Path = PREF_CSV, raw: Path = wpp.RAW,
                 points: list[wp.Point] | None = None) -> str:
    points = points if points is not None else wp.load_points()
    if Path(pref_csv).exists():
        w = capacity_weights(points, read_prefecture_csv(pref_csv))
        obs = wpp.load_observed(raw=raw, strict=False)
    else:
        w, obs = None, None
    text = build_report(w, obs, points)
    Path(path).write_text(text, encoding="utf-8")
    return text
