"""Tests for kaze.physics.slots (day 21): the physics baseline on 30-minute slots.

Every grid, forecast and clear-sky value here is SYNTHETIC: hand-made to test the
alignment and the scoring, not observed."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from kaze import align
from kaze.physics import slots as ps

JST = "Asia/Tokyo"


def ts(s):
    return pd.Timestamp(s, tz=JST)


def day_starts(day="2025-06-01"):
    return pd.date_range(day, periods=48, freq="30min", tz=JST)


def bell(n=48):
    """A made-up clear-sky shape: 0 at night, a hump from 05:00 to 19:00."""
    t = np.arange(n) / 2.0                               # hours
    return np.clip(np.sin((t - 5.0) / 14.0 * np.pi), 0, None) * 900.0


def grid(day="2025-06-01", solar=None, curtailed=None, area="09"):
    starts = day_starts(day)
    solar = bell() * 5.0 if solar is None else np.asarray(solar, dtype=float)
    curt = np.zeros(48) if curtailed is None else np.asarray(curtailed, dtype=float)
    return pd.DataFrame({"start": starts, "area": area, "solar_mw": solar, "solar_curtailed_mw": curt})


def shape(day="2025-06-01", area="09"):
    return pd.DataFrame({"start": day_starts(day), "area": area, "cs_ghi_wm2": bell()})


def hourly_from_slots(values, day="2025-06-01", area="09"):
    """The hourly forecast that a slot series averages to (label = end of the hour)."""
    s = pd.DataFrame({"start": day_starts(day), "area": area, "physics": np.asarray(values, dtype=float)})
    return align.slots_to_hours(s, ["physics"], "area")


def test_grid_slots_add_curtailment_and_keep_the_slot_that_ends_at_midnight():
    g = ps.grid_slots(grid(solar=np.full(48, 100.0), curtailed=np.full(48, 30.0)))
    assert len(g) == 48
    assert (g["actual_mw"] == 130.0).all()
    last = g.iloc[-1]
    assert last["start"] == ts("2025-06-01 23:30") and last["slot"] == 47
    assert last["day"] == dt.date(2025, 6, 1)


def test_grid_slots_refuse_naive_times():
    g = grid()
    g["start"] = g["start"].dt.tz_localize(None)
    with pytest.raises(align.AlignError):
        ps.grid_slots(g)


def test_to_slots_clearsky_recovers_a_forecast_shaped_like_the_clear_sky():
    truth = bell() * 4.0
    out = ps.to_slots(hourly_from_slots(truth), "clearsky", shape())
    np.testing.assert_allclose(out["physics"].to_numpy(), truth, atol=1e-9)


def test_to_slots_step_smears_the_sunrise():
    truth = bell() * 4.0
    out = ps.to_slots(hourly_from_slots(truth), "step", shape()).set_index("start")["physics"]
    # 05:00 is dark in the shape, but the step gives it half of the 05:00–06:00 hour
    assert truth[10] == 0.0
    assert out[ts("2025-06-01 05:00")] > 0.0


def test_to_slots_label_start_gives_each_slot_the_hour_before_it():
    truth = bell() * 4.0
    h = hourly_from_slots(truth)
    right = ps.to_slots(h, "step").set_index("start")["physics"]
    wrong = ps.to_slots(h, "label_start").set_index("start")["physics"]
    assert wrong[ts("2025-06-01 13:00")] == pytest.approx(right[ts("2025-06-01 12:00")])


def test_compare_scores_every_method_on_the_same_complete_days():
    truth = bell() * 4.0
    days = ["2025-06-01", "2025-06-02", "2025-06-03"]
    g = ps.grid_slots(pd.concat([grid(d, solar=truth) for d in days]))
    h = pd.concat([hourly_from_slots(truth, d) for d in days])
    sh = pd.concat([shape(d) for d in days])
    c = ps.compare(h, g, sh)
    # centre needs the hour after a day's last hour, label_start the hour before its first:
    # the first and the last day each miss one, so only the middle day is scored, for every method
    assert set(c["day"]) == {dt.date(2025, 6, 2)}
    assert len(c) == 48
    assert not c[ps.METHODS].isna().any().any()


def test_compare_on_a_perfect_clear_sky_forecast_clearsky_wins():
    truth = bell() * 4.0
    days = [f"2025-06-0{d}" for d in range(1, 6)]
    g = ps.grid_slots(pd.concat([grid(d, solar=truth) for d in days]))
    h = pd.concat([hourly_from_slots(truth, d) for d in days])
    sh = pd.concat([shape(d) for d in days])
    c = ps.compare(h, g, sh)
    assert len(c) > 0
    err = {m: (c[m] - c["actual_mw"]).abs().sum() / c["actual_mw"].sum() for m in ps.METHODS}
    assert err["clearsky"] == pytest.approx(0.0, abs=1e-12)
    assert err["clearsky"] < err["step"] < err["label_start"]
    assert err["centre"] < err["label_start"]


def test_common_slots_drops_a_day_missing_one_slot():
    df = pd.DataFrame({"area": "09", "day": [dt.date(2025, 6, 1)] * 48 + [dt.date(2025, 6, 2)] * 48,
                       "actual_mw": 1.0, "a": 1.0})
    df.loc[60, "a"] = np.nan
    out = ps.common_slots(df, ["a"])
    assert set(out["day"]) == {dt.date(2025, 6, 1)}


def test_sunrise_share_follows_the_shape_for_clearsky_and_is_half_for_step():
    truth = bell() * 4.0
    days = [f"2025-06-0{d}" for d in range(1, 4)]
    g = ps.grid_slots(pd.concat([grid(d, solar=truth) for d in days]))
    h = pd.concat([hourly_from_slots(truth, d) for d in days])
    sh = pd.concat([shape(d) for d in days])
    s = ps.sunrise(h, g, sh)
    assert s["step"]["first_share"] == pytest.approx(0.5)
    assert s["clearsky"]["first_share"] == pytest.approx(s["actual"]["first_share"])
    assert s["actual"]["first_share"] < 0.5


def test_render_shows_every_method_and_the_checks():
    r = {m: {"nmae": 0.2, "bias": 0.0} for m in ps.METHODS}
    row = {"days": 2, "slots": 96, "hourly_nmae": 0.19, **r}
    row = {**row, "first": "2025-06-01", "last": "2025-06-02"}
    t = {"methods": ps.METHODS, "default": "clearsky",
         "weather": {"day-ahead": {"09": row, "all": row}, "observed": {"09": row, "all": row}},
         "sunrise": {m: {"hours": 2, "first_share": 0.3} for m in ["actual", *ps.SUNRISE_METHODS]},
         "checks": {"grid_slots": 96, "grid_hours": 48, "round_trip_hours": 48, "round_trip_only_one_side": 0,
                    "round_trip_max_abs_mw": 0.0, "slots_ending_0000": 2, "slots_ending_0000_inside_weather": 2,
                    "slots_ending_0000_inside_with_weather": 2, "month_end_inside_weather": 0,
                    "month_end_inside_with_weather": 0, "slots_ending_0000_after_weather": 0,
                    "slots_ending_0000_before_weather": 0, "gaps": [],
                    "newest_weather_label": "2025-06-03 00:00:00+09:00", "shape_slots": 96}}
    text = ps.render(t)
    for word in ["clear-sky split", "step", "centre", "label = start", "end at 0:00", "Kyushu", "SLOTS.md"]:
        assert word in text


def test_area_shape_has_48_slots_per_day_on_the_half_hour():
    from kaze.weather import points as wp
    from kaze.weather import index as wi
    pts = [p for p in wp.load_points() if p.area == "09"]
    w = wi.equal_weights(pts)
    where = {(p.area, p.id): (p.lat, p.lon, 0.0) for p in pts}
    days = pd.DataFrame({"area": "09", "day": [dt.date(2025, 6, 1), dt.date(2025, 12, 31)]})
    s = ps.area_shape(days, w, where, step=pd.Timedelta("15min"))
    assert len(s) == 96
    assert s["start"].iloc[0] == ts("2025-06-01 00:00")
    assert s["start"].iloc[-1] == ts("2025-12-31 23:30")
    assert set(align.slot_day(s["start"])) == {dt.date(2025, 6, 1), dt.date(2025, 12, 31)}
    noon = s[s["start"] == ts("2025-06-01 12:00")]["cs_ghi_wm2"].iloc[0]
    assert noon > 500 and s[s["start"] == ts("2025-06-01 00:00")]["cs_ghi_wm2"].iloc[0] == 0.0


def test_checks_find_the_month_end_hour_in_the_next_months_weather():
    # grid: 30 Jun and 1 Jul; weather: June's file (labels 1 Jun 00:00 … 30 Jun 23:00) and July's first hours
    g = pd.concat([grid("2025-06-30"), grid("2025-07-01")])
    slots = ps.grid_slots(g)
    hours = align.slots_to_hours(slots, ["actual_mw"], "area")
    june = pd.date_range("2025-06-30 00:00", "2025-06-30 23:00", freq="h", tz=JST)
    july = pd.date_range("2025-07-01 00:00", "2025-07-01 12:00", freq="h", tz=JST)
    obs = pd.DataFrame({"area": "09", "point": "p1", "time": june.append(july), "ghi_wm2": 0.0})
    c = ps.checks(g, hours, slots, obs, shape())
    assert c["round_trip_hours"] == 48 and c["round_trip_only_one_side"] == 0
    assert c["round_trip_max_abs_mw"] == 0.0
    assert c["slots_ending_0000"] == 2
    # 30 Jun 23:30 → label 1 Jul 00:00, in July's file: found
    assert c["month_end_inside_weather"] == 1 and c["month_end_inside_with_weather"] == 1
    # 1 Jul 23:30 → label 2 Jul 00:00, newer than the weather
    assert c["slots_ending_0000_after_weather"] == 1
    assert c["gaps"] == []
