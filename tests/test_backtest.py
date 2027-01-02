"""The backtest harness on toy series where the right answer is known by hand (day 25).

Every table here is SYNTHETIC, made up in this file: y = the day number, a
constant, a weekly cycle, 48 slots a day. No real data.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from kaze.backtest import BacktestError, LeakageError, leak_check, origins, run, score

D0 = dt.date(2025, 1, 1)


def toy(n_days: int = 60, areas=("09",), y=lambda i, a: float(i), slots: int | None = None,
        lag: int | dict | None = None) -> pd.DataFrame:
    """SYNTHETIC: one row per area × day (× slot); i = days since D0."""
    rows = []
    for a in areas:
        for i in range(n_days):
            d = D0 + dt.timedelta(days=i)
            for s in (range(slots) if slots else [None]):
                r = {"area": a, "date": d, "i": i, "target_y": y(i, a) if s is None else y(i, a) + s,
                     "target_other": -1.0}
                if s is not None:
                    r["slot"] = s
                if lag is not None:
                    r["known_through"] = d - dt.timedelta(days=lag[a] if isinstance(lag, dict) else lag)
                rows.append(r)
    return pd.DataFrame(rows)


class Last:
    """Persistence: the newest target it was trained on (per slot if there are slots)."""

    def fit(self, train, target):
        last = train[train["date"] == train["date"].max()]
        self.by_slot = last.set_index("slot")[target].to_dict() if "slot" in last else None
        self.value = float(last[target].iloc[-1])
        self.trained_through = train["date"].max()

    def predict(self, rows):
        if self.by_slot is not None:
            return rows["slot"].map(self.by_slot).to_numpy(float)
        return np.full(len(rows), self.value)


class Mean:
    def fit(self, train, target):
        self.m = float(train[target].mean())

    def predict(self, rows):
        return np.full(len(rows), self.m)


class WeekAgo:
    """The target 7 days before the target day: exact on a weekly cycle, if the cut-off allows it."""

    def fit(self, train, target):
        self.y = dict(zip(train["date"], train[target]))

    def predict(self, rows):
        return np.array([self.y.get(d - dt.timedelta(days=7), np.nan) for d in rows["date"]])


# ------------------------------------------------------------------ the right answer, by hand

def test_persistence_on_a_trend_is_off_by_exactly_the_lag():
    t = toy(40, lag=3)
    r = run(t, Last, target="target_y", first=D0 + dt.timedelta(days=10))
    p = r.predictions
    assert len(p) == 30
    assert (p["actual"] - p["pred"] == 3.0).all()            # y = i, forecast = i − 3
    assert (p["cutoff"] == p["date"] - dt.timedelta(days=3)).all()
    s = score(p)
    assert s.loc[0, "mae"] == 3.0 and s.loc[0, "rmse"] == 3.0
    assert s.loc[0, "nmae"] == pytest.approx(3 * 30 / p["actual"].sum())
    assert s.loc[0, "bias"] == pytest.approx(-3 * 30 / p["actual"].sum())


def test_lag_days_gives_the_same_folds_as_the_known_through_column():
    a = run(toy(40, lag=5), Last, target="target_y", first=D0 + dt.timedelta(days=10))
    b = run(toy(40), Last, target="target_y", first=D0 + dt.timedelta(days=10), lag_days=5)
    pd.testing.assert_frame_equal(a.predictions, b.predictions)


def test_a_constant_series_is_forecast_without_error():
    r = run(toy(30, y=lambda i, a: 7.5, lag=2), Mean, target="target_y", first=D0 + dt.timedelta(days=5))
    assert (r.predictions["pred"] == 7.5).all()
    assert score(r.predictions).loc[0, "mae"] == 0.0


def test_expanding_mean_on_a_trend():
    # train days 0 … T−L, mean (T−L)/2, error T − (T−L)/2
    L = 4
    r = run(toy(50, lag=L), Mean, target="target_y", first=D0 + dt.timedelta(days=10))
    p = r.predictions
    T = p["actual"].to_numpy()
    assert np.allclose(p["pred"], (T - L) / 2)
    assert (p["train_days"] == T - L + 1).all()


def test_sliding_window_mean_on_a_trend_is_off_by_lag_plus_half_the_window():
    # window of W days ending at T−L: mean T − L − (W−1)/2
    L, W = 3, 9
    r = run(toy(50, lag=L), Mean, target="target_y", first=D0 + dt.timedelta(days=20), window_days=W)
    p = r.predictions
    assert np.allclose(p["actual"] - p["pred"], L + (W - 1) / 2)
    assert (p["train_days"] == W).all()


def test_last_week_is_exact_on_a_weekly_cycle_when_the_lag_allows_it():
    week = lambda i, a: float([5, 9, 9, 8, 7, 2, 1][i % 7])
    ok = run(toy(60, y=week, lag=7), WeekAgo, target="target_y", first=D0 + dt.timedelta(days=14))
    assert score(ok.predictions).loc[0, "mae"] == 0.0
    # with a lag of 8 the day a week ago isn't known yet: no forecast, never a peek
    late = run(toy(60, y=week, lag=8), WeekAgo, target="target_y", first=D0 + dt.timedelta(days=14))
    assert late.predictions["pred"].isna().all()
    assert score(late.predictions).empty


def test_slots_are_forecast_slot_by_slot():
    t = toy(20, slots=48, lag=3)
    r = run(t, Last, target="target_y", first=D0 + dt.timedelta(days=5))
    p = r.predictions
    assert len(p) == 15 * 48
    assert (p["actual"] - p["pred"] == 3.0).all()            # y = i + slot
    assert score(p).loc[0, "days"] == 15


def test_each_area_gets_its_own_cut_off():
    t = toy(40, areas=("09", "01"), lag={"09": 3, "01": 9})
    for per_group in (False, True):
        r = run(t, Last if per_group else _LastByArea, target="target_y", first=D0 + dt.timedelta(days=15),
                per_group=per_group)
        s = score(r.predictions, by="area").set_index("area")
        assert s.loc["09", "mae"] == 3.0 and s.loc["01", "mae"] == 9.0


class _LastByArea:
    """One model for every area, persistence per area."""

    def fit(self, train, target):
        self.v = train.sort_values("date").groupby("area")[target].last().to_dict()

    def predict(self, rows):
        return rows["area"].map(self.v).to_numpy(float)


def test_refit_every_reuses_the_older_model_and_says_so():
    # refit every 5 days: a forecast k days after the fit is off by lag + k
    L, k = 2, 5
    r = run(toy(40, lag=L), Last, target="target_y", first=D0 + dt.timedelta(days=10), last=D0 + dt.timedelta(days=29),
            refit_every=k)
    p = r.predictions
    since = (pd.to_datetime(p["date"]) - pd.to_datetime(p["fit_day"])).dt.days
    assert np.allclose(p["actual"] - p["pred"], L + since)
    assert set(since) == set(range(k))
    assert len(r.fits) == 4
    assert (p["cutoff"] == p["fit_day"] - dt.timedelta(days=L)).all()


def test_step_days_skips_target_days():
    r = run(toy(40, lag=1), Last, target="target_y", first=D0 + dt.timedelta(days=10), step_days=7)
    assert list(pd.to_datetime(r.predictions["date"]).dt.day) == [11, 18, 25, 1, 8]


# ------------------------------------------------------------------ never a look at the future

class Spy(Last):
    seen: list = []

    def fit(self, train, target):
        Spy.seen.append((train["date"].max(), set(train.columns)))
        super().fit(train, target)

    def predict(self, rows):
        Spy.seen.append(("predict", set(rows.columns)))
        return super().predict(rows)


def test_training_always_ends_before_the_target_day_and_targets_are_hidden():
    Spy.seen = []
    r = run(toy(30, lag=2), Spy, target="target_y", first=D0 + dt.timedelta(days=5))
    fits = [s for s in Spy.seen if s[0] != "predict"]
    days = list(r.predictions["date"])
    assert len(fits) == len(days) == 25
    for (newest, _), day in zip(fits, days):
        assert newest == day - dt.timedelta(days=2)
    for kind, cols in Spy.seen:
        if kind == "predict":
            assert not {"target_y", "target_other"} & cols       # every target column, not only the one asked for
    assert list(days) == sorted(days)                             # oldest first, one day at a time


def test_a_cut_off_on_or_after_the_target_day_is_refused():
    t = toy(10, lag=0)
    with pytest.raises(LeakageError, match="not before the target day"):
        run(t, Last, target="target_y")
    with pytest.raises(LeakageError):
        run(toy(10), Last, target="target_y", lag_days=0)


class Cheat:
    """Was handed the whole table when it was made: sees tomorrow."""
    table = None

    def fit(self, train, target):
        pass

    def predict(self, rows):
        m = rows[["date"]].merge(Cheat.table[["date", "target_y"]], on="date", how="left")
        return m["target_y"].to_numpy(float)


def test_leak_check_catches_a_model_that_was_given_the_future():
    t = toy(30, lag=3)
    Cheat.table = t
    r = run(t, Cheat, target="target_y", first=D0 + dt.timedelta(days=5))
    assert score(r.predictions).loc[0, "mae"] == 0.0             # a perfect score is the warning sign
    with pytest.raises(LeakageError, match="forecast changed"):
        leak_check(t, _CheatOn, D0 + dt.timedelta(days=20), target="target_y")


class _CheatOn(Cheat):
    def __init__(self, table):
        self.t = table

    def predict(self, rows):
        return rows[["date"]].merge(self.t[["date", "target_y"]], on="date", how="left")["target_y"].to_numpy(float)


@pytest.mark.parametrize("model", [Last, Mean, WeekAgo, _LastByArea])
def test_leak_check_passes_honest_models(model):
    t = toy(40, areas=("09", "01"), slots=4, lag={"09": 3, "01": 9})
    t["slot"] = t["slot"].astype("int32")
    p = leak_check(t, lambda _: model(), D0 + dt.timedelta(days=30), target="target_y",
                   per_group=model is not _LastByArea)
    assert len(p) == 2 * 4


# ------------------------------------------------------------------ what can't be scored is named

def test_too_little_history_is_listed_not_hidden():
    # lag 1: the forecast for day k learns from days 0 … k−1, so 5 days first on day 5
    r = run(toy(20, lag=1), Mean, target="target_y", first=D0 + dt.timedelta(days=1), min_train_days=5)
    assert r.predictions["date"].min() == D0 + dt.timedelta(days=5)
    assert list(r.skipped["date"]) == [D0 + dt.timedelta(days=k) for k in range(1, 5)]
    assert r.skipped["reason"].str.contains("fewer than 5 training day").all()


def test_a_missing_actual_is_forecast_but_not_scored():
    t = toy(20, lag=1)
    t.loc[t["i"] == 15, "target_y"] = np.nan
    r = run(t, Last, target="target_y", first=D0 + dt.timedelta(days=10))
    p = r.predictions
    assert p["actual"].isna().sum() == 1
    assert p.loc[p["actual"].isna(), "pred"].item() == 14.0
    assert score(p).loc[0, "rows"] == 8      # 10 days: the missing one and the day after aren't scored
    # the next day learns from the missing day: persistence then has nothing to repeat
    assert np.isnan(p.loc[p["date"] == D0 + dt.timedelta(days=16), "pred"].item())


def test_bad_setups_fail_loudly():
    t = toy(10, lag=1)
    with pytest.raises(BacktestError, match="no column"):
        run(t, Last, target="target_missing")
    with pytest.raises(BacktestError, match="no cut-off"):
        run(t.drop(columns="known_through"), Last, target="target_y")
    with pytest.raises(BacktestError, match="window_days"):
        run(t, Last, target="target_y", window_days=0)
    with pytest.raises(BacktestError, match="refit_every"):
        run(t, Last, target="target_y", refit_every=0)
    with pytest.raises(BacktestError, match="no lag_days"):
        run(toy(10, areas=("09", "01")), Last, target="target_y", lag_days={"09": 1})

    class Short(Last):
        def predict(self, rows):
            return [1.0]

    with pytest.raises(BacktestError, match="returned 1 value"):
        run(toy(10, slots=2, lag=1), Short, target="target_y")

    class Inf(Last):
        def predict(self, rows):
            return np.full(len(rows), np.inf)

    with pytest.raises(BacktestError, match="inf"):
        run(t, Inf, target="target_y")


def test_two_known_through_values_on_one_day_are_refused():
    t = toy(10, slots=2, lag=1)
    t.loc[(t["i"] == 5) & (t["slot"] == 1), "known_through"] = D0
    with pytest.raises(BacktestError, match="different known_through"):
        run(t, Last, target="target_y")


def test_origins():
    assert origins(D0, D0) == [D0]
    assert len(origins(D0, D0 + dt.timedelta(days=9), 3)) == 4
    with pytest.raises(BacktestError):
        origins(D0, D0 - dt.timedelta(days=1))
    with pytest.raises(BacktestError):
        origins(D0, D0, 0)


def test_score_by_group_and_zero_actuals():
    p = pd.DataFrame({"area": ["a", "a", "b"], "date": [D0, D0, D0], "actual": [1.0, 3.0, 0.0],
                      "pred": [2.0, 2.0, 1.0]})
    s = score(p, by="area").set_index("area")
    assert s.loc["a", "mae"] == 1.0 and s.loc["a", "nmae"] == 0.5 and s.loc["a", "bias"] == 0.0
    assert np.isnan(s.loc["b", "nmae"])                          # Σ actual = 0: no ratio, not inf
    assert s.loc["a", "days"] == 1


# ------------------------------------------------------------------ on day 22's feature table (SYNTHETIC store)

def test_the_harness_cuts_where_the_feature_table_does(tmp_path):
    """Persistence trained by the harness must equal the table's own lag feature:
    both stop at `known_through` (3 days back for 09, 9 for 01 here)."""
    from test_features import build as build_features
    from test_features import grid_frame, write_store

    from kaze.features import pipeline as fp

    store = write_store(tmp_path / "store", [("09", grid_frame()), ("01", grid_frame(area="01"))])
    f = fp.read(build_features(store, tmp_path, start="2025-05-15", end="2025-06-08"))
    r = run(f, Last, target="target_potential_mw", per_group=True, first="2025-05-20")
    p = r.predictions.merge(f[["area", "date", "slot", "lag_potential_mw", "known_through"]],
                            on=["area", "date", "slot"])
    have = p.dropna(subset=["lag_potential_mw"])
    assert len(have) > 0
    assert np.array_equal(have["pred"].to_numpy(), have["lag_potential_mw"].to_numpy())
    assert (p["cutoff"] == p["known_through"]).all()
    # the rows the model was asked about never had a target in them, and 01 waits longer
    assert set(r.skipped["area"]) <= {"01"}
    assert p.groupby("area")["cutoff"].apply(lambda c: (p.loc[c.index, "date"] - c).iloc[0].days).to_dict() == \
        {"01": 9, "09": 3}
    leak_check(f, lambda _: Last(), "2025-06-05", target="target_potential_mw", per_group=True)
