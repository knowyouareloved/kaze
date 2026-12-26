"""Tests for kaze.physics.baseline and its report (day 20), on hand-made cases.

Every grid and weather value here is SYNTHETIC: made up to test the arithmetic and
the cut-offs, not observed."""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np
import pandas as pd
import pytest

from kaze.physics import baseline as bl
from kaze.physics import baseline_report as br
from kaze.physics import pv
from kaze.weather import forecast as fc
from kaze.weather import index as wi

JST = "Asia/Tokyo"
CFG = {"issue_hour_jst": 18, "publish_lag_hours": 6, "leads": [1, 2]}
D = dt.date


def ts(s):
    return pd.Timestamp(s, tz=JST)


# --- grid hours -----------------------------------------------------------------------

def _slots(day="2025-06-01", solar=None, curtailed=None, area="09"):
    starts = pd.date_range(day, periods=48, freq="30min", tz=JST)
    solar = np.arange(48, dtype=float) if solar is None else np.asarray(solar, dtype=float)
    curt = np.zeros(48) if curtailed is None else np.asarray(curtailed, dtype=float)
    return pd.DataFrame({"start": starts, "area": area, "solar_mw": solar, "solar_curtailed_mw": curt})


def test_grid_hours_label_the_end_of_the_hour():
    h = bl.grid_hours(_slots())
    assert len(h) == 24
    first = h.iloc[0]
    assert first["time"] == ts("2025-06-01 01:00")
    assert first["solar_mw"] == pytest.approx(0.5)          # slots 00:00 (0) and 00:30 (1)
    assert h.iloc[-1]["time"] == ts("2025-06-02 00:00")     # the slot ending at midnight closes the day


def test_grid_hours_add_curtailment_to_get_the_potential():
    h = bl.grid_hours(_slots(solar=np.full(48, 100.0), curtailed=np.full(48, 40.0)))
    assert (h["actual_mw"] == 140.0).all()
    assert (h["curtailed_mw"] == 40.0).all()


def test_grid_hours_drop_an_hour_with_one_slot():
    h = bl.grid_hours(_slots().drop(index=[5]))
    assert len(h) == 23
    assert ts("2025-06-01 03:00") not in set(h["time"])


def test_grid_hours_treat_missing_curtailment_as_zero():
    s = _slots(solar=np.full(48, 10.0))
    s["solar_curtailed_mw"] = np.nan
    assert (bl.grid_hours(s)["actual_mw"] == 10.0).all()


def test_grid_hours_refuse_odd_starts_and_naive_times():
    s = _slots()
    s.loc[3, "start"] = s.loc[3, "start"] + pd.Timedelta("10min")
    with pytest.raises(bl.BaselineError):
        bl.grid_hours(s)
    s = _slots()
    s["start"] = s["start"].dt.tz_localize(None)
    with pytest.raises(bl.BaselineError):
        bl.grid_hours(s)


def test_target_day_puts_midnight_in_the_day_before():
    got = bl.target_day([ts("2025-06-02 00:00"), ts("2025-06-02 01:00"), ts("2025-06-01 15:00")])
    assert list(got) == [D(2025, 6, 1), D(2025, 6, 2), D(2025, 6, 1)]


# --- the day-ahead cut-off ------------------------------------------------------------

def _forecast(days=("2025-06-10", "2025-06-11"), points=("p1",)):
    rows = []
    for p in points:
        for day in days:
            for h in range(1, 25):
                t = ts(day) + pd.Timedelta(hours=h)
                for lead in (1, 2):
                    v = 100.0 * lead + h        # lead 1 and lead 2 are told apart by value
                    rows.append({"time": t, "area": "09", "point": p, "model": "jma_msm", "lead_days": lead,
                                 "ghi_wm2": v, "dni_wm2": v, "dhi_wm2": v, "temp_c": 20.0, "cloud_pct": 50.0,
                                 "available_by": fc.available_by(t, lead, CFG)})
    return pd.DataFrame(rows)


