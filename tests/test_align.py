"""Tests for kaze.align (day 21): hourly weather on 30-minute grid slots, JST throughout.

Every value here is SYNTHETIC: hand-made numbers to test the clocks and the
arithmetic, not observed weather or grid data."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from kaze import align
from kaze.physics import baseline as bl
from kaze.physics import clearsky as cs

JST = "Asia/Tokyo"


def ts(s, tz=JST):
    return pd.Timestamp(s, tz=tz)


def idx(*s, tz=JST):
    return pd.DatetimeIndex([pd.Timestamp(x) for x in s]).tz_localize(tz)


def hourly(labels, ghi, temp=None, area="09", point="p1"):
    labels = pd.DatetimeIndex(labels)
    df = pd.DataFrame({"area": area, "point": point, "time": labels, "ghi_wm2": np.asarray(ghi, dtype=float)})
    if temp is not None:
        df["temp_c"] = np.asarray(temp, dtype=float)
    return df


def at(df, start, col):
    row = df[df["start"] == ts(start)]
    assert len(row) == 1, f"{len(row)} rows for {start}"
    return float(row[col].iloc[0])


# --- the clocks -------------------------------------------------------------------------

def test_a_slot_sits_in_the_hour_that_ends_after_it():
    lab = align.hour_label(idx("2026-06-01 12:00", "2026-06-01 12:30", "2026-06-01 13:00"))
    assert list(lab) == [ts("2026-06-01 13:00"), ts("2026-06-01 13:00"), ts("2026-06-01 14:00")]


def test_the_slot_that_ends_at_midnight_goes_to_the_hour_labelled_0000_next_day():
    lab = align.hour_label(idx("2026-06-01 23:30"))
    assert lab[0] == ts("2026-06-02 00:00")
    assert align.slot_end(idx("2026-06-01 23:30"))[0] == ts("2026-06-02 00:00")


def test_the_slot_that_ends_at_midnight_stays_on_its_own_day():
    s = idx("2026-06-01 23:30")
    assert align.slot_day(s)[0] == dt.date(2026, 6, 1)
    assert align.hour_day(align.hour_label(s))[0] == dt.date(2026, 6, 1)
    assert align.slot_of_day(s)[0] == 47


def test_the_first_slot_of_a_day_is_in_the_hour_labelled_0100():
    s = idx("2026-06-02 00:00")
    assert align.hour_label(s)[0] == ts("2026-06-02 01:00")
    assert align.slot_day(s)[0] == dt.date(2026, 6, 2)
    assert align.slot_of_day(s)[0] == 0


def test_month_and_year_end_the_last_slot_needs_the_next_files_first_hour():
    # 31 Dec 23:30–24:00: its hour is labelled 1 Jan 00:00, which is in January's raw file
    s = idx("2026-12-31 23:30")
    assert align.hour_label(s)[0] == ts("2027-01-01 00:00")
    assert align.hour_day(align.hour_label(s))[0] == dt.date(2026, 12, 31)


def test_slot_and_hour_agree_on_the_day_for_every_slot_of_a_year():
    starts = pd.date_range("2024-01-01", "2025-01-01", freq="30min", tz=JST, inclusive="left")
    assert len(starts) == 366 * 48                       # 2024 is a leap year, JST has no DST
    days_slot = align.slot_day(starts)
    days_hour = align.hour_day(align.hour_label(starts))
    assert (days_slot == days_hour).all()
    # and the same rule as day 20's target_day
    assert (bl.target_day(align.hour_label(starts)).to_numpy() == days_slot).all()


def test_slot_starts_are_the_two_halves_of_the_hour_before_the_label():
    a, b = align.slot_starts(idx("2026-06-02 00:00", "2026-06-01 13:00"))
    assert list(a) == [ts("2026-06-01 23:00"), ts("2026-06-01 12:00")]
    assert list(b) == [ts("2026-06-01 23:30"), ts("2026-06-01 12:30")]
    # and back again
    assert set(align.hour_label(a.append(b))) == {ts("2026-06-02 00:00"), ts("2026-06-01 13:00")}


def test_utc_input_is_converted_to_jst():
    s = idx("2026-06-01 14:30", tz="UTC")                # = 23:30 JST
    assert align.hour_label(s)[0] == ts("2026-06-02 00:00")
    assert align.slot_day(s)[0] == dt.date(2026, 6, 1)   # the JST day, not the UTC one


def test_naive_times_are_refused():
    with pytest.raises(align.AlignError, match="time zone"):
        align.hour_label(pd.DatetimeIndex(["2026-06-01 12:00"]))
    with pytest.raises(align.AlignError, match="time zone"):
        align.mean_to_slots(hourly(pd.DatetimeIndex(["2026-06-01 12:00"]), [1.0]), ["ghi_wm2"], method="step")


def test_off_grid_times_are_refused():
    with pytest.raises(align.AlignError, match="half hour"):
        align.hour_label(idx("2026-06-01 12:15"))
    with pytest.raises(align.AlignError, match="hour"):
        align.slot_starts(idx("2026-06-01 12:30"))
    with pytest.raises(align.AlignError, match="hour"):
        align.mean_to_slots(hourly(idx("2026-06-01 12:30"), [1.0]), ["ghi_wm2"], method="step")


def test_duplicated_hours_are_refused():
    h = hourly(idx("2026-06-01 12:00", "2026-06-01 12:00"), [1.0, 2.0])
    with pytest.raises(align.AlignError, match="share a key"):
        align.mean_to_slots(h, ["ghi_wm2"], method="step")


def test_unknown_method_is_refused():
    with pytest.raises(align.AlignError, match="unknown method"):
        align.mean_to_slots(hourly(idx("2026-06-01 12:00"), [1.0]), ["ghi_wm2"], method="linear")


# --- means: step ------------------------------------------------------------------------

def test_step_gives_both_slots_the_hours_mean():
    out = align.mean_to_slots(hourly(idx("2026-06-01 13:00"), [400.0]), ["ghi_wm2"], method="step")
    assert list(out["start"]) == [ts("2026-06-01 12:00"), ts("2026-06-01 12:30")]
    assert list(out["hour"]) == [ts("2026-06-01 13:00")] * 2
    assert list(out["ghi_wm2"]) == [400.0, 400.0]


def test_step_puts_the_hour_labelled_0000_on_the_last_two_slots_of_the_day_before():
    out = align.mean_to_slots(hourly(idx("2026-07-01 00:00"), [7.0]), ["ghi_wm2"], method="step")
    assert list(out["start"]) == [ts("2026-06-30 23:00"), ts("2026-06-30 23:30")]
    assert set(align.slot_day(out["start"])) == {dt.date(2026, 6, 30)}


def test_keys_keep_points_apart():
    h = pd.concat([hourly(idx("2026-06-01 13:00"), [100.0], point="a"),
                   hourly(idx("2026-06-01 13:00"), [300.0], point="b")])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="step")
    assert out.groupby("point")["ghi_wm2"].first().to_dict() == {"a": 100.0, "b": 300.0}
    assert len(out) == 4


# --- means: clear-sky split -------------------------------------------------------------

def shape(starts, values, area="09", point="p1"):
    return pd.DataFrame({"area": area, "point": point, "start": pd.DatetimeIndex(starts),
                         "cs_ghi_wm2": np.asarray(values, dtype=float)})


def test_clearsky_split_follows_the_clear_sky_and_keeps_the_hour():
    # sunrise hour 05:00–06:00: clear sky 20 W/m² in the first slot, 60 in the second
    h = hourly(idx("2026-06-01 06:00"), [30.0])
    s = shape(idx("2026-06-01 05:00", "2026-06-01 05:30"), [20.0, 60.0])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="clearsky", shape=s)
    assert at(out, "2026-06-01 05:00", "ghi_wm2") == pytest.approx(15.0)    # 30 × 20 / 40
    assert at(out, "2026-06-01 05:30", "ghi_wm2") == pytest.approx(45.0)    # 30 × 60 / 40
    assert out["ghi_wm2"].mean() == pytest.approx(30.0)


def test_clearsky_split_gives_nothing_to_a_dark_first_slot():
    h = hourly(idx("2026-06-01 05:00"), [8.0])
    s = shape(idx("2026-06-01 04:00", "2026-06-01 04:30"), [0.0, 5.0])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="clearsky", shape=s)
    assert list(out["ghi_wm2"]) == [0.0, pytest.approx(16.0)]


def test_clearsky_split_is_even_at_night():
    h = hourly(idx("2026-06-01 02:00"), [0.4])          # a little noise at night stays where it was
    s = shape(idx("2026-06-01 01:00", "2026-06-01 01:30"), [0.0, 0.0])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="clearsky", shape=s)
    assert list(out["ghi_wm2"]) == [0.4, 0.4]


def test_clearsky_split_without_a_shape_for_a_slot_gives_nan_not_a_guess():
    h = hourly(idx("2026-06-01 13:00"), [500.0])
    s = shape(idx("2026-06-01 12:00"), [800.0])          # 12:30 missing
    out = align.mean_to_slots(h, ["ghi_wm2"], method="clearsky", shape=s)
    assert out["ghi_wm2"].isna().all()


def test_clearsky_split_needs_a_shape():
    with pytest.raises(align.AlignError, match="shape"):
        align.mean_to_slots(hourly(idx("2026-06-01 13:00"), [1.0]), ["ghi_wm2"], method="clearsky")


def test_clearsky_split_refuses_negative_shapes():
    s = shape(idx("2026-06-01 12:00", "2026-06-01 12:30"), [-1.0, 5.0])
    with pytest.raises(align.AlignError, match="negative"):
        align.mean_to_slots(hourly(idx("2026-06-01 13:00"), [1.0]), ["ghi_wm2"], method="clearsky", shape=s)


def test_clearsky_split_accepts_the_clearsky_modules_time_column():
    # cs.point_slots() calls the slot start `time`
    s = shape(idx("2026-06-01 12:00", "2026-06-01 12:30"), [1.0, 3.0]).rename(columns={"start": "time"})
    out = align.mean_to_slots(hourly(idx("2026-06-01 13:00"), [2.0]), ["ghi_wm2"], method="clearsky", shape=s)
    assert list(out["ghi_wm2"]) == [pytest.approx(1.0), pytest.approx(3.0)]


def test_clearsky_split_with_the_real_clear_sky_at_sunrise():
    # Fukuoka-ish, 21 June: the sunrise hour's first half gets less than its second
    lat, lon = 33.6, 130.4
    labels = pd.date_range("2026-06-21 01:00", "2026-06-22 00:00", freq="h", tz=JST)
    starts = pd.date_range("2026-06-21 00:00", periods=48, freq="30min", tz=JST)
    sky = cs.slots(starts, lat, lon).rename(columns={"cs_ghi_wm2": "cs"})
    sh = pd.DataFrame({"area": "09", "point": "p1", "start": sky["start"], "cs_ghi_wm2": sky["cs"]})
    hrs = cs.hours_ending(labels, lat, lon)
    h = hourly(labels, hrs["cs_ghi_wm2"].to_numpy())     # a perfectly clear day
    out = align.mean_to_slots(h, ["ghi_wm2"], method="clearsky", shape=sh)
    first_lit = int(np.argmax(sh["cs_ghi_wm2"].to_numpy() > 0))
    start = sh["start"].iloc[first_lit]
    lab = align.hour_label(pd.DatetimeIndex([start]))[0]
    pair = out[out["hour"] == lab]["ghi_wm2"].to_numpy()
    assert pair[0] < pair[1]
    # on a clear day the split gives back the clear sky of each slot itself
    np.testing.assert_allclose(out["ghi_wm2"].to_numpy(), sh["cs_ghi_wm2"].to_numpy(), atol=1e-6)


# --- means: centre interpolation ---------------------------------------------------------

def test_centre_interpolates_between_hour_middles():
    h = hourly(idx("2026-06-01 12:00", "2026-06-01 13:00", "2026-06-01 14:00"), [0.0, 100.0, 200.0])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="centre")
    # hour 13:00's middle is 12:30 (100); slot 12:00's middle is 12:15, between 11:30 (0) and 12:30 (100)
    assert at(out, "2026-06-01 12:00", "ghi_wm2") == pytest.approx(75.0)
    assert at(out, "2026-06-01 12:30", "ghi_wm2") == pytest.approx(125.0)


def test_centre_needs_the_neighbouring_hours():
    out = align.mean_to_slots(hourly(idx("2026-06-01 13:00"), [100.0]), ["ghi_wm2"], method="centre")
    assert out["ghi_wm2"].isna().all()


def test_centre_does_not_keep_the_hour_exactly():
    h = hourly(idx("2026-06-01 12:00", "2026-06-01 13:00", "2026-06-01 14:00"), [0.0, 100.0, 400.0])
    out = align.mean_to_slots(h, ["ghi_wm2"], method="centre")
    pair = out[out["hour"] == ts("2026-06-01 13:00")]["ghi_wm2"]
    assert pair.mean() != pytest.approx(100.0)            # 0.75·100 + 0.125·(0 + 400) = 125


# --- instants ---------------------------------------------------------------------------

def test_instants_are_the_slot_mean_of_a_straight_line_between_labels():
    h = hourly(idx("2026-06-01 12:00", "2026-06-01 13:00"), [0, 0], temp=[20.0, 24.0])
    out = align.instant_to_slots(h, ["temp_c"])
    assert at(out, "2026-06-01 12:00", "temp_c") == pytest.approx(21.0)      # middle 12:15
    assert at(out, "2026-06-01 12:30", "temp_c") == pytest.approx(23.0)      # middle 12:45


def test_instants_need_the_label_before():
    h = hourly(idx("2026-06-01 13:00"), [0], temp=[24.0])
    out = align.instant_to_slots(h, ["temp_c"])
    assert out["temp_c"].isna().all()


def test_instants_across_midnight_and_a_month_end():
    h = hourly(idx("2026-06-30 23:00", "2026-07-01 00:00"), [0, 0], temp=[10.0, 6.0])
    out = align.instant_to_slots(h, ["temp_c"])
    assert at(out, "2026-06-30 23:00", "temp_c") == pytest.approx(9.0)
    assert at(out, "2026-06-30 23:30", "temp_c") == pytest.approx(7.0)       # the slot that ends at 0:00


def test_weather_to_slots_does_means_and_instants_their_own_way():
    labels = idx("2026-06-01 12:00", "2026-06-01 13:00")
    h = hourly(labels, [100.0, 300.0], temp=[20.0, 24.0])
    out = align.weather_to_slots(h, method="step")
    assert at(out, "2026-06-01 12:00", "ghi_wm2") == 300.0                  # the hour ending 13:00
    assert at(out, "2026-06-01 12:00", "temp_c") == pytest.approx(21.0)
    assert "cloud_pct" not in out.columns


def test_reading_the_label_as_the_hours_start_would_shift_the_day_by_an_hour():
    # the mistake this module exists to stop, made on purpose: the peak moves an hour early
    labels = pd.date_range("2026-06-01 01:00", periods=24, freq="h", tz=JST)
    ghi = np.zeros(24)
    ghi[12] = 900.0                                     # label 13:00 = 12:00–13:00
    h = hourly(labels, ghi)
    right = align.mean_to_slots(h, ["ghi_wm2"], method="step")
    wrong = right.assign(start=right["start"] + pd.Timedelta(hours=1))      # label taken as start
    peak_right = right.loc[right["ghi_wm2"].idxmax(), "start"]
    peak_wrong = wrong.loc[wrong["ghi_wm2"].idxmax(), "start"]
    assert peak_right == ts("2026-06-01 12:00")
    assert peak_wrong - peak_right == pd.Timedelta(hours=1)


# --- slots → hours ------------------------------------------------------------------------

def test_slots_to_hours_labels_the_end_and_needs_both_slots():
    starts = pd.date_range("2026-06-01 22:00", periods=4, freq="30min", tz=JST)
    s = pd.DataFrame({"area": "09", "start": starts, "x": [1.0, 3.0, 5.0, np.nan]})
    out = align.slots_to_hours(s, ["x"])
    assert list(out["time"]) == [ts("2026-06-01 23:00")]
    assert list(out["x"]) == [2.0]


def test_round_trip_hours_slots_hours_is_exact_for_step_and_clearsky():
    labels = pd.date_range("2026-06-01 01:00", periods=24, freq="h", tz=JST)
    starts = pd.date_range("2026-06-01 00:00", periods=48, freq="30min", tz=JST)
    rng = np.random.default_rng(21)
    h = hourly(labels, rng.uniform(0, 900, 24))
    s = shape(starts, np.clip(np.sin(np.linspace(-1.2, 4.3, 48)), 0, None) * 900)
    for method in ("step", "clearsky"):
        sl = align.mean_to_slots(h, ["ghi_wm2"], method=method, shape=s)
        back = align.slots_to_hours(sl, ["ghi_wm2"], keys=["area", "point"])
        np.testing.assert_allclose(back["ghi_wm2"].to_numpy(), h["ghi_wm2"].to_numpy(), rtol=1e-12)
        assert list(back["time"]) == list(labels)


def test_slots_to_hours_matches_day_20s_grid_hours():
    starts = pd.date_range("2026-06-01", periods=96, freq="30min", tz=JST)
    rng = np.random.default_rng(20)
    g = pd.DataFrame({"start": starts, "area": "09", "solar_mw": rng.uniform(0, 5000, 96),
                      "solar_curtailed_mw": rng.uniform(0, 500, 96)}).drop(index=[7, 50])
    old = bl.grid_hours(g)
    new = align.slots_to_hours(g.assign(actual_mw=g["solar_mw"] + g["solar_curtailed_mw"]), ["actual_mw"])
    m = old.merge(new, on=["area", "time"], how="outer", suffixes=("_old", "_new"), indicator=True)
    assert (m["_merge"] == "both").all()
    np.testing.assert_allclose(m["actual_mw_old"], m["actual_mw_new"])
