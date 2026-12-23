"""Tests for kaze.analysis.hokuriku: a SYNTHETIC archipelago where the truth is
known, and the published figures against the real files."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.analysis import frame, hokuriku


def world(overstate: float = 1.0) -> pd.DataFrame:
    """SYNTHETIC: nine areas share one sky; area 05 is told to switch off 2,000 MWh
    every 5th day, and its file reports `overstate` times that."""
    rng = np.random.default_rng(0)
    dates = pd.date_range("2024-04-01", "2025-03-31")
    sky = rng.uniform(2000, 9000, len(dates))
    rows = []
    for a in [f"{i:02d}" for i in range(1, 10)]:
        cut = np.where((np.arange(len(dates)) % 5 == 0) & (a == "05"), 2000.0, 0.0)
        rows.append(pd.DataFrame({
            "area": a, "date": dates, "month": dates.month, "fy": 2024,
            "solar_mwh": sky + rng.normal(scale=200, size=len(dates)) - cut,
            "solar_curtailed_mwh": cut * overstate, "curtailed_mwh": cut * overstate,
            "material": (cut > 0).astype(float)}))
    return pd.concat(rows, ignore_index=True)


@pytest.mark.parametrize("overstate", [1.0, 1.34])
def test_addback_finds_an_overstated_file(overstate):
    r = hokuriku.addback(world(overstate), "05")
    assert r["beta"] == pytest.approx(1 / overstate, abs=0.05)
    assert r["low"] < 1 / overstate < r["high"]


def test_part_year_and_split_year_by_hand():
    pub = {"fiscal_year": [{"areas": ["05"], "fiscal_year": 2024, "curtailed": "1億kWh"}],
           "part_year": [{"area": "05", "from": "2024-04", "to": "2024-07", "curtailed": "5,000万kWh"}],
           "two_bases": {"全設備": "100万kWh", "制御対象設備計": "120万kWh"}}
    m = world()
    early = m[(m["area"] == "05") & m["month"].between(4, 7)]["curtailed_mwh"].sum() / 1000
    r = hokuriku.part_year(m, pub)[0]
    assert r["ours_gwh"] == pytest.approx(early) and r["agrees"] is True      # 25 days x 2 GWh = 50 GWh
    s = hokuriku.split_year(m, pub)
    assert s["gap_early"] == pytest.approx(early - 50)
    assert s["late_published"] == pytest.approx(50) and s["early_other_basis"] == pytest.approx(60)


def test_days_by_hand():
    m = world()
    n = m[(m["area"] == "05") & (m["material"] == 1)].groupby(m["date"].dt.strftime("%Y-%m")).size()
    months = {f"2024-{k:02d}": int(n[f"2024-{k:02d}"]) for k in range(4, 13)}
    pub = {"days": [{"area": "05", "fiscal_year": 2024, "by_month": months | {"2024-04": 0}},
                    {"area": "09", "fiscal_year": 2024, "by_month": months}]}
    r = hokuriku.days(m, pub)
    assert len(r) == 1 and r[0]["months_equal"] == 8


@pytest.fixture(scope="module")
def real() -> pd.DataFrame:
    return frame.midday(frame.slots("2026-04-01", ["02", "05", "06", "08", "09"]), day_off=False)


def test_real_days_match_occto_in_both_years(real):
    assert [(d["ours"], d["published"], d["months_equal"]) for d in hokuriku.days(real, hokuriku.published())] \
        == [(22, 22, 12), (5, 5, 12)]


def test_real_tohoku_agrees_and_hokuriku_does_not(real):
    r = {(p["area"], p["from"]): p for p in hokuriku.part_year(real, hokuriku.published())}
    assert r["02", "2024-04"]["agrees"] and r["09", "2024-04"]["agrees"]
    assert not r["05", "2024-04"]["agrees"]
    # the ratio written into the module is this one
    assert 1 / r["05", "2024-04"]["ratio"] == pytest.approx(hokuriku.PUBLISHED_RATIO, abs=1e-3)


def test_published_part_year_figures_have_sources():
    pub = hokuriku.published()
    for p in pub["part_year"]:
        assert p["source"] in pub["sources"] and hokuriku.gwh(p["curtailed"]) > 0
    assert pub["two_bases"]["source"] in pub["sources"] and pub["fiscal_year_rates"]["source"] in pub["sources"]