def test_day_ahead_equals_for_day_on_every_day():
    df = _forecast()
    got = bl.day_ahead(df, CFG)
    for day in ("2025-06-10", "2025-06-11"):
        want = fc.for_day(D.fromisoformat(day), df=df, config=CFG)
        part = got[bl.target_day(got["time"]).to_numpy() == D.fromisoformat(day)]
        pd.testing.assert_frame_equal(part[want.columns].reset_index(drop=True), want.reset_index(drop=True))


def test_day_ahead_uses_lead_1_in_the_morning_and_lead_2_in_the_afternoon():
    got = bl.day_ahead(_forecast(), CFG).set_index("time")
    assert got.loc[ts("2025-06-10 12:00"), "lead_days"] == 1     # known 06-09 18:00 = the issue time
    assert got.loc[ts("2025-06-10 13:00"), "lead_days"] == 2


def test_day_ahead_doesnt_see_what_came_after_the_issue():
    df = _forecast()
    before = bl.day_ahead(df, CFG)
    later = df.copy()
    issue = (pd.DatetimeIndex(pd.to_datetime(bl.target_day(later["time"]).to_numpy())).tz_localize(JST)
             - pd.Timedelta(days=1) + pd.Timedelta(hours=18))
    late = (later["available_by"] > issue).to_numpy()
    assert late.any()
    later.loc[late, ["ghi_wm2", "dni_wm2", "dhi_wm2"]] = 9999.0
    after = bl.day_ahead(later, CFG)
    pd.testing.assert_frame_equal(before, after)


def test_day_ahead_keeps_a_gap_instead_of_a_newer_value():
    df = _forecast()
    noon = (df["time"] == ts("2025-06-10 13:00")) & (df["lead_days"] == 2)
    df.loc[noon, "ghi_wm2"] = np.nan
    got = bl.day_ahead(df, CFG)
    assert ts("2025-06-10 13:00") not in set(got["time"])       # lead 1 was too late; nothing else may stand in


# --- what was known when --------------------------------------------------------------

@pytest.mark.parametrize("delay,want", [(0.0, D(2025, 6, 7)), (0.7, D(2025, 6, 7)), (23.7, D(2025, 6, 7)),
                                        (178.5, D(2025, 6, 1)), (1307.8, D(2025, 4, 15))])
def test_last_known_day(delay, want):
    # forecast for 06-10, issued 06-09 18:00: settled up to 06-07 (the D+2 rule); a long delay pulls it back
    assert bl.last_known_day(D(2025, 6, 10), delay, cfg=CFG) == want


def test_last_known_day_by_hand():
    # issue 2025-06-09 18:00 − 178.5 h = 2025-06-02 07:30: the newest day that had ENDED by then is
    # 06-01 (it ended at 06-02 00:00).
    assert bl.last_known_day(D(2025, 6, 10), 178.5, cfg=CFG) == D(2025, 6, 1)


def test_last_known_day_refuses_a_negative_delay():
    with pytest.raises(bl.BaselineError):
        bl.last_known_day(D(2025, 6, 10), -1.0, cfg=CFG)


def test_delays_read_revisions_json(tmp_path):
    p = tmp_path / "revisions.json"
    p.write_text(json.dumps({"areas": {"01": {"delay": {"max_hours": 178.5}}, "02": {"delay": {}}}}))
    assert bl.delays(p) == {"01": 178.5}
    assert bl.delays(tmp_path / "missing.json") == {}


# --- the scale ------------------------------------------------------------------------

def _hours(days, pv_value=0.5, mw_per_pu=1000.0, area="09", start="2025-05-01"):
    """SYNTHETIC hourly table: pv_pu flat in daylight (hours 7–17), actual = mw_per_pu(day) × pv_pu."""
    rows = []
    for i in range(days):
        day = pd.Timestamp(start) + pd.Timedelta(days=i)
        k = mw_per_pu(day.date()) if callable(mw_per_pu) else mw_per_pu
        for h in range(1, 25):
            p = pv_value if 7 <= h <= 17 else 0.0
            rows.append({"time": pd.Timestamp(day, tz=JST) + pd.Timedelta(hours=h), "area": area, "pv_pu": p,
                         "actual_mw": k * p})
    return pd.DataFrame(rows)


