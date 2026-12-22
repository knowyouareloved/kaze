"""Tests for day 16, archived forecasts (kaze.weather.forecast). No network.

Everything built by `make_forecast` is SYNTHETIC: made-up hourly values in the
shape of an Open-Meteo Previous Model Runs response (`<var>_previous_day1`,
`<var>_previous_day2`, JST times, `hourly_units`). Years 2099 and the
"_SYNTHETIC" key say so. Each value encodes its lead (lead 2 is lead 1 plus a
fixed offset), so a test can see which lead a model was given.

The leakage tests are the point of the day: whatever was not known at the
issue time can be changed to anything, and what a model sees must not move."""
from __future__ import annotations

import calendar
import datetime as dt
import json
from pathlib import Path

import pandas as pd
import pytest
from test_grid_fetch import FakeResponse, FakeSession
from test_weather import make_observed, synthetic_hour

from kaze.weather import __main__ as cli
from kaze.weather import fetch as wf
from kaze.weather import forecast as fc
from kaze.weather import forecast_report as fr
from kaze.weather import parse as wpp
from kaze.weather import points as wp

CFG = fc.load_config()
POINT = wp.Point("tokyo", "Tokyo", 35.69, 139.69, "03")
OTHER = wp.Point("chiba", "Chiba", 35.61, 140.12, "03")
LEAD2_TEMP_OFFSET = 10.0  # SYNTHETIC: lead-2 temperature = lead-1 temperature + 10


def fc_units(leads=(1, 2)) -> dict:
    u = {"time": "iso8601"}
    for v, unit in CFG["units"].items():
        for n in leads:
            u[f"{v}_previous_day{n}"] = unit
    return u


def make_forecast(year: int = 2099, month: int = 2, *, leads=(1, 2), tweak=None, units=None,
                  offset: int = 32400, suffix: str = "", drop_hour: int | None = None) -> bytes:
    """A SYNTHETIC Previous Model Runs response for one point and month."""
    days = calendar.monthrange(year, month)[1]
    times = []
    cols = {f"{v}_previous_day{n}{suffix}": [] for v in CFG["hourly"] for n in leads}
    for d in range(1, days + 1):
        for h in range(24):
            if drop_hour is not None and (d - 1) * 24 + h == drop_hour:
                continue
            times.append(f"{year:04d}-{month:02d}-{d:02d}T{h:02d}:00")
            base = synthetic_hour(h, d)
            for n in leads:
                for v, x in base.items():
                    if v == "temperature_2m":
                        x = round(x + (n - 1) * LEAD2_TEMP_OFFSET, 1)
                    cols[f"{v}_previous_day{n}{suffix}"].append(x)
    hourly = {"time": times, **cols}
    if tweak:
        tweak(hourly)
    u = units or {k.replace(suffix, "") if suffix else k: x for k, x in fc_units(leads).items()}
    if suffix:
        u = {(k + suffix if k != "time" else k): x for k, x in u.items()}
    raw = {"_SYNTHETIC": "test data, not a real forecast", "latitude": 35.7, "longitude": 139.7,
           "generationtime_ms": 2.0, "utc_offset_seconds": offset, "timezone": "Asia/Tokyo",
           "timezone_abbreviation": "GMT+9", "elevation": 40.0, "hourly_units": u, "hourly": hourly}
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()


def table(*months, point: wp.Point = POINT) -> pd.DataFrame:
    return pd.concat([fc.parse_bytes(make_forecast(y, m), point.area, point.id, f"{y}-{m:02d}", CFG)
                      for y, m in months], ignore_index=True)


# ---------------------------------------------------------------- config & requests

def test_config_is_the_previous_runs_api_with_fixed_leads():
    assert CFG["endpoint"] == "https://previous-runs-api.open-meteo.com/v1/forecast"
    assert CFG["model"] == "jma_msm"
    assert CFG["leads"] == [1, 2]
    assert CFG["recheck_after_days"] is None
    assert "historical-forecast-api" not in CFG["endpoint"]


