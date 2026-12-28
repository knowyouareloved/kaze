"""Tests for kaze/features (day 22): the feature table as DuckDB SQL, cached by input hash.

Every grid, weather and weight value here is SYNTHETIC: hand-made so the right
answer can be worked out by hand. Only the calendar is real (the committed
holiday list), because the dates are real dates.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from kaze import calendar as kc
from kaze.data import store as ds
from kaze.features import pipeline as fp
from kaze.features import report as fr
from kaze.features import sql as fs
from kaze.grid import parse as gp
from kaze.physics import baseline as bl
from kaze.weather import forecast as fc
from kaze.weather import index as wi

JST = "Asia/Tokyo"
DELAY = {"09": 0.7, "01": 178.5}          # lag 3 and 9 days, like the real areas
WEIGHTS = pd.DataFrame({"area": ["09", "09", "01"], "point": ["p1", "p2", "h1"],
                        "weight": [0.75, 0.25, 1.0]})


# ------------------------------------------------------------------ SYNTHETIC inputs

def potential(day: dt.date, slot: int, area: str = "09") -> float:
    """A different, easy number for every area, day and slot."""
    return float((1 if area == "09" else 2) * 1000 + (day.toordinal() % 100) * 10 + slot)


def grid_frame(first="2025-05-01", last="2025-06-10", area="09", skip=(), curtailed=None) -> pd.DataFrame:
    """SYNTHETIC half-hour rows: solar = potential − curtailed, curtailed from `curtailed[day]`
    (MW in slots 20–27, else 0), demand = 5000 + slot. Days in `skip` have no rows."""
    curtailed = curtailed or {}
    rows = []
    for day in pd.date_range(first, last, freq="D").date:
        if day in skip:
            continue
        for slot in range(48):
            pot = potential(day, slot, area)
            c = float(curtailed.get(day, 0.0)) if 20 <= slot < 28 else 0.0
            r = {c2: np.nan for c2 in gp.VALUE_COLUMNS}
            r.update(solar_mw=pot - c, solar_curtailed_mw=c, demand_mw=5000.0 + slot)
            rows.append({"start": pd.Timestamp(day).tz_localize(JST) + pd.Timedelta(minutes=30 * slot),
                         "date": day, "slot": slot, "final": True, "source_file": "SYNTHETIC", **r})
    return pd.DataFrame(rows)


def write_store(store, frames: list[tuple[str, pd.DataFrame]]):
    for area, df in frames:
        for (y, m), part in df.groupby([df["start"].dt.year, df["start"].dt.month]):
            out = store / ds.partition_key(area, int(y), int(m)) / ds.PART
            ds._write_partition(ds._table(part.reset_index(drop=True)), out)
    return store


def forecast_frame(first="2025-05-25", last="2025-06-12", points=(("09", "p1"), ("09", "p2"), ("01", "h1")),
                   drop=None) -> pd.DataFrame:
    """SYNTHETIC archived forecasts in kaze.weather.forecast's tidy shape: per point and
    hour two leads; lead 1 says GHI = 100·hour + point bonus, lead 2 says that + 7."""
    cfg = fc.load_config()
    rows = []
    for area, point in points:
        bonus = {"p1": 0.0, "p2": 40.0, "h1": 3.0}[point]
        for t in pd.date_range(first, last, freq="h", tz=JST):
            for lead in (1, 2):
                ghi = 100.0 * t.hour + bonus + (7.0 if lead == 2 else 0.0)
                rows.append({"time": t, "area": area, "point": point, "model": "jma_msm", "lead_days": lead,
                             "ghi_wm2": ghi, "dni_wm2": ghi / 2, "dhi_wm2": ghi / 4, "temp_c": 20.0 + lead,
                             "cloud_pct": 10.0 * lead, "available_by": fc.available_by(t, lead, cfg),
                             "source_file": "SYNTHETIC"})
    df = pd.DataFrame(rows)
    if drop is not None:
        df = df[~drop(df)].reset_index(drop=True)
    return df


@pytest.fixture
def store(tmp_path):
    return write_store(tmp_path / "store", [("09", grid_frame()), ("01", grid_frame(area="01"))])


def build(store, tmp_path, area=None, start="2025-06-01", end="2025-06-04", fcst=None, **kw):
    kw.setdefault("cache", tmp_path / "cache")
    return fp.build(area, start, end, store=store, refresh=False,
                    forecast=forecast_frame() if fcst is None else fcst,
                    weights=kw.pop("weights", WEIGHTS), delay=kw.pop("delay", DELAY), **kw)


def table(store, tmp_path, **kw) -> pd.DataFrame:
    return fp.read(build(store, tmp_path, **kw))


def row(f, area, day, slot):
    r = f[(f["area"] == area) & (f["date"] == pd.Timestamp(day).date()) & (f["slot"] == slot)]
    assert len(r) == 1
    return r.iloc[0]


# ------------------------------------------------------------------ shape

def test_columns_are_keys_times_features_targets_and_no_target_is_a_feature(store, tmp_path):
    f = table(store, tmp_path)
    assert list(f.columns) == fs.COLUMNS
    assert not [c for c in fs.FEATURES if c.startswith("target_") or c in ("area", "date", "start", "issue")]
    assert set(fs.FEATURES) <= set(f.columns)


def test_one_row_per_area_day_slot_even_without_grid_data(store, tmp_path):
    # 2025-06-11 … 12 have no grid rows (the store ends on 06-10): still 48 rows each, no targets
    f = table(store, tmp_path, start="2025-06-09", end="2025-06-13")
    assert len(f) == 2 * 4 * 48
    assert f.groupby(["area", "date"]).size().eq(48).all()
    future = f[f["date"] >= dt.date(2025, 6, 11)]
    assert future["target_potential_mw"].isna().all()
    assert future.loc[future["area"] == "09", "lag_potential_mw"].notna().all()  # history is known
    assert (f.sort_values(["area", "date", "slot"]).index == f.index).all()


def test_start_and_issue_times_are_jst_wall_clock(store, tmp_path):
    f = table(store, tmp_path)
    r = row(f, "09", "2025-06-02", 47)
    assert r["start"] == pd.Timestamp("2025-06-02 23:30")
    assert r["issue"] == pd.Timestamp("2025-06-01 18:00")


# ------------------------------------------------------------------ what a row may know

def test_known_through_follows_last_known_day_per_area(store, tmp_path):
    f = table(store, tmp_path)
    for (area, day), d in f.groupby(["area", "date"]):
        assert (d["known_through"] == bl.last_known_day(day, DELAY[area])).all()
    assert fp.lag_days("09", 0.7) == 3 and fp.lag_days("01", 178.5) == 9


def test_lag_features_are_the_same_slot_on_the_newest_known_day(store, tmp_path):
    f = table(store, tmp_path)
    r = row(f, "09", "2025-06-03", 25)          # known through 05-31
    e = dt.date(2025, 5, 31)
    assert r["known_through"] == e
    assert r["lag_potential_mw"] == potential(e, 25)
    days = [e - dt.timedelta(days=i) for i in range(7)]
    assert r["mean7_potential_mw"] == pytest.approx(np.mean([potential(d, 25) for d in days]))
    assert r["max7_potential_mw"] == max(potential(d, 25) for d in days)
    assert r["lag_demand_mw"] == 5025.0 and r["mean7_demand_mw"] == pytest.approx(5025.0)
    assert r["lag_day_slots"] == 48 and r["known_days_7d"] == 7
    assert r["lag_potential_mwh"] == pytest.approx(sum(potential(e, s) for s in range(48)) * 0.5)


def test_a_missing_day_stays_missing_and_the_window_uses_the_days_it_has(tmp_path):
    gap = dt.date(2025, 5, 31)
    store = write_store(tmp_path / "s", [("09", grid_frame(skip={gap, dt.date(2025, 5, 29)}))])
    f = table(store, tmp_path, area="09", end="2025-06-05")
    r = row(f, "09", "2025-06-03", 10)          # known through 05-31: not there
    assert np.isnan(r["lag_potential_mw"]) and np.isnan(r["mean7_potential_mw"]) and pd.isna(r["known_days_7d"])
    r = row(f, "09", "2025-06-04", 10)          # known through 06-01; window 05-26 … 06-01 lacks 29 and 31
    days = [dt.date(2025, 6, 1) - dt.timedelta(days=i) for i in range(7)]
    have = [d for d in days if d not in (gap, dt.date(2025, 5, 29))]
    assert r["known_days_7d"] == 5
    assert r["mean7_potential_mw"] == pytest.approx(np.mean([potential(d, 10) for d in have]))


def test_curtailment_history_counts_days_and_days_since(tmp_path):
    # SYNTHETIC: curtailment on 05-20 (10 MW × 8 slots = 40 MWh) and 05-30 (2 MW × 8 = 8 MWh, below 20 MWh)
    cur = {dt.date(2025, 5, 20): 10.0, dt.date(2025, 5, 30): 2.0}
    store = write_store(tmp_path / "s", [("09", grid_frame(curtailed=cur))])
    f = table(store, tmp_path, area="09")
    r = row(f, "09", "2025-06-02", 22)          # known through 05-30
    assert r["lag_curtailed_mwh"] == pytest.approx(8.0) and r["lag_curtailed_slots"] == 8
    assert r["lag_curtailed_mw"] == 2.0
    assert r["curtailed_mwh_7d"] == pytest.approx(8.0)
    assert r["curtailed_days_7d"] == 0 and r["curtailed_days_28d"] == 1
    assert r["days_since_curtailed"] == 10
    # potential is generated + curtailed: the cut doesn't lower it
    assert r["lag_potential_mw"] == potential(dt.date(2025, 5, 30), 22)
    t = row(f, "09", "2025-06-02", 22)
    assert t["target_solar_mw"] + t["target_solar_curtailed_mw"] == t["target_potential_mw"]


def test_no_curtailment_yet_means_days_since_is_empty_not_zero(store, tmp_path):
    f = table(store, tmp_path)
    assert f["days_since_curtailed"].isna().all() and (f["curtailed_days_28d"] == 0).all()


def test_grid_after_known_through_changes_only_the_targets(tmp_path):
    a = write_store(tmp_path / "a", [("09", grid_frame())])
    later = grid_frame()
    later.loc[later["date"] > dt.date(2025, 5, 31), "solar_mw"] += 999.0   # what wasn't known yet
    b = write_store(tmp_path / "b", [("09", later)])
    fa = table(a, tmp_path, area="09", start="2025-06-03", end="2025-06-04", cache=tmp_path / "ca")
    fb = table(b, tmp_path, area="09", start="2025-06-03", end="2025-06-04", cache=tmp_path / "cb")
    pd.testing.assert_frame_equal(fa.drop(columns=fs.TARGETS), fb.drop(columns=fs.TARGETS))
    assert (fb["target_solar_mw"] - fa["target_solar_mw"]).eq(999.0).all()


# ------------------------------------------------------------------ weather

def test_weather_uses_the_freshest_lead_known_at_the_issue_time(store, tmp_path):
    f = table(store, tmp_path, area="09")
    # issue 06-01 18:00, lag 6 h: lead 1 for hour T is known from T − 24 h + 6 h, so up to labels 06-02 12:00
    early = row(f, "09", "2025-06-02", 21)      # 10:30, hour label 11:00 → lead 1
    late = row(f, "09", "2025-06-02", 27)       # 13:30, hour label 14:00 → lead 2
    assert early["wx_lead_days"] == 1 and late["wx_lead_days"] == 2
    assert early["wx_ghi_wm2"] == pytest.approx(0.75 * 1100 + 0.25 * 1140)
    assert late["wx_ghi_wm2"] == pytest.approx(0.75 * 1407 + 0.25 * 1447)
    assert early["wx_temp_c"] == pytest.approx(21.0) and late["wx_cloud_pct"] == pytest.approx(20.0)
    assert early["wx_points"] == 2 and early["wx_coverage"] == pytest.approx(1.0)


def test_both_slots_of_an_hour_get_that_hour_and_the_last_slot_gets_midnight(store, tmp_path):
    f = table(store, tmp_path, area="09")
    a, b = row(f, "09", "2025-06-02", 20), row(f, "09", "2025-06-02", 21)   # 10:00 and 10:30 → label 11:00
    assert a["wx_ghi_wm2"] == b["wx_ghi_wm2"]
    last = row(f, "09", "2025-06-02", 47)       # 23:30 → label 06-03 00:00, still day 06-02's forecast
    assert last["wx_lead_days"] == 2
    assert last["wx_ghi_wm2"] == pytest.approx(0.75 * 7 + 0.25 * 47)


def test_weather_matches_the_pandas_path(store, tmp_path):
    fcst = forecast_frame()
    f = table(store, tmp_path, fcst=fcst)
    out = fr.check_weather(f, fcst, full_weights())
    assert out["one_side_missing"] == 0 and out["max_abs_diff"] < 1e-9
    assert out["slots_with_weather"] == len(f)


def full_weights() -> pd.DataFrame:
    """WEIGHTS in the shape kaze.weather.index.check_weights wants."""
    w = WEIGHTS.copy()
    w["prefecture"], w["capacity_kw"], w["split"], w["basis"], w["as_of"] = "SYNTHETIC", 1.0, "no", "SYNTHETIC", "2099-01-31"
    return w[wi.WEIGHT_COLUMNS]


def test_a_point_missing_its_value_leaves_the_hour_empty_not_a_partial_mean(store, tmp_path):
    hole = pd.Timestamp("2025-06-02 11:00", tz=JST)
    fcst = forecast_frame(drop=lambda d: (d["point"] == "p2") & (d["time"] == hole))
    f = table(store, tmp_path, area="09", fcst=fcst)
    r = row(f, "09", "2025-06-02", 21)
    assert np.isnan(r["wx_ghi_wm2"]) and r["wx_points"] == 1 and r["wx_coverage"] == pytest.approx(0.75)
    assert np.isnan(row(f, "09", "2025-06-02", 0)["wx_day_ghi_wm2"])      # the day lacks an hour
    assert row(f, "09", "2025-06-02", 0)["wx_day_hours"] == 23
    out = fr.check_weather(f, fcst, full_weights())
    assert out["one_side_missing"] == 0


def test_forecasts_known_after_the_issue_time_change_nothing(store, tmp_path):
    base = forecast_frame()
    late = base.copy()
    issue = pd.Timestamp("2025-06-01 18:00", tz=JST)
    day = (late["time"] > pd.Timestamp("2025-06-02 00:00", tz=JST)) & (late["time"] <= pd.Timestamp("2025-06-03 00:00", tz=JST))
    unknown = day & (late["available_by"] > issue)
    assert unknown.any()
    late.loc[unknown, "ghi_wm2"] += 5000.0
    fa = table(store, tmp_path, start="2025-06-02", end="2025-06-03", fcst=base, cache=tmp_path / "a")
    fb = table(store, tmp_path, start="2025-06-02", end="2025-06-03", fcst=late, cache=tmp_path / "b")
    pd.testing.assert_frame_equal(fa, fb)
    # ... and a value that WAS known does change it
    known = day & ~unknown & (late["lead_days"] == 1) & (late["area"] == "09")
    late.loc[known, "ghi_wm2"] += 5000.0
    fc2 = table(store, tmp_path, start="2025-06-02", end="2025-06-03", fcst=late, cache=tmp_path / "c")
    assert not fa["wx_ghi_wm2"].equals(fc2["wx_ghi_wm2"])


def test_the_day_mean_needs_all_24_hours(store, tmp_path):
    f = table(store, tmp_path, area="09")
    r = row(f, "09", "2025-06-02", 0)
    assert r["wx_day_hours"] == 24
    hours = [f[(f["date"] == dt.date(2025, 6, 2)) & (f["area"] == "09") & (f["slot"] == 2 * h + 1)]["wx_ghi_wm2"].iloc[0]
             for h in range(24)]
    assert r["wx_day_ghi_wm2"] == pytest.approx(np.mean(hours))


def test_no_weather_for_a_day_means_empty_values_and_zero_counts(store, tmp_path):
    f = table(store, tmp_path, area="09", fcst=forecast_frame(first="2025-06-10", last="2025-06-12"))
    r = row(f, "09", "2025-06-02", 24)
    assert np.isnan(r["wx_ghi_wm2"]) and r["wx_points"] == 0 and r["wx_day_hours"] == 0


def test_a_forecast_point_without_a_weight_is_refused(store, tmp_path):
    fcst = pd.concat([forecast_frame(), forecast_frame(points=(("09", "p1"),)).assign(point="stray")])
    with pytest.raises(fp.FeatureError, match="stray"):
        build(store, tmp_path, fcst=fcst)


# ------------------------------------------------------------------ the calendar

def test_calendar_columns_are_kaze_calendar_days(store, tmp_path):
    f = table(store, tmp_path, area="09", start="2025-04-28", end="2025-05-08")
    want = kc.days(dt.date(2025, 4, 28), dt.date(2025, 5, 8), "09").set_index("date")
    for day, d in f.groupby("date"):
        for c in fs.CAL_COLUMNS:
            got, exp = d[c].iloc[0], want.loc[day, c]
            assert (np.isnan(got) and np.isnan(exp)) if c == "school_break" and pd.isna(exp) else got == exp, (day, c)
    assert row(f, "09", "2025-05-05", 0)["holiday"] and row(f, "09", "2025-05-05", 0)["month"] == 5
    assert row(f, "09", "2025-05-05", 0)["day_of_year"] == 125


# ------------------------------------------------------------------ the cache: same inputs, same bytes

def test_same_inputs_same_bytes_in_two_empty_caches(store, tmp_path):
    a = build(store, tmp_path, cache=tmp_path / "one")
    b = build(store, tmp_path, cache=tmp_path / "two")
    assert not a.hit and not b.hit
    assert a.key == b.key
    assert a.path.read_bytes() == b.path.read_bytes()


def test_a_second_build_is_a_cache_hit_and_no_cache_writes_the_same_bytes(store, tmp_path):
    a = build(store, tmp_path)
    before = a.path.read_bytes()
    hit = build(store, tmp_path)
    assert hit.hit and hit.path == a.path and hit.rows == a.rows
    again = build(store, tmp_path, use_cache=False)
    assert not again.hit and again.path.read_bytes() == before


@pytest.mark.parametrize("change", ["grid", "range", "area", "issue_hour", "weights", "delay", "forecast", "material"])
def test_any_changed_input_is_a_new_key(store, tmp_path, change):
    base = build(store, tmp_path)
    kw: dict = {}
    s = store
    if change == "grid":
        g = grid_frame()
        g.loc[0, "solar_mw"] += 1.0
        s = write_store(tmp_path / "other", [("09", g), ("01", grid_frame(area="01"))])
    elif change == "range":
        kw["end"] = "2025-06-05"
    elif change == "area":
        kw["area"] = "09"
    elif change == "issue_hour":
        kw["issue_hour"] = 17
    elif change == "weights":
        kw["weights"] = WEIGHTS.assign(weight=[0.5, 0.5, 1.0])
    elif change == "delay":
        kw["delay"] = {**DELAY, "09": 60.0}
    elif change == "forecast":
        f = forecast_frame()
        f.loc[0, "temp_c"] += 0.1
        kw["fcst"] = f
    elif change == "material":
        kw["material_mwh"] = 5.0
    assert build(s, tmp_path, **kw).key != base.key


def test_the_cache_keeps_the_newest_files(store, tmp_path, monkeypatch):
    monkeypatch.setattr(fp, "KEEP", 2)
    for end in ("2025-06-02", "2025-06-03", "2025-06-04"):
        build(store, tmp_path, end=end)
    assert len(list((tmp_path / "cache").glob("features-*.parquet"))) == 2


def test_forecast_parquet_is_reused_until_a_raw_file_changes(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    (raw / "09" / "p1").mkdir(parents=True)
    (raw / "09" / "p1" / "2025-06.json").write_text("{}")
    calls = []
    monkeypatch.setattr(fc, "load_forecast", lambda raw=None: calls.append(raw) or forecast_frame())
    a = fp.forecast_parquet(raw, tmp_path / "c")
    b = fp.forecast_parquet(raw, tmp_path / "c")
    assert a == b and len(calls) == 1
    (raw / "09" / "p1" / "2025-06.json").write_text('{"x": 1}')
    c = fp.forecast_parquet(raw, tmp_path / "c")
    assert c != a and len(calls) == 2 and not a.exists()


# ------------------------------------------------------------------ refusals

def test_refusals(store, tmp_path):
    with pytest.raises(fp.FeatureError, match="no grid data"):
        build(store, tmp_path, area="05")
    with pytest.raises(fp.FeatureError, match="empty range"):
        build(store, tmp_path, start="2025-06-04", end="2025-06-04")
    with pytest.raises(fp.FeatureError, match="midnight"):
        build(store, tmp_path, start="2025-06-01 12:00")
    with pytest.raises(fp.FeatureError, match="issue hour"):
        build(store, tmp_path, issue_hour=24)
    with pytest.raises(ds.StoreError, match="empty"):
        build(tmp_path / "nothing", tmp_path)


def test_a_store_with_a_failed_raw_file_is_refused(store, tmp_path):
    (store / ds.STATE).write_text('{"errors": {"area=09/year=2025/month=05": "bad file"}, "partitions": {}}')
    with pytest.raises(ds.StoreError, match="failed to parse"):
        build(store, tmp_path, area="09")
    build(store, tmp_path, area="01")          # another area's error doesn't block it


def test_naive_forecast_times_are_refused(store, tmp_path):
    f = forecast_frame()
    f["time"] = f["time"].dt.tz_localize(None)
    with pytest.raises(fp.FeatureError, match="timezone"):
        build(store, tmp_path, fcst=f)


def test_default_range_is_the_stores_days(store, tmp_path):
    b = fp.build(None, None, None, store=store, refresh=False, forecast=forecast_frame(), weights=WEIGHTS,
                 delay=DELAY, cache=tmp_path / "c")
    assert (b.start, b.end) == ("2025-05-01", "2025-06-11") and b.rows == 2 * 41 * 48


# ------------------------------------------------------------------ the report's checks

def test_check_grid_agrees_with_pandas_on_a_store_with_gaps(tmp_path):
    g = grid_frame(skip={dt.date(2025, 5, 29)})
    store = write_store(tmp_path / "s", [("09", g)])
    f = table(store, tmp_path, area="09", start="2025-05-20", end="2025-06-10")
    out = fr.check_grid(f, g.assign(area="09"), DELAY)
    assert out["one_side_missing"] == 0 and out["max_abs_diff_mw"] < 1e-9 and out["cutoff_mismatch"] == 0


def test_render_names_every_feature_and_the_timings():
    t = {"size": {"rows": 96, "columns": len(fs.COLUMNS), "features": len(fs.FEATURES), "areas": ["09"],
                  "first": "2025-06-01", "last": "2025-06-02", "parquet_mb": 0.01, "weather_parquet_mb": 0.01,
                  "grid_rows_read": 10},
         "timings": {"weather_parquet_from_raw": 1.0, "features_all_cold": 2.0, "features_all_cache_hit": 0.1,
                     "features_one_area_month_cold": 0.3, "features_all_cold_many_threads": 1.5},
         "same_bytes": {"two_empty_caches": True, "hit_is_hit": True, "threads_1_sha256": "ab" * 8,
                        "many_threads": 2, "many_threads_distinct_files": 3,
                        "many_threads_columns": ["wx_ghi_wm2"], "many_threads_max_rel_diff": 6e-16},
         "measured": "2099-01-01 00:00 UTC", "machine": "SYNTHETIC", "threads": 1, "one_area_month_rows": 48,
         "weather_span": ["2025-06-01", "2025-06-02"], "lags": {"09": 3},
         "missing": {"09": {c: 0.0 for c in fs.FEATURES}, "all": {c: 0.0 for c in fs.FEATURES}},
         "check_weather": {"slots": 96, "max_abs_diff": 0.0, "one_side_missing": 0, "slots_with_weather": 96},
         "check_grid": {"slots": 96, "max_abs_diff_mw": 0.0, "one_side_missing": 0, "cutoff_days": 2,
                        "cutoff_mismatch": 0}}
    text = fr.render(t)
    assert all(f"`{c}`" in text for c in fs.FEATURES)
    assert "byte for byte" in text and "3 different" in text and "`wx_ghi_wm2`" in text and "| 09 Kyushu | 3 |" in text


def test_cli_builds_and_prints_where(monkeypatch, capsys, tmp_path):
    from kaze.features import __main__ as cli
    seen = {}

    def fake(area, start, end, use_cache=True):
        seen.update(area=area, start=start, end=end, use_cache=use_cache)
        return fp.Built(tmp_path / "x.parquet", "k", False, 48, 0.1, ("09",), "2025-06-01", "2025-06-02")
    monkeypatch.setattr(fp, "build", fake)
    assert cli.main(["--area", "09", "--start", "2025-06-01", "--end", "2025-06-02", "--no-cache"]) == 0
    assert seen == {"area": ["09"], "start": "2025-06-01", "end": "2025-06-02", "use_cache": False}
    assert "built: 48 rows" in capsys.readouterr().out