def test_scale_recovers_a_constant_capacity():
    h = _hours(40)
    k = bl.scales(bl.daily(h), [D(2025, 6, 5)], cfg=CFG)
    assert k["k"].iloc[0] == pytest.approx(1000.0)
    assert k["window_end"].iloc[0] == D(2025, 6, 2)
    assert k["days_used"].iloc[0] == 28


def test_scale_only_learns_from_known_days():
    # capacity jumps from 1000 to 2000 MW on 06-01: a forecast for 06-03 (window ends 05-31) can't know yet
    h = _hours(45, mw_per_pu=lambda d: 1000.0 if d < D(2025, 6, 1) else 2000.0)
    k = bl.scales(bl.daily(h), [D(2025, 6, 3), D(2025, 6, 4)], cfg=CFG).set_index("day")["k"]
    assert k[D(2025, 6, 3)] == pytest.approx(1000.0)
    assert k[D(2025, 6, 4)] == pytest.approx((27 * 1000 + 2000) / 28)


def test_scale_needs_enough_complete_days():
    h = _hours(12)
    assert bl.scales(bl.daily(h), [D(2025, 5, 16)], cfg=CFG).empty
    h = _hours(30)
    h = h[~((h["time"].dt.hour == 12) & (h["time"].dt.day % 2 == 0))]     # every other day loses an hour
    k = bl.scales(bl.daily(h), [D(2025, 5, 31)], cfg=CFG, min_days=10)
    assert k["days_used"].iloc[0] < 28
    assert k["k"].iloc[0] == pytest.approx(1000.0)


def test_scale_follows_the_area_delay():
    h = _hours(60)
    k = bl.scales(bl.daily(h), [D(2025, 6, 20)], delay={"09": 178.5}, cfg=CFG)
    assert k["window_end"].iloc[0] == D(2025, 6, 11)


def test_scale_refuses_a_silly_window():
    with pytest.raises(bl.BaselineError):
        bl.scales(bl.daily(_hours(5)), [D(2025, 5, 4)], window=7, min_days=8, cfg=CFG)


# --- forecast, naive, score -----------------------------------------------------------

def test_forecast_is_exact_when_the_capacity_doesnt_change():
    h = _hours(40)
    f = bl.forecast(h[["time", "area", "pv_pu"]], h[["time", "area", "actual_mw"]], cfg=CFG)
    assert f["day"].min() == D(2025, 5, 17)          # 05-01 … 05-14 (14 days) known by 05-16 18:00
    assert np.allclose(f["physics"], f["actual_mw"])
    s = bl.score(f, "physics")
    assert s.nmae == pytest.approx(0.0) and s.bias == pytest.approx(0.0)


def test_naive_forecasts_by_hand():
    h = _hours(20, mw_per_pu=lambda d: float(d.day))      # each day's actual is its date × pv
    t = pd.DataFrame({"area": ["09"], "day": [D(2025, 5, 15)]})
    n = bl.naive(h, t, cfg=CFG).set_index("hour")
    # newest known day 05-12: persistence = 12 × 0.5 = 6 at noon; 7-day mean over 05-06 … 05-12 = 9 × 0.5
    assert n.loc[12, "persistence"] == pytest.approx(6.0)
    assert n.loc[12, "mean7"] == pytest.approx(4.5)
    assert n.loc[3, "persistence"] == 0.0


def test_naive_needs_four_days_for_the_mean():
    h = _hours(5)
    n = bl.naive(h, pd.DataFrame({"area": ["09"], "day": [D(2025, 5, 6)]}), cfg=CFG)   # only 05-01 … 05-03 known
    assert n["mean7"].isna().all()


def test_score_by_hand():
    df = pd.DataFrame({"area": "09", "day": [D(2025, 5, 1)] * 2, "p": [1.0, 3.0], "actual_mw": [2.0, 2.0]})
    s = bl.score(df, "p")
    assert (s.days, s.hours) == (1, 2)
    assert s.mae_mw == 1.0 and s.nmae == 0.5 and s.bias == 0.0 and s.daily_nmae == 0.0


def test_score_of_nothing_is_nan():
    s = bl.score(pd.DataFrame({"area": [], "day": [], "p": [], "actual_mw": []}), "p")
    assert s.days == 0 and math.isnan(s.nmae)