def test_config_refuses_lead_zero_and_a_negative_lag(tmp_path):
    src = json.loads(wp.SOURCES.read_text(encoding="utf-8"))
    for bad in ({"leads": [0, 1]}, {"leads": []}, {"publish_lag_hours": -1}, {"issue_hour_jst": 24}):
        s = json.loads(json.dumps(src))
        s["forecast"].update(bad)
        p = tmp_path / "sources.json"
        p.write_text(json.dumps(s), encoding="utf-8")
        with pytest.raises(ValueError):
            fc.load_config(p)


def test_url_asks_each_variable_at_each_lead_and_never_lead_zero():
    params = wf.hourly_params(CFG)
    assert len(params) == 10 and "shortwave_radiation_previous_day1" in params
    assert "cloud_cover_previous_day2" in params
    assert not any("previous_day0" in p for p in params)
    u = wf.url(POINT, 2024, 2, CFG)
    assert u.startswith("https://previous-runs-api.open-meteo.com/v1/forecast?")
    assert "models=jma_msm" in u and "start_date=2024-02-01" in u and "end_date=2024-02-29" in u
    assert "timezone=Asia%2FTokyo" in u
    # the observed config is unchanged by the day 16 generalisation
    assert wf.hourly_params(wp.load_config()) == wp.load_config()["hourly"]


# ---------------------------------------------------------------- parsing

def test_parse_gives_one_row_per_hour_and_lead_with_its_known_from_time():
    df = fc.parse_bytes(make_forecast(2099, 2), "03", "tokyo", "x", CFG)
    assert list(df.columns) == fc.FC_COLUMNS
    assert len(df) == 28 * 24 * 2
    assert sorted(df["lead_days"].unique()) == [1, 2]
    row = df[(df["time"] == pd.Timestamp("2099-02-10 12:00", tz="Asia/Tokyo")) & (df["lead_days"] == 2)].iloc[0]
    assert row["available_by"] == pd.Timestamp("2099-02-08 18:00", tz="Asia/Tokyo")  # 12:00 − 48 h + 6 h
    one = df[(df["time"] == row["time"]) & (df["lead_days"] == 1)].iloc[0]
    assert row["temp_c"] == pytest.approx(one["temp_c"] + LEAD2_TEMP_OFFSET)
    assert df.attrs["grid"] == (35.7, 139.7, 40.0)


def test_parse_accepts_model_suffixed_keys():
    df = fc.parse_bytes(make_forecast(2099, 2, suffix="_jma_msm"), "03", "tokyo", "x", CFG)
    assert len(df) == 28 * 24 * 2


@pytest.mark.parametrize("kwargs, msg", [
    ({"leads": (1,)}, "previous_day2"),
    ({"offset": 0}, "utc_offset_seconds"),
])
def test_parse_refuses_what_wasnt_asked_for(kwargs, msg):
    with pytest.raises(fc.ParseError, match=msg):
        fc.parse_bytes(make_forecast(2099, 2, **kwargs), "03", "tokyo", "x", CFG)


def test_parse_refuses_a_wrong_unit():
    u = fc_units()
    u["temperature_2m_previous_day1"] = "°F"
    with pytest.raises(fc.ParseError, match="°F"):
        fc.parse_bytes(make_forecast(2099, 2, units=u), "03", "tokyo", "x", CFG)


# ---------------------------------------------------------------- checks

def test_a_good_month_passes():
    rep = fc.check_month(make_forecast(2099, 2), 2099, 2, "03", "tokyo", config=CFG)
    assert rep.ok and not rep.warnings and rep.rows == 28 * 24 * 2 and rep.grid == (35.7, 139.7, 40.0)


def test_a_missing_hour_is_an_error():
    rep = fc.check_month(make_forecast(2099, 2, drop_hour=5), 2099, 2, config=CFG)
    assert not rep.ok and "1 missing" in rep.errors[0]


def test_an_empty_response_is_an_error_for_every_lead():
    def empty(h):
        for k in h:
            h[k] = []
    rep = fc.check_month(make_forecast(2099, 2, tweak=empty), 2099, 2, config=CFG)
    assert not rep.ok and [e.split(":")[0] for e in rep.errors] == ["lead 1", "lead 2"]


