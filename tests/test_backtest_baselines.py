"""The three baselines in the backtest harness (day 26), on toy tables where the answer is known by hand.

Every table here is SYNTHETIC, made up in this file (or by test_features.py's
SYNTHETIC store): 48 slots a day, y = the day number + slot, phys_pu = a
made-up daily curve. No real data.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from kaze.backtest import baselines as bb
from kaze.backtest import leak_check, run

D0 = dt.date(2025, 1, 1)
T = bb.TARGET


def curve(slot: int) -> float:
    """SYNTHETIC per-kW output: 0 at night, a triangle between slots 12 and 36."""
    return max(0.0, 1.0 - abs(slot - 24) / 12.0)


def toy(n_days: int = 60, areas=("09",), lag=3, y=None, phys=None, drop=()) -> pd.DataFrame:
    """SYNTHETIC: area × day × 48 slots, target = y(i, slot, area), phys_pu = phys(i, slot, area).
    `drop` = (area, i, slot)s whose target is missing."""
    y = y or (lambda i, s, a: float(i + s))
    rows = []
    for a in areas:
        for i in range(n_days):
            d = D0 + dt.timedelta(days=i)
            lg = lag[a] if isinstance(lag, dict) else lag
            for s in range(48):
                r = {"area": a, "date": d, "slot": s, "known_through": d - dt.timedelta(days=lg),
                     T: np.nan if (a, i, s) in drop else y(i, s, a), "target_solar_mw": -1.0}
                if phys is not None:
                    r[bb.PHYS] = phys(i, s, a)
                rows.append(r)
    return pd.DataFrame(rows)


def err(res) -> pd.Series:
    p = res.predictions.dropna(subset=["pred", "actual"])
    return (p["pred"] - p["actual"]).round(9)


# ------------------------------------------------------------------ persistence and the 7-day average

def test_persistence_on_slots_is_off_by_exactly_the_lag():
    r = run(toy(), bb.Persistence, target=T, per_group=True, first=D0 + dt.timedelta(days=10))
    assert set(err(r)) == {-3.0}                           # y(i − 3, s) − y(i, s)


def test_each_area_keeps_its_own_lag():
    r = run(toy(areas=("09", "02"), lag={"09": 3, "02": 56}, n_days=80), bb.Persistence, target=T,
            per_group=True, first=D0 + dt.timedelta(days=60))
    p = r.predictions
    assert set((p[p["area"] == "09"]["pred"] - p[p["area"] == "09"]["actual"]).round(9)) == {-3.0}
    assert set((p[p["area"] == "02"]["pred"] - p[p["area"] == "02"]["actual"]).round(9)) == {-56.0}


def test_seven_day_mean_on_a_trend_is_off_by_lag_plus_three():
    r = run(toy(), lambda: bb.SlotMean(7), target=T, per_group=True, window_days=7,
            first=D0 + dt.timedelta(days=12))
    assert set(err(r)) == {-6.0}                           # mean of i−3 … i−9 is i − 6


def test_a_longer_window_changes_nothing_for_the_seven_day_mean():
    a = run(toy(), lambda: bb.SlotMean(7), target=T, per_group=True, window_days=7, first=D0 + dt.timedelta(days=12))
    b = run(toy(), lambda: bb.SlotMean(7), target=T, per_group=True, first=D0 + dt.timedelta(days=12))
    assert np.array_equal(a.predictions["pred"].to_numpy(), b.predictions["pred"].to_numpy(), equal_nan=True)


def test_seven_day_mean_skips_days_without_a_value_and_fills_nothing():
    # slot 5 is missing on day i = 17 and 18; for target day 21 (cut-off 18) the window is 12 … 18
    drop = {("09", 17, 5), ("09", 18, 5)}
    r = run(toy(drop=drop), lambda: bb.SlotMean(7), target=T, per_group=True, first=D0 + dt.timedelta(days=21),
            last=D0 + dt.timedelta(days=21))
    p = r.predictions.set_index("slot")["pred"]
    assert p[5] == pytest.approx(np.mean([12, 13, 14, 15, 16]) + 5)
    assert p[6] == pytest.approx(np.mean(range(12, 19)) + 6)
    # persistence on the same day: the newest day has no slot 5, so no forecast, not a guess
    q = run(toy(drop=drop), bb.Persistence, target=T, per_group=True, first=D0 + dt.timedelta(days=21),
            last=D0 + dt.timedelta(days=21)).predictions.set_index("slot")["pred"]
    assert np.isnan(q[5]) and q[6] == 18 + 6


def test_slot_mean_needs_at_least_one_day():
    with pytest.raises(bb.BaselineError):
        bb.SlotMean(0)


# ------------------------------------------------------------------ physics

def test_physics_is_exact_when_the_target_is_a_fixed_multiple_of_phys_pu():
    t = toy(y=lambda i, s, a: 5000.0 * curve(s), phys=lambda i, s, a: curve(s))
    r = run(t, bb.Physics, target=T, per_group=True, window_days=28, first=D0 + dt.timedelta(days=20))
    assert err(r).abs().max() == 0.0


def test_physics_gives_no_forecast_before_fourteen_complete_days():
    t = toy(y=lambda i, s, a: 5000.0 * curve(s), phys=lambda i, s, a: curve(s))
    r = run(t, bb.Physics, target=T, per_group=True, window_days=28, first=D0 + dt.timedelta(days=4))
    p = r.predictions.groupby("date")["pred"].apply(lambda x: x.notna().all())
    # target day i has days 0 … i − 3 known: 14 of them from i = 16 on
    assert not p[D0 + dt.timedelta(days=15)]
    assert p[D0 + dt.timedelta(days=16)]


def test_physics_scale_is_the_ratio_of_sums_over_the_last_28_known_days():
    # the panels grow: k = 4000 up to day 29, 6000 from day 30; phys_pu the same shape every day
    k = lambda i: 4000.0 if i < 30 else 6000.0
    t = toy(n_days=70, y=lambda i, s, a: k(i) * curve(s), phys=lambda i, s, a: curve(s))
    day = D0 + dt.timedelta(days=40)             # cut-off 37: the window is 10 … 37, 20 old days and 8 new
    r = run(t, bb.Physics, target=T, per_group=True, window_days=28, first=day, last=day)
    p = r.predictions
    want = (20 * 4000.0 + 8 * 6000.0) / 28
    assert (p["pred"] / p["slot"].map(curve)).dropna().round(6).unique().tolist() == [round(want, 6)]


def test_physics_leaves_out_a_day_missing_one_slot():
    # day 30 has k = 9000 but misses one slot: it isn't a complete day, so it isn't used
    k = lambda i: 9000.0 if i == 30 else 5000.0
    t = toy(n_days=40, y=lambda i, s, a: k(i) * curve(s), phys=lambda i, s, a: curve(s), drop={("09", 30, 0)})
    day = D0 + dt.timedelta(days=34)
    r = run(t, bb.Physics, target=T, per_group=True, window_days=28, first=day, last=day)
    assert (r.predictions["pred"] / r.predictions["slot"].map(curve)).dropna().round(6).unique().tolist() == [5000.0]


def test_physics_fits_a_scale_per_area():
    t = toy(areas=("09", "03"), y=lambda i, s, a: (2000.0 if a == "09" else 7000.0) * curve(s),
            phys=lambda i, s, a: curve(s))
    r = run(t, bb.Physics, target=T, first=D0 + dt.timedelta(days=30))     # one model for both areas
    assert err(r).abs().max() == pytest.approx(0.0, abs=1e-9)


def test_physics_refuses_a_table_without_phys_pu_and_bad_settings():
    with pytest.raises(bb.BaselineError, match="with_physics"):
        run(toy(), bb.Physics, target=T, per_group=True, first=D0 + dt.timedelta(days=20))
    with pytest.raises(bb.BaselineError):
        bb.Physics(window_days=10, min_days=14)


def test_physics_in_the_harness_equals_day_20s_scale(monkeypatch):
    """The same made-up hours through day 20's `baseline.forecast()` and through the
    harness on slots (each hour on both of its slots): the same forecast."""
    from kaze.physics import baseline as bl
    rng = np.random.default_rng(26)
    days = pd.date_range("2025-03-01", periods=60, freq="D")
    labels = pd.date_range(days[0] + pd.Timedelta(hours=1), periods=24 * len(days), freq="h", tz=bl.JST)
    hr = (labels - pd.Timedelta(hours=1)).hour
    pv = np.clip(np.sin((hr - 6) / 12 * np.pi), 0, None) * rng.uniform(0.3, 1.0, len(labels))
    act = pv * rng.uniform(3000, 6000, len(labels))
    pv_hours = pd.DataFrame({"time": labels, "area": "09", "pv_pu": pv})
    actual = pd.DataFrame({"time": labels, "area": "09", "actual_mw": act})
    want = bl.forecast(pv_hours, actual, delay={"09": 0.0})
    # the same hours on slots: the slot's date and number from its start
    start = labels - pd.Timedelta(hours=1)
    rows = []
    for half in (0, 30):
        st = start + pd.Timedelta(minutes=half)
        rows.append(pd.DataFrame({"area": "09", "date": st.tz_localize(None).date,
                                  "slot": (st.hour * 2 + st.minute // 30).astype(int), bb.PHYS: pv, T: act}))
    t = pd.concat(rows, ignore_index=True)
    kt = {d: bl.last_known_day(d, 0.0) for d in sorted(t["date"].unique())}
    t["known_through"] = t["date"].map(kt)
    r = run(t, bb.Physics, target=T, per_group=True, window_days=28)
    got = r.predictions.dropna(subset=["pred"])
    w = want.assign(date=want["day"]).groupby("date")["physics"].sum() * 2          # 2 slots an hour
    g = got.groupby("date")["pred"].sum()
    both = w.index.intersection(g.index)
    assert len(both) >= 30
    assert np.allclose(g[both].to_numpy(), w[both].to_numpy(), rtol=1e-12)
    assert set(g.index) == set(w.index)                  # the same days have a forecast


# ------------------------------------------------------------------ no peeking

@pytest.mark.parametrize("name", bb.NAMES)
def test_leak_check_passes_every_baseline(name):
    t = toy(y=lambda i, s, a: (1000.0 + 10 * i) * curve(s), phys=lambda i, s, a: curve(s) * (1 + (i % 3) / 10))
    make, window = bb.SETUPS[name]
    leak_check(t, lambda _: make(), D0 + dt.timedelta(days=40), target=T, per_group=True, window_days=window)


def test_predict_never_sees_a_target():
    seen = []

    class Spy(bb.Physics):
        def predict(self, rows):
            seen.append([c for c in rows.columns if c.startswith("target_")])
            return super().predict(rows)

    t = toy(y=lambda i, s, a: 5000.0 * curve(s), phys=lambda i, s, a: curve(s))
    run(t, Spy, target=T, per_group=True, first=D0 + dt.timedelta(days=20), last=D0 + dt.timedelta(days=22))
    assert seen and all(s == [] for s in seen)


# ------------------------------------------------------------------ phys_pu on slots and the join

def test_hourly_to_slots_step_puts_each_hour_on_its_two_slots():
    from kaze.physics import baseline as bl
    labels = pd.DatetimeIndex(["2025-06-01 13:00", "2025-06-02 00:00"]).tz_localize(bl.JST)
    h = pd.DataFrame({"time": labels, "area": "09", "pv_pu": [0.5, 0.0]})
    s = bb.hourly_to_slots(h, weights=None, where=None, method="step")
    got = {(str(r.date), int(r.slot)): r.phys_pu for r in s.itertuples()}
    # 13:00 is the hour 12:00–13:00: slots 24 and 25; 00:00 the next day is 23:00–24:00 of the 1st
    assert got == {("2025-06-01", 24): 0.5, ("2025-06-01", 25): 0.5,
                   ("2025-06-01", 46): 0.0, ("2025-06-01", 47): 0.0}


def test_hourly_to_slots_clearsky_split_averages_back_to_the_hour(monkeypatch):
    from kaze.physics import baseline as bl
    from kaze.physics import slots as ps

    def shape(days, weights, where):                  # SYNTHETIC: slot 24 gets 1 part, slot 25 3 parts
        st = pd.DatetimeIndex(["2025-06-01 12:00", "2025-06-01 12:30"]).tz_localize(bl.JST)
        return pd.DataFrame({"start": st, "area": "09", "cs_ghi_wm2": [100.0, 300.0]})

    monkeypatch.setattr(ps, "area_shape", shape)
    h = pd.DataFrame({"time": pd.DatetimeIndex(["2025-06-01 13:00"]).tz_localize(bl.JST), "area": "09",
                      "pv_pu": [0.8]})
    s = bb.hourly_to_slots(h, weights=None, where=None).set_index("slot")["phys_pu"]
    assert s[24] == pytest.approx(0.4) and s[25] == pytest.approx(1.2)
    assert (s[24] + s[25]) / 2 == pytest.approx(0.8)


def test_with_physics_joins_by_area_date_slot_and_fills_nothing():
    t = toy(n_days=3)
    phys = pd.DataFrame({"area": ["09", "09"], "date": [D0, D0 + dt.timedelta(days=1)], "slot": [24, 24],
                         bb.PHYS: [0.9, 0.7]})
    out = bb.with_physics(t, phys)
    assert len(out) == len(t) and list(out.columns[:-1]) == list(t.columns)
    assert out[bb.PHYS].notna().sum() == 2
    assert out.loc[(out["date"] == D0) & (out["slot"] == 24), bb.PHYS].item() == 0.9
    with pytest.raises(bb.BaselineError, match="already"):
        bb.with_physics(out, phys)
    with pytest.raises(bb.BaselineError, match="two values"):
        bb.with_physics(t, pd.concat([phys, phys]))


# ------------------------------------------------------------------ the same rows for every baseline

def test_compare_keeps_only_area_days_where_every_baseline_has_all_48_slots():
    t = toy(n_days=40, y=lambda i, s, a: 5000.0 * curve(s) + i, phys=lambda i, s, a: curve(s),
            drop={("09", 35, 10)})
    res = bb.run_all(t, first=D0 + dt.timedelta(days=30))
    c = bb.compare(res)
    days = sorted(c["date"].unique())
    # day 35's actual misses a slot; day 38's persistence (cut-off 35) misses the same slot
    assert D0 + dt.timedelta(days=35) not in days and D0 + dt.timedelta(days=38) not in days
    assert len(days) == 8 and len(c) == 8 * 48
    assert c[["actual", *bb.NAMES]].notna().all().all()
    loose = bb.compare(res, complete=False)
    assert len(loose) == 10 * 48


def test_scores_by_area_and_season_on_the_same_rows():
    rows = []
    for d, a, act, p1, p2 in [(dt.date(2025, 1, 5), "09", 100.0, 110.0, 100.0),
                              (dt.date(2025, 7, 5), "09", 200.0, 100.0, 220.0),
                              (dt.date(2025, 7, 5), "03", 50.0, 50.0, 40.0)]:
        rows.append({"area": a, "date": d, "slot": 0, "actual": act, "persistence": p1, "physics": p2})
    c = pd.DataFrame(rows)
    s = bb.scores(c, by=["area", "season"]).set_index(["baseline", "area", "season"])
    assert s.loc[("persistence", "09", "DJF"), "nmae"] == pytest.approx(0.1)
    assert s.loc[("persistence", "09", "JJA"), "nmae"] == pytest.approx(0.5)
    assert s.loc[("physics", "09", "JJA"), "mae"] == pytest.approx(20.0)
    assert s.loc[("physics", "03", "JJA"), "bias"] == pytest.approx(-0.2)
    allr = bb.scores(c).set_index("baseline")
    assert allr.loc["persistence", "nmae"] == pytest.approx((10 + 100 + 0) / 350)
    assert allr.loc["physics", "rows"] == 3
    assert bb.season(dt.date(2025, 12, 1)) == "DJF" and bb.season(dt.date(2025, 10, 1)) == "SON"


def test_run_all_refuses_an_unknown_baseline():
    with pytest.raises(bb.BaselineError, match="unknown"):
        bb.run_all(toy(), ["lightgbm"])


# ------------------------------------------------------------------ on day 22's feature table (SYNTHETIC store)

def test_baselines_on_the_feature_table_equal_its_own_lag_columns(tmp_path):
    """Persistence and the 7-day mean through the harness must equal the table's
    `lag_potential_mw` and `mean7_potential_mw`: both stop at `known_through`.
    From the first target day whose 7 days all lie inside the table (the table
    starts 15 May, Hokkaido's cut-off is 9 days back); before that the table's
    column also sees store days older than the table, which the harness can't."""
    from test_features import build as build_features
    from test_features import grid_frame, write_store

    from kaze.features import pipeline as fp

    store = write_store(tmp_path / "store", [("09", grid_frame()), ("01", grid_frame(area="01"))])
    f = fp.read(build_features(store, tmp_path, start="2025-05-15", end="2025-06-08"))
    res = bb.run_all(f, ["persistence", "mean7"], first="2025-05-31")
    keys = ["area", "date", "slot"]
    for name, col in (("persistence", "lag_potential_mw"), ("mean7", "mean7_potential_mw")):
        p = res[name].predictions.merge(f[[*keys, col]], on=keys)
        have = p.dropna(subset=[col])
        assert len(have) > 0
        assert np.allclose(have["pred"].to_numpy(), have[col].to_numpy(), rtol=0, atol=1e-9), name
        assert p.loc[p[col].isna(), "pred"].isna().all(), name


# ------------------------------------------------------------------ the report, on SYNTHETIC hours

def _synthetic_inputs(n_days: int = 75):
    """SYNTHETIC hours for two areas, the slot table built from them (each hour on both
    of its slots), with `known_through` and the two lag columns worked out by hand."""
    from kaze.physics import baseline as bl
    rng = np.random.default_rng(7)
    days = pd.date_range("2025-03-01", periods=n_days, freq="D")
    hours, rows = [], []
    for a, cap in (("09", 5000.0), ("03", 9000.0)):
        labels = pd.date_range(days[0] + pd.Timedelta(hours=1), periods=24 * n_days, freq="h", tz=bl.JST)
        hr = (labels - pd.Timedelta(hours=1)).hour
        pv = np.clip(np.sin((hr - 6) / 12 * np.pi), 0, None) * rng.uniform(0.3, 1.0, len(labels))
        act = pv * cap * rng.uniform(0.8, 1.2, len(labels))
        hours.append(pd.DataFrame({"time": labels, "area": a, "pv_pu": pv, "actual_mw": act}))
        start = labels - pd.Timedelta(hours=1)
        for half in (0, 30):
            st = start + pd.Timedelta(minutes=half)
            rows.append(pd.DataFrame({"area": a, "date": st.tz_localize(None).date,
                                      "slot": (st.hour * 2 + st.minute // 30).astype(int), T: act}))
    h = pd.concat(hours, ignore_index=True)
    t = pd.concat(rows, ignore_index=True)
    t = t[t["date"] <= days[-1].date()].copy()
    t["known_through"] = t["date"].map({d: bl.last_known_day(d, 0.0) for d in t["date"].unique()})
    by = t.set_index(["area", "date", "slot"])[T]
    def look(a, d, s):
        v = by.get((a, d, s))
        return np.nan if v is None else float(v)
    t["lag_potential_mw"] = [look(a, k, s) for a, k, s in zip(t["area"], t["known_through"], t["slot"])]
    t["mean7_potential_mw"] = [np.nanmean([look(a, k - dt.timedelta(days=j), s) for j in range(7)])
                               if any(np.isfinite(look(a, k - dt.timedelta(days=j), s)) for j in range(7)) else np.nan
                               for a, k, s in zip(t["area"], t["known_through"], t["slot"])]
    phys = bb.hourly_to_slots(h[["time", "area", "pv_pu"]], weights=None, where=None, method="step")
    return t.reset_index(drop=True), h, phys


def test_report_on_synthetic_hours_checks_itself_and_renders():
    import warnings

    from kaze.backtest import report as rp
    t, h, phys = _synthetic_inputs()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # nanmean of an all-NaN window in the fixture
        out = rp.build_tables(t, h, phys, h[["time", "area", "actual_mw"]], {"09": 0.0, "03": 0.0})
    cc, sc = out["checks"]["columns"], out["checks"]["scale"]
    # the fixture's lag columns see nothing older than the table either, so everything must agree
    for name in ("persistence", "mean7"):
        assert cc[name]["both"] > 0 and cc[name]["max_abs_mw"] < 1e-9 and cc[name]["mismatch_rows"] == 0, name
        assert cc[name]["only_harness"] == 0 and cc[name]["only_table"] == 0, name
    assert sc["area_days_both"] > 50 and sc["area_days_apart"] == 0
    assert sc["only_harness"] == 0 and sc["only_day20"] == 0
    # every baseline is scored on the same rows, and physics (the right shape, one scale) wins here
    a = out["all"]["all"]
    assert a["persistence"]["rows"] == a["mean7"]["rows"] == a["physics"]["rows"] == out["scored"]["rows"]
    assert a["physics"]["nmae"] < a["mean7"]["nmae"] < a["persistence"]["nmae"]
    assert set(out["area"]) == {"03", "09"} and set(out["season"]) == {"MAM"}
    md = rp.render(out)
    assert "## by area and season" in md and "| 09 Kyushu | MAM |" in md and "**all nine**" in md
    assert "largest difference 0 MW" in md
    json_ok = __import__("json").dumps(out, default=str)
    assert "area_season" in json_ok


def test_the_report_command_needs_a_path(capsys):
    from kaze.backtest.__main__ import main
    with pytest.raises(SystemExit):
        main([])
