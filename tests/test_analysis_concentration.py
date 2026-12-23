"""Tests for kaze.analysis.concentration on SYNTHETIC days."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.analysis import concentration as co


def table(ya: np.ndarray, yb: np.ndarray) -> pd.DataFrame:
    dates = pd.date_range("2024-04-01", periods=len(ya))
    off = (dates.day_of_week >= 5).astype(float)
    return pd.concat([pd.DataFrame({"area": a, "date": dates, "material": y.astype(float), "day_off": off})
                      for a, y in (("08", ya), ("09", yb))], ignore_index=True)


def test_days_by_hand():
    x = np.zeros(365)
    x[:4] = [500, 300, 100, 100]
    m = pd.DataFrame({"area": "09", "fy": 2024, "curtailed_mwh": x})
    r = co.days(m, "09", 2024, top=2)
    assert (r["gwh"], r["top_share"], r["days_for_half"], r["days_for_90"], r["largest_day_gwh"]) == (1, 0.8, 1, 3, 0.5)
    assert co.days(m.iloc[:300], "09", 2024) is None                       # not a full year
    assert co.days(m.assign(curtailed_mwh=0.0), "09", 2024) is None


def test_lift_is_one_for_areas_that_only_share_the_season():
    """Both curtail in spring and not in summer, on days picked independently."""
    rng = np.random.default_rng(1)
    chance = np.where(np.arange(720) % 365 < 90, 0.6, 0.02)
    r = co.lift(table(rng.random(720) < chance, rng.random(720) < chance), "08", "09", reps=200)
    assert r["low"] < 1 < r["high"] and r["lift"] == pytest.approx(1, abs=0.15)


def test_lift_sees_areas_that_pick_the_same_days():
    rng = np.random.default_rng(2)
    y = rng.random(720) < 0.25
    r = co.lift(table(y, y), "08", "09", reps=200)
    assert r["low"] > 2 and r["p"] < 1e-6 and r["both"] == r["days_a"]


def test_company_by_hand():
    t = pd.date_range("2026-05-03 10:00", periods=3, freq="30min", tz="Asia/Tokyo")
    cut = {"09": [100, 100, 200], "08": [0, 5, 5], "07": [0, 0, 5], "06": [0, 0, 5], "05": [0, 0, 0], "04": [0, 0, 0]}
    s = pd.concat([pd.DataFrame({"area": a, "start": t, "curtailed": v}) for a, v in cut.items()])
    r = co.company(s, "09")
    assert (r["others"], r["alone"], r["with_any"], r["with_most"]) == (5, 0.25, 0.75, 0.5)
