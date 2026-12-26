"""Tests for kaze.physics.clearsky (day 19): against pvlib's own reference examples,
against kaze's first-principles sun (kaze/sun.py), and on hand-made cases.

The reference numbers below are copied from pvlib 0.16.2's test suite
(tests/test_solarposition.py, tests/test_clearsky.py, conftest.py), read from the
sdist on 2026-12-25. The SPA one is the worked example in Reda & Andreas (2004),
NREL/TP-560-34302, which pvlib's tests use. Every weather value in this file is
SYNTHETIC: made up here to test the arithmetic, not observed."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pvlib
import pytest

from kaze import sun
from kaze.physics import clearsky as cs

JST = "Asia/Tokyo"
FUKUOKA = (33.5, 130.5, 8.0)  # the fukuoka point's ERA5 cell (data/weather/raw/observed/manifest.json)


# --- pvlib's reference examples ---------------------------------------------------------

def test_sun_position_matches_the_spa_paper_example():
    # Golden, Colorado, 2003-10-17 12:30:30 MST, 820 mbar, 11 °C, ΔT 67 s (pvlib conftest expected_solpos)
    t = pd.DatetimeIndex(["2003-10-17 12:30:30"]).tz_localize("MST")
    got = cs.position(t, 39.742476, -105.1786, 1830.14, pressure=82000, temperature=11, delta_t=67,
                      atmos_refract=0.5667).iloc[0]
    assert got["elevation"] == pytest.approx(39.872046, abs=1e-6)
    assert got["apparent_zenith"] == pytest.approx(50.111622, abs=1e-6)
    assert got["azimuth"] == pytest.approx(194.340241, abs=1e-6)
    assert got["apparent_elevation"] == pytest.approx(39.888378, abs=1e-6)


TUCSON_TIMES = pd.date_range("2014-06-24", "2014-06-25", freq="3h", tz="America/Phoenix")
# pvlib test_clearsky.py::test_ineichen_series: its inputs (apparent zenith, absolute airmass) and the result
TUCSON_ZENITH = [124.0390863, 113.38779941, 82.85457044, 46.0467599, 10.56413562, 34.86074109, 72.41687122,
                 105.69538659, 124.05614124]
TUCSON_AM = [np.nan, np.nan, 6.97935524, 1.32355476, 0.93527685, 1.12008114, 3.01614096, np.nan, np.nan]
TUCSON_GHI = [0, 0, 65.49426624, 704.6968125, 1044.1230677, 853.02065704, 251.99427693, 0, 0]
TUCSON_DNI = [0, 0, 321.16092181, 888.90147035, 953.24925854, 922.06124712, 655.44925241, 0, 0]


def test_geometry_reproduces_the_inputs_of_pvlibs_ineichen_example():
    # Tucson (32.2, −111, 700 m), refraction at sea-level pressure as in that example
    sp = cs.position(TUCSON_TIMES, 32.2, -111, 700, pressure=101325)
    np.testing.assert_allclose(sp["apparent_zenith"], TUCSON_ZENITH, atol=1e-5)
    am = pvlib.atmosphere.get_absolute_airmass(pvlib.atmosphere.get_relative_airmass(sp["apparent_zenith"]),
                                               pvlib.atmosphere.alt2pres(700))
    np.testing.assert_allclose(am, TUCSON_AM, rtol=1e-6)
    sky = pvlib.clearsky.ineichen(sp["apparent_zenith"], am, 3)
    np.testing.assert_allclose(sky["ghi"], TUCSON_GHI, atol=1e-3)
    np.testing.assert_allclose(sky["dni"], TUCSON_DNI, atol=1e-3)


def test_linke_climatology_matches_pvlibs_example():
    t = pd.date_range("2014-06-24", "2014-06-25", freq="12h", tz="America/Phoenix")
    np.testing.assert_allclose(cs.linke(t, 32.125, -110.875), [3.11803278689, 3.11803278689, 3.13114754098])


def test_instant_is_pvlibs_documented_one_call_path():
    # pvlib's user guide example: Location(32.2, -111, 'US/Arizona', 700, 'Tucson').get_clearsky(times)
    t = pd.date_range("20160101T0600-0700", "20160101T1800-0700", freq="3h")
    ref = pvlib.location.Location(32.2, -111, "US/Arizona", 700, "Tucson").get_clearsky(t)
    got = cs.instant(t, 32.2, -111, 700)
    np.testing.assert_allclose(got[["ghi", "dni", "dhi"]].to_numpy(), ref.to_numpy(), atol=1e-9)
    assert got["ghi"].iloc[0] == 0 and got["ghi"].iloc[-1] == 0 and (got["ghi"].iloc[1:-1] > 0).all()


def test_fixed_turbidity_and_sun_distance_are_used():
    t = pd.DatetimeIndex(["2026-06-21 12:00"]).tz_localize(JST)
    hazy = cs.instant(t, *FUKUOKA, linke_turbidity=6.0)["ghi"].iloc[0]
    clean = cs.instant(t, *FUKUOKA, linke_turbidity=2.0)["ghi"].iloc[0]
    assert clean > hazy
    a = cs.instant(t, *FUKUOKA, dni_extra=1300.0)
    b = cs.instant(t, *FUKUOKA, dni_extra=1400.0)
    assert b["toa"].iloc[0] / a["toa"].iloc[0] == pytest.approx(1400 / 1300)


# --- against kaze's own sun -------------------------------------------------------------

def test_elevation_agrees_with_kazes_first_principles_sun():
    t = pd.date_range("2025-01-01", "2026-01-01", freq="37min", tz=JST, inclusive="left")
    for lat, lon in [(43.06, 141.35), (35.69, 139.69), (31.56, 130.56)]:
        got = cs.position(t, lat, lon)["elevation"].to_numpy()  # no refraction, like kaze.sun
        np.testing.assert_allclose(got, sun.elevation(t, lat, lon), atol=0.02)


# --- intervals --------------------------------------------------------------------------

def day_slots(date="2026-06-21"):
    return pd.date_range(date, periods=48, freq="30min", tz=JST)


def test_slots_have_the_columns_and_one_row_per_slot():
    s = cs.slots(day_slots(), *FUKUOKA)
    assert list(s.columns) == ["start", "end", *cs.COLUMNS]
    assert len(s) == 48 and (s["end"] - s["start"] == cs.SLOT).all()


def test_night_slot_is_dark_and_noon_slot_is_close_to_its_middle():
    s = cs.slots(day_slots(), *FUKUOKA).set_index("start")
    night = s.loc[pd.Timestamp("2026-06-21 01:00", tz=JST)]
    assert night["sun_up"] == 0 and night["cs_ghi_wm2"] == 0 and night["toa_wm2"] == 0
    noon = s.loc[pd.Timestamp("2026-06-21 12:00", tz=JST)]
    mid = cs.instant(pd.DatetimeIndex([pd.Timestamp("2026-06-21 12:15", tz=JST)]), *FUKUOKA).iloc[0]
    assert noon["sun_up"] == 1
    assert noon["cs_ghi_wm2"] == pytest.approx(mid["ghi"], rel=0.002)  # near noon the curve is flat
    assert noon["elev_mid_deg"] == pytest.approx(mid["apparent_elevation"], abs=1e-9)
    assert noon["cs_ghi_wm2"] <= noon["toa_wm2"]


def test_sunrise_slot_is_partly_lit():
    s = cs.slots(day_slots(), *FUKUOKA, step="1min")
    rise = s[(s["sun_up"] > 0) & (s["sun_up"] < 1)]
    morning = rise.iloc[0]  # (in the evening the sun sets right on 19:30 that day, so no partly lit slot)
    assert morning["start"].hour == 5  # fukuoka, midsummer: sunrise a little after 5:00 JST
    # the slot's mean is far below the sun at its end: an instant would be the wrong number
    end = cs.instant(pd.DatetimeIndex([morning["end"]]), *FUKUOKA)["ghi"].iloc[0]
    assert 0 < morning["cs_ghi_wm2"] < end / 2
    assert s.loc[s["sun_up"] > 0, "start"].iloc[-1].hour == 19


def test_an_hour_ending_at_the_label_is_the_mean_of_its_two_slots():
    labels = pd.date_range("2026-03-20 01:00", periods=24, freq="h", tz=JST)
    h = cs.hours_ending(labels, *FUKUOKA)
    s = cs.slots(day_slots("2026-03-20"), *FUKUOKA)
    assert (h["time"] == labels).all() and (h["end"] == labels).all()
    pairs = s[cs.WEIGHTED].to_numpy().reshape(24, 2, -1).mean(axis=1)
    np.testing.assert_allclose(h[cs.WEIGHTED].to_numpy(), pairs, atol=1e-9)
    # the hour labelled 0:00 is 23:00–24:00 of the day before
    first = cs.hours_ending(pd.DatetimeIndex([pd.Timestamp("2026-03-20 00:00", tz=JST)]), *FUKUOKA)
    assert first["start"].iloc[0] == pd.Timestamp("2026-03-19 23:00", tz=JST)


def test_daily_energy_is_the_same_from_slots_and_from_hours():
    s = cs.slots(day_slots("2026-09-01"), *FUKUOKA)
    h = cs.hours_ending(pd.date_range("2026-09-01 01:00", periods=24, freq="h", tz=JST), *FUKUOKA)
    assert (s["cs_ghi_wm2"] * 0.5).sum() == pytest.approx(h["cs_ghi_wm2"].sum(), rel=1e-12)
    assert 4000 < h["cs_ghi_wm2"].sum() < 9000  # Wh/m² on a clear september day: a sane order of magnitude


def test_a_finer_step_changes_the_mean_only_a_little():
    a = cs.slots(day_slots(), *FUKUOKA, step="5min")["cs_ghi_wm2"]
    b = cs.slots(day_slots(), *FUKUOKA, step="1min")["cs_ghi_wm2"]
    assert (a - b).abs().max() < 1.0  # W/m²


def test_works_in_utc_too():
    t = day_slots()
    a = cs.slots(t, *FUKUOKA)
    b = cs.slots(t.tz_convert("UTC"), *FUKUOKA)
    np.testing.assert_allclose(a[cs.COLUMNS].to_numpy(), b[cs.COLUMNS].to_numpy())


@pytest.mark.parametrize("step", ["7min", "0min", "2h"])
def test_step_has_to_divide_the_interval(step):
    with pytest.raises(cs.ClearSkyError, match="doesn't divide"):
        cs.slots(day_slots(), *FUKUOKA, step=step)


def test_naive_times_are_refused():
    with pytest.raises(cs.ClearSkyError, match="timezone"):
        cs.slots(pd.date_range("2026-06-21", periods=2, freq="30min"), *FUKUOKA)


# --- clear-sky index --------------------------------------------------------------------

def test_clearsky_index_on_hand_made_values():
    got = cs.clearsky_index([0, 10, 500, np.nan, 1200], [0, 19.9, 1000, 800, 1000])
    np.testing.assert_array_equal(np.isnan(got), [True, True, False, True, False])
    assert got[2] == 0.5 and got[4] == 1.2  # above 1 is kept, not clipped


def test_clearsky_index_threshold_can_be_moved():
    assert np.isnan(cs.clearsky_index([10], [30], min_clearsky=50))[0]
    assert cs.clearsky_index([10], [30], min_clearsky=5)[0] == pytest.approx(1 / 3)


def test_clearsky_index_refuses_different_shapes():
    with pytest.raises(cs.ClearSkyError, match="shape"):
        cs.clearsky_index([1, 2], [1, 2, 3])


# --- cells and the observed table -------------------------------------------------------

def test_cells_come_from_the_manifest(tmp_path):
    m = {"09/fukuoka/2026-05.json": {"ok": True, "grid": [33.5, 130.5, 8.0]},
         "09/fukuoka/2026-06.json": {"ok": True, "grid": [33.5, 130.5, 8.0]},
         "09/saga/2026-05.json": {"ok": False, "grid": None}}
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(m), encoding="utf-8")
    assert cs.cells(p) == {("09", "fukuoka"): (33.5, 130.5, 8.0)}


def test_a_cell_that_moves_is_an_error(tmp_path):
    m = {"09/fukuoka/2026-05.json": {"ok": True, "grid": [33.5, 130.5, 8.0]},
         "09/fukuoka/2026-06.json": {"ok": True, "grid": [33.75, 130.5, 8.0]}}
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(cs.ClearSkyError, match="changed"):
        cs.cells(p)


def test_every_real_point_has_a_cell():
    from kaze.weather.points import load_points
    where = cs.cells()
    assert {(p.area, p.id) for p in load_points()} <= set(where)


def synthetic_obs():
    # SYNTHETIC: two points, one day, made-up GHI
    t = pd.date_range("2026-04-10 01:00", periods=24, freq="h", tz=JST)
    rows = []
    for point, scale in (("fukuoka", 0.8), ("saga", 0.4)):
        for i, ts in enumerate(t):
            rows.append({"time": ts, "area": "09", "point": point, "ghi_wm2": scale * 900 * max(0, np.sin(
                np.pi * (ts.hour - 6) / 13)), "source_file": "SYNTHETIC"})
    return pd.DataFrame(rows)


WHERE = {("09", "fukuoka"): FUKUOKA, ("09", "saga"): (33.25, 130.25, 12.0)}


def test_add_clearsky_puts_the_hours_clear_sky_on_each_row():
    obs = synthetic_obs()
    out = cs.add_clearsky(obs, WHERE)
    assert len(out) == len(obs) and set(cs.COLUMNS) | {"kt"} <= set(out.columns)
    one = out[out["point"] == "saga"].iloc[12]
    ref = cs.hours_ending(pd.DatetimeIndex([one["time"]]), *WHERE[("09", "saga")]).iloc[0]
    assert one["cs_ghi_wm2"] == pytest.approx(ref["cs_ghi_wm2"])
    day = out[out["kt"].notna()]
    np.testing.assert_allclose(day["kt"], day["ghi_wm2"] / day["cs_ghi_wm2"])
    assert out.loc[out["time"].dt.hour == 2, "kt"].isna().all()


def test_add_clearsky_needs_a_cell_for_every_point():
    with pytest.raises(cs.ClearSkyError, match="no grid cell"):
        cs.add_clearsky(synthetic_obs(), {("09", "fukuoka"): FUKUOKA})


def test_add_clearsky_on_an_empty_table():
    out = cs.add_clearsky(synthetic_obs().iloc[0:0], WHERE)
    assert out.empty and "kt" in out.columns


# --- area slots -------------------------------------------------------------------------

def test_area_slots_are_the_weighted_mean_of_the_points():
    from kaze.weather import index as wi
    from kaze.weather.points import load_points
    pts = load_points(area="05")
    w = wi.equal_weights(pts)
    t = day_slots("2026-05-01")[20:28]
    long = cs.point_slots(t, "05")
    got = cs.area_slots(t, "05", w)
    assert list(got["start"]) == list(t) and (got["area"] == "05").all() and (got["points"] == len(pts)).all()
    expect = long.groupby("time")["cs_ghi_wm2"].mean().to_numpy()
    np.testing.assert_allclose(got["cs_ghi_wm2"], expect)
    # unequal weights pull the area towards the heavier point
    w2 = w.copy()
    w2["weight"] = [0.8, 0.1, 0.1]
    got2 = cs.area_slots(t, "05", w2)
    heavy = long[long["point"] == w2["point"].iloc[0]]["cs_ghi_wm2"].to_numpy()
    rest = long[long["point"] != w2["point"].iloc[0]].groupby("time")["cs_ghi_wm2"].mean().to_numpy()
    np.testing.assert_allclose(got2["cs_ghi_wm2"], 0.8 * heavy + 0.2 * rest)


def test_area_without_points_is_an_error():
    with pytest.raises(cs.ClearSkyError, match="no weather points"):
        cs.point_slots(day_slots()[:2], "10")
