"""Property-based tests for the weather readers and the forecast cut-off (v2).

The cut-off is the rule that keeps the future out of kaze's models: at the
issue time a model may only see values that were already published. It is
tested against the definition written out in the slowest, plainest way, and by
changing everything a model must not know and looking for a difference.

All weather here is SYNTHETIC. `HYPOTHESIS_PROFILE=explore` searches further.
"""
from __future__ import annotations

import datetime as dt
import json
import math

import pandas as pd
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from test_weather import CFG as OBS_CFG
from test_weather import make_observed
from test_weather_forecast import make_forecast

from kaze.weather import fetch as wf
from kaze.weather import forecast as fc
from kaze.weather import parse as wpp
from kaze.weather import points as wp

JST = "Asia/Tokyo"
CFG = fc.load_config()
HOUR = pd.Timedelta(hours=1)
POINT = wp.Point("tokyo", "Tokyo", 35.69, 139.69, "03")

instants = st.datetimes(dt.datetime(2098, 12, 25), dt.datetime(2099, 1, 10), timezones=st.timezones())
configs = st.builds(lambda leads, lag, hour: {**CFG, "leads": sorted(leads), "publish_lag_hours": lag,
                                              "issue_hour_jst": hour},
                    st.sets(st.integers(1, 5), min_size=1), st.floats(0, 30).map(lambda x: round(x * 2) / 2),
                    st.integers(0, 23))


@st.composite
def forecasts(draw) -> tuple[pd.DataFrame, dict]:
    """A SYNTHETIC forecast table around a new year: some hours, some leads, some gaps."""
    cfg = draw(configs)
    first = pd.Timestamp("2098-12-30", tz=JST)
    rows = []
    for h in draw(st.sets(st.integers(0, 72), min_size=1, max_size=12)):
        for point in ("a", "b")[:draw(st.integers(1, 2))]:
            for lead in cfg["leads"]:
                t = first + h * HOUR
                gap = draw(st.integers(0, 5)) == 0
                rows.append({"time": t, "area": "03", "point": point, "model": "SYNTHETIC", "lead_days": lead,
                             **dict.fromkeys(fc.VALUE_COLUMNS, math.nan if gap else float(1000 * lead + h)),
                             "available_by": fc.available_by(t, lead, cfg), "source_file": "SYNTHETIC"})
    return pd.DataFrame(rows)[fc.FC_COLUMNS], cfg


def by_hand(df: pd.DataFrame, issue: pd.Timestamp) -> dict:
    """The rule in words: for each point and hour, of the complete values
    already published at `issue`, the one from the shortest lead."""
    best: dict = {}
    for r in df.to_dict("records"):
        published = r["time"] - pd.Timedelta(days=r["lead_days"])
        assert r["available_by"] >= published              # known no earlier than it was forecast
        if r["available_by"] > issue or math.isnan(r["ghi_wm2"]):
            continue
        key = (r["point"], r["time"])
        if key not in best or r["lead_days"] < best[key]:
            best[key] = r["lead_days"]
    return best


# ---------------------------------------------------------------- the cut-off

@given(forecasts(), instants)
def test_as_of_is_the_rule_written_out_by_hand(table, issue):
    df, _ = table
    seen = fc.as_of(df, issue)
    got = {(r["point"], r["time"]): r["lead_days"] for r in seen.to_dict("records")}
    assert got == by_hand(df, pd.Timestamp(issue)) and len(seen) == len(got)


@given(forecasts(), instants, st.floats(-1e6, 1e6))
def test_nothing_published_later_can_change_what_a_model_sees(table, issue, poison):
    df, _ = table
    later = df["available_by"] > pd.Timestamp(issue)
    poisoned = df.copy()
    poisoned.loc[later, fc.VALUE_COLUMNS] = poison
    pd.testing.assert_frame_equal(fc.as_of(df, issue), fc.as_of(poisoned, issue))
    pd.testing.assert_frame_equal(fc.as_of(df, issue), fc.as_of(df[~later], issue))


@given(forecasts(), instants, st.timedeltas(dt.timedelta(0), dt.timedelta(days=3)))
def test_waiting_never_loses_an_hour_or_makes_it_staler(table, issue, wait):
    df, _ = table
    lead = lambda t: {(r["point"], r["time"]): r["lead_days"] for r in fc.as_of(df, t).to_dict("records")}
    now, later = lead(issue), lead(issue + wait)
    assert now.keys() <= later.keys() and all(later[k] <= now[k] for k in now)


@given(forecasts(), instants, st.sampled_from(["UTC", "America/New_York", "Asia/Kolkata"]))
def test_the_cut_off_is_a_moment_not_a_clock_reading(table, issue, zone):
    df, _ = table
    pd.testing.assert_frame_equal(fc.as_of(df, issue), fc.as_of(df, pd.Timestamp(issue).tz_convert(zone)))


@given(configs, st.dates(dt.date(2098, 1, 1), dt.date(2100, 12, 31)))
def test_the_lead_rule_is_what_for_day_does(cfg, day):
    """`lead_rule` is printed in the report; `for_day` is what a model gets."""
    lo, hi = fc.day_hours(day)
    hours = pd.date_range(lo + HOUR, hi, freq="h")
    df = pd.DataFrame([{"time": t, "area": "03", "point": "a", "model": "SYNTHETIC", "lead_days": n,
                        **dict.fromkeys(fc.VALUE_COLUMNS, 1.0), "available_by": fc.available_by(t, n, cfg),
                        "source_file": ""} for t in hours for n in cfg["leads"]])
    seen = fc.for_day(day, df=df, config=cfg)
    got = dict(zip(seen["time"], seen["lead_days"], strict=True))
    assert [(h, got.get(lo + h * HOUR)) for h in range(1, 25)] == fc.lead_rule(cfg)