def test_common_days_drop_a_day_any_method_misses():
    h = _hours(3)
    h["day"] = bl.target_day(h["time"]).to_numpy()
    h["a"] = 1.0
    h.loc[30, "a"] = np.nan                        # an hour of the second day
    out = bl.common_days(h, ["a"])
    assert sorted(set(out["day"])) == [D(2025, 5, 1), D(2025, 5, 3)]


def test_seasons():
    assert [bl.season(D(2025, m, 1)) for m in (1, 3, 6, 9, 12)] == ["DJF", "MAM", "JJA", "SON", "DJF"]


# --- the report, end to end on SYNTHETIC inputs ---------------------------------------

WHERE = {("09", "p1"): (33.5, 130.5, 8.0), ("09", "p2"): (31.6, 130.6, 5.0)}


def _weights():
    df = pd.DataFrame([{"area": "09", "point": p, "prefecture": p, "capacity_kw": kw, "split": False,
                        "basis": "test", "as_of": "2026-11-30"} for p, kw in (("p1", 300.0), ("p2", 100.0))])
    df["weight"] = df["capacity_kw"] / df["capacity_kw"].sum()
    return df[wi.WEIGHT_COLUMNS]


def _synthetic_world(days=45):
    """Clear-sky-shaped weather for two points; the 'grid' makes 5 GW × the physics, ± a cloudy-day wobble."""
    labels = pd.date_range("2025-05-01 01:00", periods=24 * days, freq="h", tz=JST)
    rng = np.random.default_rng(20)
    cloud = np.repeat(rng.uniform(0.4, 1.0, days), 24)
    obs, fcst = [], []
    for p in ("p1", "p2"):
        hour = (labels - pd.Timedelta("30min")).hour + 0.5
        shape = np.clip(np.sin((hour - 5.0) / 14.0 * math.pi), 0, None)
        g = 950.0 * shape * cloud
        base = pd.DataFrame({"time": labels, "area": "09", "point": p, "ghi_wm2": g, "dni_wm2": 0.7 * g,
                             "dhi_wm2": 0.3 * g, "temp_c": 22.0, "cloud_pct": 100 * (1 - cloud)})
        obs.append(base)
        for lead in (1, 2):
            f = base.copy()
            for c in ("ghi_wm2", "dni_wm2", "dhi_wm2"):
                f[c] = f[c] * (1.05 if lead == 1 else 0.95)
            f["model"], f["lead_days"] = "jma_msm", lead
            f["available_by"] = fc.available_by(f["time"], lead, fc.load_config())
            fcst.append(f)
    obs, fcst = pd.concat(obs, ignore_index=True), pd.concat(fcst, ignore_index=True)
    a = pv.area_output(pv.point_output(obs, where=WHERE), _weights())
    grid = a[["time", "area"]].copy()
    grid["solar_mw"] = 5000.0 * a["pv_pu"].to_numpy()
    grid["curtailed_mw"] = 0.0
    grid["actual_mw"] = grid["solar_mw"]
    return grid, obs, fcst


def test_report_end_to_end_on_synthetic_inputs():
    grid, obs, fcst = _synthetic_world()
    t = br.build_tables(grid, obs, fcst, _weights(), {"09": 0.7}, where=WHERE,
                        variants={"flat": pv.Setup(tilt_deg=0.0)})
    m = t["main"]["09"]
    # the grid IS 5 GW × the physics on observed weather, so that column is exact
    assert m["physics_obs"]["nmae"] == pytest.approx(0.0, abs=1e-9)
    assert m["physics"]["nmae"] > 0                     # the forecast's ±5 % costs something
    assert abs(m["physics"]["bias"]) < 0.05              # … but the scale learns most of it away
    assert t["k"]["09"]["k_gw"] == pytest.approx(5.0, rel=0.05)
    assert m["physics"]["days"] == m["persistence"]["days"] == m["mean7"]["days"]
    text = br.render(t)
    assert "## day-ahead: the first forecast" in text and "| flat |" in text
    assert text == br.render(t)                          # no date of its own: same input, same text