def test_a_lead_null_all_month_is_an_error_some_nulls_a_warning():
    def all_null(h):
        h["cloud_cover_previous_day2"] = [None] * len(h["time"])
    rep = fc.check_month(make_forecast(2099, 2, tweak=all_null), 2099, 2, config=CFG)
    assert not rep.ok and any("null for the whole month" in e for e in rep.errors)

    def some_null(h):
        h["cloud_cover_previous_day2"][:30] = [None] * 30
    rep = fc.check_month(make_forecast(2099, 2, tweak=some_null), 2099, 2, config=CFG)
    assert rep.ok and any("30 null cloud_pct" in w for w in rep.warnings)


def test_impossible_values_are_errors():
    def hot(h):
        h["shortwave_radiation_previous_day1"][12] = 2000
    rep = fc.check_month(make_forecast(2099, 2, tweak=hot), 2099, 2, config=CFG)
    assert not rep.ok and "ghi_wm2" in rep.errors[0]


# ---------------------------------------------------------------- the cut-off

def test_default_issue_time_is_the_evening_before():
    assert fc.issue_time(dt.date(2099, 2, 10), CFG) == pd.Timestamp("2099-02-09 18:00", tz="Asia/Tokyo")


def test_lead_rule_with_the_default_issue_time_and_lag():
    rule = dict(fc.lead_rule(CFG))
    assert all(rule[h] == 1 for h in range(1, 13))   # until noon: what was forecast 1 day before
    assert all(rule[h] == 2 for h in range(13, 25))  # the afternoon: 2 days before


def test_lead_rule_moves_with_the_lag():
    cfg = {**CFG, "publish_lag_hours": 0}
    rule = dict(fc.lead_rule(cfg))
    assert max(h for h, n in rule.items() if n == 1) == 18
    cfg = {**CFG, "publish_lag_hours": 30}  # nothing at lead 1, lead 2 only until noon
    rule = dict(fc.lead_rule(cfg))
    assert rule[1] == 2 and rule[12] == 2 and rule[13] is None


def test_for_day_is_the_24_hours_inside_the_day_from_the_freshest_known_lead():
    df = table((2099, 2))
    seen = fc.for_day(dt.date(2099, 2, 10), df=df, config=CFG)
    assert len(seen) == 24
    assert seen["time"].min() == pd.Timestamp("2099-02-10 01:00", tz="Asia/Tokyo")
    assert seen["time"].max() == pd.Timestamp("2099-02-11 00:00", tz="Asia/Tokyo")
    lead = dict(zip(seen["time"].dt.hour.replace(0, 24), seen["lead_days"]))
    assert lead == dict(fc.lead_rule(CFG))
    assert (seen["available_by"] <= fc.issue_time(dt.date(2099, 2, 10), CFG)).all()


def test_a_missing_lead_1_value_falls_back_to_lead_2_never_to_anything_later():
    def gap(h):
        i = h["time"].index("2099-02-10T09:00")
        h["temperature_2m_previous_day1"][i] = None
    df = fc.parse_bytes(make_forecast(2099, 2, tweak=gap), "03", "tokyo", "x", CFG)
    seen = fc.for_day(dt.date(2099, 2, 10), df=df, config=CFG)
    nine = seen[seen["time"] == pd.Timestamp("2099-02-10 09:00", tz="Asia/Tokyo")].iloc[0]
    assert nine["lead_days"] == 2 and nine["temp_c"] == pytest.approx(
        synthetic_hour(9, 10)["temperature_2m"] + LEAD2_TEMP_OFFSET)