@given(st.datetimes(dt.datetime(2098, 12, 28), dt.datetime(2099, 3, 2), timezones=st.timezones()))
@example(dt.datetime(2098, 12, 31, 15, 0, tzinfo=dt.UTC))
def test_a_day_is_a_japanese_day_whatever_the_zone(when):
    japan = pd.Timestamp(when).tz_convert(JST)
    lo, hi = fc.day_hours(when)
    assert lo <= japan < hi and hi - lo == pd.Timedelta(days=1)
    assert (lo.hour, lo.minute, lo.date()) == (0, 0, japan.date())
    issue = fc.issue_time(when, CFG)
    assert issue == fc.issue_time(japan.date(), CFG) and issue < lo


def test_found_a_utc_day_was_cut_at_nine_in_the_morning():
    # 15:00 UTC on 31 December is New Year's Day in Japan; day_hours() used to
    # answer 31 December 09:00 to 1 January 09:00, and issue_time() the 30th
    when = pd.Timestamp("2098-12-31 15:00", tz="UTC")
    assert fc.day_hours(when)[0] == pd.Timestamp("2099-01-01", tz=JST)
    assert fc.issue_time(when, CFG) == pd.Timestamp("2098-12-31 18:00", tz=JST)


def test_found_a_row_without_a_known_time_passed_the_leak_check():
    df = fc.parse_bytes(make_forecast(), "03", "tokyo", config=CFG).head(1)
    df.loc[0, "available_by"] = pd.NaT
    with pytest.raises(fc.LeakageError, match="1 forecast row"):
        fc.assert_known(df, "2199-01-01")


# ---------------------------------------------------------------- months

@given(st.dates(dt.date(1960, 1, 1), dt.date(2150, 1, 1)), st.integers(0, 70))
def test_the_last_closed_month_is_closed_and_the_next_one_is_not(today, delay):
    y, m = wf.last_closed_month(today, delay)
    nxt = (y + 1, 1) if m == 12 else (y, m + 1)
    wait = dt.timedelta(days=delay)
    assert wf.month_end(y, m) + wait <= today < wf.month_end(*nxt) + wait


@given(st.integers(1950, 2150), st.integers(1, 12))
def test_a_request_covers_exactly_its_month(year, month):
    url = wf.url(POINT, year, month, OBS_CFG)
    start, end = (dt.date.fromisoformat(url.split(f"{k}_date=")[1][:10]) for k in ("start", "end"))
    assert (start.year, start.month, start.day) == (year, month, 1)
    assert end + dt.timedelta(days=1) == wf.month_end(year, month)


# ---------------------------------------------------------------- bad responses

json_values = st.recursive(st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=5),
                           lambda x: st.lists(x, max_size=3) | st.dictionaries(st.text(max_size=5), x, max_size=3),
                           max_leaves=6)


@st.composite
def damaged(draw, response: bytes) -> bytes:
    """A real-looking response with one part replaced by some other JSON value."""
    raw = json.loads(response)
    keys = list(raw["hourly"])
    where = draw(st.sampled_from(["top", "series", "one value", "drop"]))
    key = draw(st.sampled_from(keys))
    if where == "top":
        raw[draw(st.sampled_from(["hourly", "hourly_units", "utc_offset_seconds", "latitude"]))] = draw(json_values)
    elif where == "series":
        raw["hourly"][key] = draw(json_values)
    elif where == "one value":
        raw["hourly"][key][draw(st.integers(0, 671))] = draw(json_values)
    else:
        del raw["hourly"][key][draw(st.integers(0, 671))]
    return json.dumps(raw).encode()


@pytest.mark.parametrize("module,response", [(wpp, make_observed()), (fc, make_forecast())],
                         ids=["observed", "forecast"])
@given(data=st.data())
def test_a_bad_response_is_a_report_never_a_crash(module, response, data):
    """The run asks for 400 months; one odd answer must cost one month."""
    rep = module.check_month(data.draw(damaged(response)), 2099, 2, "03", "tokyo")
    assert rep.ok or rep.errors


@pytest.mark.parametrize("module", [wpp, fc])
@given(data=st.binary(max_size=200) | json_values.map(lambda v: json.dumps(v).encode()))
def test_any_bytes_at_all(module, data):
    assert not module.check_month(data, 2099, 2, "03", "tokyo").ok


@pytest.mark.parametrize("value", ["abc", "5", True, [1], float("nan"), 10**400])
def test_found_a_value_that_is_no_number_stopped_the_whole_run(value):
    # float("abc") raised a plain ValueError past check_month, and the run
    # ended without saving its manifest. "5" and true were read as 5 and 1
    def odd(h):
        h["temperature_2m"][3] = value
    rep = wpp.check_month(make_observed(tweak=odd), 2099, 2)
    assert not rep.ok and ("isn't a number" in rep.errors[0] or "not JSON" in rep.errors[0])
