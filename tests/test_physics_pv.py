"""Tests for kaze.physics.pv (day 20): the PV model, on hand-made cases.

Every weather value here is SYNTHETIC: made up to test the arithmetic, not observed."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from kaze.physics import pv
from kaze.weather import index as wi

JST = "Asia/Tokyo"
WHERE = {("09", "p1"): (33.5, 130.5, 8.0), ("09", "p2"): (31.6, 130.6, 5.0)}


def _w(rows):
    df = pd.DataFrame([{"area": a, "point": p, "prefecture": p, "capacity_kw": kw, "split": False,
                        "basis": "test", "as_of": "2026-11-30"} for a, p, kw in rows])
    df["weight"] = df["capacity_kw"] / df.groupby("area")["capacity_kw"].transform("sum")
    return df[wi.WEIGHT_COLUMNS]


# --- plane of array -----------------------------------------------------------------

def test_flat_panel_gets_the_horizontal_sunshine():
    # consistent inputs: ghi = dni·cos(zenith) + dhi, so a flat panel sees ghi
    elev, dni, dhi = 40.0, 700.0, 120.0
    ghi = dni * math.sin(math.radians(elev)) + dhi
    got = pv.poa([ghi], [dni], [dhi], [elev], [180.0], tilt_deg=0.0)
    assert got[0] == pytest.approx(ghi, rel=1e-9)


def test_tilted_panel_by_hand():
    # sun due south at 30°, panel tilted 30° south: angle of incidence = 90 − 30 − 30 = 30°
    elev, dni, dhi, ghi, tilt, alb = 30.0, 800.0, 100.0, 500.0, 30.0, 0.2
    c = math.cos(math.radians(tilt))
    want = dni * math.cos(math.radians(30.0)) + dhi * (1 + c) / 2 + ghi * alb * (1 - c) / 2
    got = pv.poa([ghi], [dni], [dhi], [elev], [180.0], tilt_deg=tilt, albedo=alb)
    assert got[0] == pytest.approx(want, rel=1e-9)


def test_low_winter_sun_gives_a_south_panel_more_than_the_ground():
    elev, dni, dhi = 25.0, 750.0, 80.0
    ghi = dni * math.sin(math.radians(elev)) + dhi
    assert pv.poa([ghi], [dni], [dhi], [elev], [180.0], tilt_deg=20.0)[0] > ghi


def test_sun_below_horizon_at_mid_hour_falls_back_to_ghi():
    got = pv.poa([15.0], [40.0], [12.0], [-2.0], [70.0])
    assert got[0] == 15.0


def test_panel_facing_away_gets_no_beam():
    # sun due north at 20°, panel tilted 60° south: the beam hits its back
    elev, dni, dhi, ghi = 20.0, 600.0, 100.0, 305.0
    got = pv.poa([ghi], [dni], [dhi], [elev], [0.0], tilt_deg=60.0, albedo=0.0)
    assert got[0] == pytest.approx(dhi * (1 + math.cos(math.radians(60))) / 2, rel=1e-9)


def test_poa_refuses_mismatched_shapes():
    with pytest.raises(pv.PVError):
        pv.poa([1.0, 2.0], [1.0], [1.0], [10.0], [180.0])


# --- temperature, DC, inverter --------------------------------------------------------

def test_cell_is_air_temperature_in_the_dark():
    assert pv.cell_temp([0.0], [7.5])[0] == pytest.approx(7.5)


def test_cell_is_warmer_than_air_in_the_sun():
    assert pv.cell_temp([800.0], [20.0])[0] > 40.0


def test_dc_per_kw_by_hand():
    got = pv.dc_per_kw([1000.0, 1000.0, 500.0, 0.0], [25.0, 35.0, 25.0, 25.0], gamma_pdc=-0.004)
    assert got == pytest.approx([1.0, 0.96, 0.5, 0.0])


def test_dc_never_negative():
    assert pv.dc_per_kw([10.0], [400.0], gamma_pdc=-0.004)[0] == 0.0


def test_inverter_limit_caps_at_one():
    assert pv.ac_per_kw([0.9, 0.5, 0.0], [1.35, 1.35, 1.35]) == pytest.approx([1.0, 0.675, 0.0])


@pytest.mark.parametrize("bad", [0.0, -1.0, np.nan])
def test_inverter_limit_refuses_a_bad_ratio(bad):
    with pytest.raises(pv.PVError):
        pv.ac_per_kw([0.5], [bad])


def test_setup_describes_every_assumption():
    text = pv.Setup().describe()
    for key in ("tilt_deg = 20.0", "azimuth_deg = 180.0", "albedo", "wind_ms", "gamma_pdc", "dcac = None"):
        assert key in text


# --- per unit, per point, per area ----------------------------------------------------

def _rows(n=1, **kw):
    base = {"ghi_wm2": 600.0, "dni_wm2": 650.0, "dhi_wm2": 150.0, "temp_c": 20.0, "elev_mid_deg": 45.0,
            "azimuth_mid_deg": 180.0}
    base.update(kw)
    return pd.DataFrame([base] * n)


def test_per_unit_is_missing_where_the_weather_is():
    df = pd.concat([_rows(), _rows(ghi_wm2=np.nan)], ignore_index=True)
    got = pv.per_unit(df)
    assert np.isfinite(got[0]) and np.isnan(got[1])


def test_per_unit_needs_its_columns():
    with pytest.raises(pv.PVError, match="missing"):
        pv.per_unit(_rows().drop(columns=["temp_c"]))


def test_inverter_limit_only_lowers_the_output():
    df = pd.concat([_rows(ghi_wm2=g, dni_wm2=g, dhi_wm2=g / 5) for g in (100.0, 500.0, 1000.0)], ignore_index=True)
    free = pv.per_unit(df)
    capped = pv.per_unit(df, pv.Setup(dcac=1.35))
    assert (capped <= 1.0).all()
    assert capped[0] == pytest.approx(free[0] * 1.35)       # far below the limit: just the ratio
    assert capped[2] == 1.0                                 # a bright hour hits the limit


def _point_frame():
    t = pd.date_range("2025-06-21 01:00", periods=24, freq="h", tz=JST)   # labels = END of each hour
    sun = np.clip(np.sin((np.arange(24) - 5) / 14 * math.pi), 0, None)     # SYNTHETIC daylight shape
    rows = []
    for p in ("p1", "p2"):
        for i, ti in enumerate(t):
            g = 900.0 * sun[i] if 6 <= i <= 18 else 0.0
            rows.append({"time": ti, "area": "09", "point": p, "ghi_wm2": g, "dni_wm2": g * 0.8,
                         "dhi_wm2": g * 0.2, "temp_c": 25.0, "cloud_pct": 10.0})
    return pd.DataFrame(rows)


def test_point_output_is_zero_at_night_and_positive_at_noon():
    out = pv.point_output(_point_frame(), where=WHERE)
    p1 = out[out["point"] == "p1"].set_index("time")["pv_pu"]
    assert p1.iloc[0] == 0.0                     # the hour ending 01:00
    assert p1.loc[pd.Timestamp("2025-06-21 13:00", tz=JST)] > 0.5
    assert set(out.columns) >= {"time", "area", "point", "ghi_wm2", "pv_pu"}
    assert "elev_mid_deg" not in out.columns


def test_point_output_fills_and_reuses_the_geometry_cache():
    geo: dict = {}
    a = pv.point_output(_point_frame(), where=WHERE, geo=geo)
    assert set(geo) == {("09", "p1"), ("09", "p2")}
    b = pv.point_output(_point_frame(), geo=geo)             # no `where` needed: all from the cache
    pd.testing.assert_frame_equal(a, b)


def test_geometry_is_the_middle_of_the_hour_before_the_label():
    t = pd.DatetimeIndex([pd.Timestamp("2025-06-21 12:30", tz=JST)])
    g = pv.geometry(t, WHERE, "09", "p1")
    from kaze.physics import clearsky as cs
    want = cs.position(t - pd.Timedelta("30min"), *WHERE[("09", "p1")])["apparent_elevation"].iloc[0]
    assert g["elev_mid_deg"].iloc[0] == pytest.approx(want)


def test_area_output_weights_the_points():
    t = pd.Timestamp("2025-06-21 13:00", tz=JST)
    pts = pd.DataFrame([{"time": t, "area": "09", "point": "p1", "pv_pu": 0.8, "ghi_wm2": 800.0},
                        {"time": t, "area": "09", "point": "p2", "pv_pu": 0.4, "ghi_wm2": 400.0}])
    out = pv.area_output(pts, _w([("09", "p1", 300.0), ("09", "p2", 100.0)]))
    assert out["pv_pu"].iloc[0] == pytest.approx(0.7)
    assert out["ghi_wm2"].iloc[0] == pytest.approx(700.0)


def test_area_output_is_missing_when_a_point_is():
    t = pd.Timestamp("2025-06-21 13:00", tz=JST)
    pts = pd.DataFrame([{"time": t, "area": "09", "point": "p1", "pv_pu": 0.8, "ghi_wm2": 800.0},
                        {"time": t, "area": "09", "point": "p2", "pv_pu": np.nan, "ghi_wm2": 400.0}])
    out = pv.area_output(pts, _w([("09", "p1", 300.0), ("09", "p2", 100.0)]), columns=["pv_pu"])
    assert np.isnan(out["pv_pu"].iloc[0])


def test_area_output_refuses_both_leads_at_once():
    t = pd.Timestamp("2025-06-21 13:00", tz=JST)
    pts = pd.DataFrame([{"time": t, "area": "09", "point": "p1", "lead_days": lead, "pv_pu": 0.5, "ghi_wm2": 500.0}
                        for lead in (1, 2)])
    with pytest.raises(wi.WeightError, match="twice"):
        pv.area_output(pts, _w([("09", "p1", 1.0)]))