def test_leakage_anything_unknown_at_issue_time_can_change_and_the_model_sees_the_same():
    """The roadmap's 'done when': a model can only see data issued before the
    cut-off. For every hour of two days of issue times, overwrite every row
    known after it with nonsense; what as_of returns must not change."""
    df = table((2099, 1), (2099, 2))
    for issue in pd.date_range("2099-02-08 00:00", "2099-02-10 00:00", freq="h", tz="Asia/Tokyo"):
        seen = fc.as_of(df, issue)
        assert (seen["available_by"] <= issue).all()
        poisoned = df.copy()
        late = poisoned["available_by"] > issue
        assert late.any()
        poisoned.loc[late, fc.VALUE_COLUMNS] = 9999.0
        pd.testing.assert_frame_equal(fc.as_of(poisoned, issue), seen)


def test_leakage_the_day_ahead_view_ignores_forecasts_issued_after_the_evening_before():
    df = table((2099, 2))
    day = dt.date(2099, 2, 15)
    issue = fc.issue_time(day, CFG)
    poisoned = df.copy()
    poisoned.loc[poisoned["available_by"] > issue, fc.VALUE_COLUMNS] = -1.0
    a = fc.for_day(day, df=df, config=CFG)
    b = fc.for_day(day, df=poisoned, config=CFG)
    pd.testing.assert_frame_equal(a, b)
    assert (b[fc.VALUE_COLUMNS] >= 0).all().all()


def test_assert_known_raises_on_a_late_row():
    df = table((2099, 2))
    issue = pd.Timestamp("2099-02-09 18:00", tz="Asia/Tokyo")
    with pytest.raises(fc.LeakageError, match="not known at"):
        fc.assert_known(df, issue)
    fc.assert_known(fc.as_of(df, issue), issue)


def test_an_earlier_issue_time_never_sees_more():
    df = table((2099, 2))
    early = fc.as_of(df, "2099-02-09 06:00")
    late = fc.as_of(df, "2099-02-09 18:00")
    assert len(early) < len(late)
    assert set(map(tuple, early[["point", "time"]].astype(str).values)) <= \
        set(map(tuple, late[["point", "time"]].astype(str).values))


# ---------------------------------------------------------------- on disk, apart from observed

def test_forecasts_live_apart_from_observed_weather():
    assert fc.RAW.parent == wpp.RAW.parent
    assert fc.RAW.name == "forecast" and wpp.RAW.name == "observed"


def test_load_forecast_reads_across_months_and_never_touches_observed(tmp_path):
    fc_raw, obs_raw = tmp_path / "forecast", tmp_path / "observed"
    for y, m in ((2099, 1), (2099, 2)):
        p = fc.month_path("03", "tokyo", y, m, fc_raw)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(make_forecast(y, m))
    o = wpp.month_path("03", "tokyo", 2099, 2, obs_raw)
    o.parent.mkdir(parents=True)
    o.write_bytes(make_observed(2099, 2))
    df = fc.load_forecast(raw=fc_raw, config=CFG)
    assert len(df) == (31 + 28) * 24 * 2 and set(df["source_file"]) == {
        "03/tokyo/2099-01.json", "03/tokyo/2099-02.json"}
    # the last day of January needs February's 00:00 label
    seen = fc.for_day(dt.date(2099, 1, 31), raw=fc_raw, config=CFG)
    assert len(seen) == 24 and seen["time"].max() == pd.Timestamp("2099-02-01 00:00", tz="Asia/Tokyo")
    assert len(wpp.load_observed(raw=obs_raw)) == 28 * 24
    with pytest.raises(fc.ParseError):  # an observed file is not a forecast
        fc.load_forecast(raw=obs_raw, config=CFG)


