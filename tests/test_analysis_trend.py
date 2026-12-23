"""Tests for kaze.analysis.trend on SYNTHETIC years where the change is known."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.analysis import trend


def world(level=(5.0, 5.0, 5.0), room=(2000.0, 2000.0, 2000.0), area: str = "09", seed: int = 0) -> pd.DataFrame:
    """SYNTHETIC: days from 2024-04-01 to 2026-11-30. Potential 100 MWh a day; `level`
    percent of it curtailed (FY2024, 25, 26); residual load around `room` MW."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-04-01", "2026-11-30")
    fy = dates.year - (dates.month < 4)
    i = fy - 2024
    r = np.array(room)[i] + rng.normal(scale=800, size=len(dates))
    return pd.DataFrame({"area": area, "date": dates, "fy": fy, "month": dates.month, "potential_mwh": 100.0,
                         "curtailed_mwh": np.array(level)[i] + rng.normal(scale=0.5, size=len(dates)),
                         "curtailed": np.clip(3000 - r, 0, None), "residual": r + 500, "nuclear": 500.0,
                         "residual_after_nuclear": r, "demand": r + 1500 + rng.normal(size=len(dates)),
                         "potential": 1000 + rng.normal(size=len(dates))})


def test_season_compares_the_same_days():
    r = trend.season(world((2, 3, 6)), "09", reps=200)
    assert r["days"] == 244
    assert r["rate"] == pytest.approx({"2024": 2, "2025": 3, "2026": 6}, abs=0.2)
    c = r["change_2024_2026"]
    assert c["points"] == pytest.approx(4, abs=0.2) and c["low"] < 4 < c["high"]


def test_season_refuses_a_gap():
    m = world()
    with pytest.raises(ValueError, match="day is missing"):
        trend.season(m[m["date"] != "2025-05-05"], "09", reps=5)


def test_tohoku_stops_in_october():
    assert trend.season(world(area="02"), "02", reps=5)["days"] == 214


def test_slope_sees_a_drift_and_not_a_season():
    m = world()
    wave = 3 * np.sin(2 * np.pi * m["date"].dt.day_of_year / 365.25)
    years = (m["date"] - m["date"].iloc[0]).dt.days / 365.25
    flat = trend.slope(m.assign(curtailed_mwh=5 + wave), "09")
    rising = trend.slope(m.assign(curtailed_mwh=m["curtailed_mwh"] + wave + 1.5 * years), "09")
    assert abs(flat["per_year"]) < 0.02
    assert rising["per_year"] == pytest.approx(1.5, abs=0.1) and rising["p"] < 1e-6


def test_slope_given_conditions_disappears_when_the_conditions_explain_it():
    """Curtailment depends only on the room left, and the room shrinks each year."""
    m = world(room=(3500, 3000, 2500))
    m["curtailed_mwh"] = m["curtailed"] / 100
    assert trend.slope(m, "09")["per_year"] > 2
    assert abs(trend.slope(m, "09", conditions=True)["per_year"]) < 0.25


def test_slopes_adjusts_the_p_values_together():
    r = trend.slopes(pd.concat([world(area=a, seed=i) for i, a in enumerate(["01", "05", "09"])]))
    assert all(v["p_holm"] >= v["p"] for v in r.values()) and max(v["p_holm"] for v in r.values()) <= 1


def test_yearly_by_hand():
    r = trend.yearly({"2024": 1.0, "2025": 3.0, "2026": 5.0})
    assert (r["per_year"], r["low"], r["high"]) == pytest.approx((2, 2, 2))     # a perfect line
    r = trend.yearly({"2024": 0.0, "2025": 3.0, "2026": 0.0})
    # residuals -1, 2, -1: se = sqrt(6 / 1 / 2)
    assert r["high"] == pytest.approx(12.706 * 3 ** 0.5, rel=1e-4) and r["per_year"] == 0
    with pytest.raises(ValueError):
        trend.yearly({"2024": 1.0})


def test_explained_separates_less_room_from_a_different_response():
    less_room = trend.explained(world(room=(3500, 3500, 2000)), "09", 2025, 2026, reps=50)
    assert less_room["often"] > 5 * abs(less_room["much"])
    m = world()
    m.loc[m["fy"] == 2026, "curtailed"] += 400
    other = trend.explained(m, "09", 2025, 2026, reps=50)
    assert other["much"] == pytest.approx(400, abs=60) and other["often"] + other["much"] == other["change_mw"]


def test_month_driving():
    m = world().assign(curtailed_mwh=10.0)
    m.loc[(m["fy"] == 2026) & (m["month"] == 5), "curtailed_mwh"] = 110.0
    r = trend.month_driving(m, "09", 2025, 2026)
    assert r["month"] == 5 and r["share"] == pytest.approx(1) and r["gwh"] == pytest.approx(3.1)


def test_kyushu_history_starts_with_the_published_rates():
    r = trend.kyushu_history(world())
    assert list(r["rates"])[:2] == ["2018", "2019"] and list(r["rates"])[-1] == "2025"
    assert r["ups"] + r["downs"] == 7 and r["rates"]["2025"] == pytest.approx(5, abs=0.2)
