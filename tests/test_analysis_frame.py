"""Tests for kaze.analysis.frame on SYNTHETIC half hours."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.analysis import frame
from kaze.grid import parse as gp


def tidy(days: int = 2, area: str = "09", start: str = "2026-05-03") -> pd.DataFrame:
    """SYNTHETIC tidy table: flat supply, solar 100 MW from 6:00 to 18:00, 40 MW
    switched off from 10:00 to 14:00."""
    t = pd.date_range(start, periods=48 * days, freq="30min", tz="Asia/Tokyo")
    df = pd.DataFrame({c: 0.0 for c in gp.VALUE_COLUMNS}, index=range(len(t)))
    df["start"], df["area"], df["final"] = t, area, True
    df["date"], df["slot"] = t.date, t.hour * 2 + t.minute // 30
    sun, noon = (t.hour >= 6) & (t.hour < 18), (t.hour >= 10) & (t.hour < 14)
    df["demand_mw"] = 500.0
    df["solar_mw"] = np.where(noon, 60.0, np.where(sun, 100.0, 0.0))
    df["solar_curtailed_mw"] = np.where(noon, 40.0, 0.0)
    df["wind_mw"] = 10.0
    df["nuclear_mw"] = 200.0
    df["pumped_hydro_mw"], df["battery_mw"] = -30.0, 5.0
    df["geothermal_mw"] = np.nan
    return df


def test_derive_adds_back_what_was_switched_off_and_treats_blanks_as_zero():
    s = frame.derive(tidy())
    noon = s[s["hour"] == 12].iloc[0]
    assert (noon["potential"], noon["curtailed"], noon["storing"], noon["firm"]) == (110, 40, 25, 0)


def test_midday_by_hand():
    m = frame.midday(frame.derive(tidy()))
    r = m.iloc[0]
    assert len(m) == 2
    assert r["residual"] == 500 - 110 and r["residual_after_nuclear"] == 190
    assert r["curtailed_mwh"] == 40 * 4 and r["material"] == 1
    assert (r["fy"], r["month"], r["day_off"]) == (2026, 5, 1)          # a sunday


def test_midday_drops_a_day_that_is_not_complete():
    assert len(frame.midday(frame.derive(tidy().iloc[:-3]))) == 1


def test_day_below_the_ledgers_threshold_is_not_material():
    df = tidy(1)
    df["solar_curtailed_mw"] = df["solar_curtailed_mw"] * 0.1             # 16 MWh
    assert frame.midday(frame.derive(df))["material"].tolist() == [0]


def test_real_midday_table_agrees_with_the_ledger():
    """Kyushu FY2024: same curtailed energy and same material days as CURTAILMENT.md."""
    s = frame.slots("2025-04-01", ["09"])
    m = frame.midday(s, day_off=False)
    y = m[m["fy"] == 2024]
    assert len(y) == 365
    assert y["curtailed_mwh"].sum() / 1000 == pytest.approx(751.4, abs=0.05)
    assert y["material"].sum() == 128