def test_load_forecast_strict_and_lenient(tmp_path):
    p = fc.month_path("03", "tokyo", 2099, 2, tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(make_forecast(2099, 2, drop_hour=3))
    with pytest.raises(fc.ParseError, match="missing"):
        fc.load_forecast(raw=tmp_path, config=CFG)
    assert fc.load_forecast(raw=tmp_path, strict=False, config=CFG).empty


# ---------------------------------------------------------------- fetching

CFG_SMALL = {**CFG, "first_month": "2099-01"}
TODAY = dt.date(2099, 3, 5)
NOW = dt.datetime(2099, 3, 5, 13, 0, tzinfo=wf.JST)


def test_plan_and_run_write_forecasts_to_their_own_folder_and_never_recheck(tmp_path):
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={}, month_path=fc.month_path)
    assert [t.key for t in tasks] == ["03/tokyo/2099-02.json", "03/chiba/2099-02.json",
                                      "03/tokyo/2099-01.json", "03/chiba/2099-01.json"]
    routes = {wf.url(t.point, t.year, t.month, CFG_SMALL): FakeResponse(200, make_forecast(t.year, t.month))
              for t in tasks}
    results = wf.run(FakeSession(routes), tasks, CFG_SMALL, 10, tmp_path, pause=0, now=NOW,
                     check_month=fc.check_month, month_path=fc.month_path)
    assert wf.summarize(results) == {"new": 4}
    assert fc.month_path("03", "chiba", 2099, 1, tmp_path).read_bytes() == make_forecast(2099, 1)
    # a year later nothing is due again: a forecast is asked for once
    later = dt.date(2100, 3, 5)
    cfg = {**CFG_SMALL, "first_month": "2099-01"}
    due = wf.plan([POINT, OTHER], cfg, later, tmp_path, month_path=fc.month_path)
    assert not any(t.reason == "recheck" for t in due)
    assert not any(t.key.endswith(("2099-01.json", "2099-02.json")) for t in due)


def test_run_does_not_write_a_failing_forecast(tmp_path):
    (t,) = wf.plan([POINT], {**CFG_SMALL, "first_month": "2099-02"}, TODAY, tmp_path, manifest={},
                   month_path=fc.month_path)
    bad = make_forecast(2099, 2, leads=(1,))
    (r,) = wf.run(FakeSession({wf.url(POINT, 2099, 2, CFG_SMALL): FakeResponse(200, bad)}), [t], CFG_SMALL, 1,
                  tmp_path, pause=0, now=NOW, check_month=fc.check_month, month_path=fc.month_path)
    assert r.status == "error" and "previous_day2" in r.error
    assert not fc.month_path("03", "tokyo", 2099, 2, tmp_path).exists()
    assert wf.read_manifest(tmp_path)["03/tokyo/2099-02.json"]["ok"] is False


# ---------------------------------------------------------------- report & cli

def test_report_shows_the_rule_coverage_and_checks(tmp_path):
    p = fc.month_path("03", "tokyo", 2099, 2, tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(make_forecast(2099, 2))
    q = fc.month_path("03", "chiba", 2099, 2, tmp_path)
    q.parent.mkdir(parents=True)
    q.write_bytes(make_forecast(2099, 2, drop_hour=0))
    text = fr.build(TODAY, raw=tmp_path, points=[POINT, OTHER], cfg=CFG_SMALL, budget=300)
    assert text.startswith("# weather: archived forecasts")
    assert "| 01:00 – 12:00 | 1 day(s) before |" in text and "| 13:00 – 24:00 | 2 day(s) before |" in text
    assert "point-months on disk: **2 of 4**" in text and "1 passing" in text
    assert "**1 file(s) fail**" in text and "03/chiba/2099-02.json" in text


def test_cli_forecast_plan_and_report_need_no_network(tmp_path, capsys):
    out = tmp_path / "FORECASTS.md"
    assert cli.main(["--kind", "forecast", "--plan", "--area", "01", "--raw", str(tmp_path),
                     "--report", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "point-month(s) due" in printed and "first: 01/hokkaido/" in printed
    assert out.read_text().startswith("# weather: archived forecasts")


def test_committed_forecasts_report_is_current():
    """data/weather/FORECASTS.md is what --report writes for what's on disk."""
    text = (wp.ROOT / "data" / "weather" / "FORECASTS.md").read_text(encoding="utf-8")
    assert "## the cut-off" in text and "1 day(s) before" in text
    assert "lag is an assumption" in text


def test_tidy_values_match_the_observed_column_names():
    assert fc.VALUE_COLUMNS == wpp.VALUE_COLUMNS
    assert Path(fc.RAW).relative_to(wp.ROOT).as_posix() == "data/weather/raw/forecast"
