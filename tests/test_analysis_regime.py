"""Tests for kaze.analysis.regime: SYNTHETIC days with a known boundary, and
one fact about the real files."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.analysis import frame, regime


def world(n: int = 1000, nuclear_gw_per_gw: float = 1.0) -> pd.DataFrame:
    """SYNTHETIC: a day is curtailed when residual load is below 3 GW plus
    `nuclear_gw_per_gw` times nuclear, give or take a little noise."""
    rng = np.random.default_rng(0)
    d = pd.DataFrame({"date": pd.date_range("2024-04-01", periods=n), "residual": rng.uniform(0, 12000, n),
                      "nuclear": np.repeat(rng.choice([1000.0, 2000, 3000], n // 50), 50),
                      "firm": rng.uniform(1000, 2000, n), "demand": 10000.0})
    d["day_off"] = (d["date"].dt.day_of_week >= 5).astype(float)
    edge = 3000 + nuclear_gw_per_gw * d["nuclear"] + rng.logistic(scale=250, size=n)
    d["material"] = (d["residual"] < edge).astype(float)
    return d


def test_boundary_finds_the_threshold_and_its_width():
    r = regime.boundary(world(nuclear_gw_per_gw=0), reps=60)
    assert r["threshold_gw"] == pytest.approx(3, abs=0.2) and r["low"] < 3 < r["high"]
    assert r["width_gw"] == pytest.approx(4.394 * 0.25, rel=0.3)        # logistic: 10% to 90% = 4.39 scales
    assert r["auc"] > 0.98 and r["share_of_demand"] == pytest.approx(r["threshold_gw"] / 10)


@pytest.mark.parametrize("ratio", [0.0, 1.0])
def test_exchange_recovers_how_much_room_a_gw_of_nuclear_takes(ratio):
    r = regime.exchange(world(2000, ratio), reps=60)
    assert r["nuclear"] == pytest.approx(ratio, abs=0.2)
    assert r["nuclear_low"] < ratio < r["nuclear_high"]
    assert abs(r["day_off"]) < 0.3
    assert (r["nuclear_min_mw"], r["nuclear_max_mw"]) == (1000, 3000) and r["nuclear_changes"] > 5


def test_by_day_type():
    d = pd.DataFrame({"day_off": [0.0, 0, 1, 1], "material": [0.0, 1, 1, 1], "demand": [100.0, 100, 80, 80]})
    r = regime.by_day_type(d)
    assert (r["working"], r["off"]) == (0.5, 1.0) and r["demand_drop"] == pytest.approx(0.2)


def test_responses_by_hand():
    n = 1000
    s = pd.DataFrame({"hour": 12, "curtailed": 0.0, "demand": 1000.0, "potential": 500.0, "nuclear": 100.0,
                      "firm": 50.0, "thermal": 400.0, "storing": 0.0, "export": 0.0}, index=range(n))
    s.loc[:99, ["storing", "export"]] = [200.0, 300.0]                       # the best ever seen
    # two curtailed half hours: 100 MW with 50 MW of pumping left, 300 MW with nothing left
    s.loc[900, ["curtailed", "storing", "export", "thermal"]] = [100.0, 150, 300, 40]
    s.loc[901, ["curtailed", "storing", "export", "thermal"]] = [300.0, 200, -10, 80]
    r = regime.responses(s)
    assert r["slots"] == 2 and r["thermal"] == pytest.approx(70)              # weighted 1 : 3
    assert r["store_room"] == pytest.approx(50 / 400)
    assert r["export_room"] == pytest.approx(300 / 400)
    assert r["either_room"] == pytest.approx(350 / 400)
    assert r["importing"] == pytest.approx(0.75)
    assert r["thermal_noon"] == 60 and r["thermal_noon_other"] == 400


def test_study_skips_an_area_that_hardly_curtails():
    m = world(400).assign(area="03", material=0.0)
    m.loc[:4, "material"] = 1.0
    s = pd.DataFrame({"area": "03", "hour": 12, "curtailed": [1.0, 0], "demand": 1.0, "potential": 1.0,
                      "nuclear": 0.0, "firm": 0.0, "thermal": 1.0, "storing": 0.0, "export": 0.0})
    r = regime.study(s, m, reps=5)["03"]
    assert r["curtailed_days"] == 5 and "boundary" not in r and "exchange" not in r


def test_real_kyushu_nuclear_takes_about_its_own_room():
    m = frame.midday(frame.slots("2026-11-01", ["09"]))
    r = regime.exchange(m, reps=100)
    assert r["nuclear_low"] < 1 < r["nuclear_high"] and r["nuclear_low"] > 0
