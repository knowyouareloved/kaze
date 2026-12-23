"""Tests for kaze.analysis.nights: SYNTHETIC months, sun times anyone can look
up, and the real Kyushu files."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze import data
from kaze.analysis import nights


def month(first: str, final: bool, night_mw: float = 0.0, dusk_mw: float = 0.0) -> pd.DataFrame:
    """SYNTHETIC month: 100 MW from 7:00 to 17:00, `dusk_mw` at 18:00, `night_mw` at 20:00."""
    t = pd.date_range(first, periods=48 * 28, freq="30min", tz="Asia/Tokyo")
    clock = t.hour + t.minute / 60
    solar = np.where((clock >= 7) & (clock < 17), 100.0, 0.0)
    solar[clock == 18] = dusk_mw
    solar[clock == 20] = night_mw
    rng = np.random.default_rng(0)
    return pd.DataFrame({"start": t, "solar_mw": solar, "solar_curtailed_mw": 0.0, "final": final,
                         "demand_mw": 1000.0, "supply_total_mw": 1000.0 + rng.normal(size=len(t)),
                         "wind_mw": rng.normal(size=len(t)), "battery_mw": rng.normal(size=len(t))})


def test_sun_elevation_against_known_heights():
    noon = pd.DatetimeIndex(["2026-06-21 12:23", "2026-12-22 12:19"], tz="Asia/Tokyo")
    # at true noon the sun stands 90 − latitude ± 23.44 degrees high
    assert nights.sun_elevation(noon) == pytest.approx([80.69, 33.81], abs=0.2)
    equinox = pd.DatetimeIndex(["2026-03-20 18:28"], tz="Asia/Tokyo")     # sunset, near enough due west
    assert abs(nights.sun_elevation(equinox)[0]) < 1


def test_window_and_verdict():
    df = pd.concat([month("2026-10-01", True, dusk_mw=40), month("2026-11-01", False, night_mw=30),
                    month("2026-12-01", True), month("2027-01-01", True, night_mw=5)])
    w = nights.window(df)
    assert w["last"].tolist() == [18.0, 20.0, 16.5, 20.0]
    assert w["outside"].tolist() == [0, 28, 0, 28]
    assert nights.verdict(df) == {"2026-11": "pending", "2026-12": "confirmed", "2027-01": "refuted"}


def test_dark_output_only_counts_dark_half_hours_inside_the_window():
    d = nights.dark_output(month("2026-11-01", True, night_mw=30, dusk_mw=40))
    assert d["mean_mw"].tolist() == [40] and d["slots"].tolist() == [28]
    # in july it is still light at 18:00, and no half hour of the window is dark
    assert nights.dark_output(month("2026-07-01", True, dusk_mw=40)).empty


def test_rivals_counts():
    r = nights.rivals(month("2026-11-01", False, night_mw=30))
    assert (r["nonzero"], r["positive"], r["negative"], r["max_mw"]) == (28, 28, 0, 30)
    assert r["evening_share"] == 1


def test_noon_moves_when_the_clock_slips():
    df = month("2026-11-01", True)
    late = df.assign(start=df["start"] + pd.Timedelta(minutes=30))
    assert nights.noon(late).iloc[0] - nights.noon(df).iloc[0] == pytest.approx(0.5)


def test_chubu_by_hand():
    old = month("2026-11-01", False).assign(other_mw=50.0)
    new = old.assign(solar_mw=old["solar_mw"], other_mw=old["other_mw"])
    at = new["start"].dt.hour.eq(18) & new["start"].dt.minute.eq(0)
    new.loc[at, ["solar_mw", "other_mw"]] = [12.0, 38.0]
    r = nights.chubu(old, new)
    assert (r["old_nonzero"], r["new_nonzero"], r["nights"], r["max_mw"]) == (0, 28, 28, 12)
    assert r["all_from_other"] is True
    new.loc[at, "other_mw"] = 40.0
    assert nights.chubu(old, new)["all_from_other"] is False
    assert nights.chubu(old, old)["all_from_other"] is False


def test_real_final_months_have_no_solar_outside_the_window():
    df = data.load("09", None, "2026-11-01")
    w = nights.window(df)
    assert w["final"].all() and len(w) == 32
    assert (w["outside"] == 0).all()
