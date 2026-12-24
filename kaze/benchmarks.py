"""Official per-area numbers to score kaze against (HQ motion 8).

`data/benchmarks/anre_outlook.csv`: ANRE's forecast curtailment rate per grid
area and fiscal year, copied as printed (source, slide and the day it was read
in `data/benchmarks/sources.json`). One row per outlook × area × case, so a
newer outlook is added next to the old one, never written over it.

    from kaze.benchmarks import load_anre_outlook
    base = load_anre_outlook(case="base")      # FY2026, 10 areas, rate_pct
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from kaze.errors import KazeError

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data" / "benchmarks"
OUTLOOK = FOLDER / "anre_outlook.csv"
SOURCES = FOLDER / "sources.json"
COLUMNS = ["outlook", "issued", "fiscal_year", "area", "area_name", "case", "rate_pct", "curtailed_100m_kwh"]
AREAS = [f"{i:02d}" for i in range(1, 11)]


class BenchmarkError(KazeError, ValueError):
    """The benchmark file doesn't make sense."""


def check(df: pd.DataFrame, sources: dict) -> None:
    if list(df.columns) != COLUMNS:
        raise BenchmarkError(f"columns {list(df.columns)}, expected {COLUMNS}")
    dup = df.duplicated(["outlook", "fiscal_year", "area", "case"])
    if dup.any():
        raise BenchmarkError(f"{int(dup.sum())} row(s) twice for the same outlook, year, area and case")
    unknown = sorted(set(df["outlook"]) - set(sources["outlooks"]))
    if unknown:
        raise BenchmarkError(f"outlook(s) {unknown} have no entry in sources.json")
    for name, g in df.groupby("outlook"):
        src = sources["outlooks"][name]
        if set(g["issued"]) != {src["date"]}:
            raise BenchmarkError(f"{name}: issued {sorted(set(g['issued']))}, sources.json says {src['date']}")
        cases = set(src.get("cases", {}))
        if not set(g["case"]) <= cases:
            raise BenchmarkError(f"{name}: case(s) {sorted(set(g['case']) - cases)} not described in sources.json")
    bad_area = sorted(set(df["area"]) - set(AREAS))
    if bad_area:
        raise BenchmarkError(f"unknown area(s) {bad_area}")
    if not df["rate_pct"].between(0, 100).all():
        raise BenchmarkError("a rate outside 0–100 %")
    if (df["curtailed_100m_kwh"] < 0).any():
        raise BenchmarkError("negative curtailed energy")


def load_anre_outlook(case: str | None = None, path: Path = OUTLOOK, sources: Path = SOURCES) -> pd.DataFrame:
    """The outlook table, checked against its sources; optionally one case."""
    df = pd.read_csv(path, dtype={"outlook": str, "issued": str, "area": str, "area_name": str, "case": str})
    check(df, json.loads(Path(sources).read_text(encoding="utf-8")))
    return df if case is None else df[df["case"] == case].reset_index(drop=True)
