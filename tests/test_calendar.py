"""Tests for kaze.calendar. The holiday list is the real one, committed under
data/calendar/raw/ (Cabinet Office); lists typed in here are SYNTHETIC. No network."""
import datetime as dt
import json
import math

import pandas as pd
import pytest

from kaze import calendar as kc
from kaze.grid.fetch import AREAS, FetchError

D = dt.date
HEAD = "国民の祝日・休日月日,国民の祝日・休日名称\r\n"


def synthetic(*lines, head=HEAD):
    return (head + "".join(f"{x}\r\n" for x in lines)).encode("cp932")


YEAR_2099 = ("2099/1/1,元日", "2099/11/23,勤労感謝の日")


def row(day, area=None):
    d = D.fromisoformat(day)
    return kc.days(d, d + dt.timedelta(days=1), area).iloc[0]


# ---------------------------------------------------------------- the official list

def test_list_covers_whole_years_from_the_backfill_to_the_end_of_the_project():
    lo, hi = kc.coverage()
    assert lo <= D(2016, 1, 1) and hi >= D(2027, 12, 31)


@pytest.mark.parametrize("day,name", [
    ("2026-01-01", "元日"), ("2026-02-23", "天皇誕生日"), ("2026-03-20", "春分の日"),
    ("2026-05-06", "休日"),        # 3 May is a sunday, 4 and 5 May are holidays, so the substitute is the 6th
    ("2026-09-22", "休日"),        # between two holidays (art. 3-3)
    ("2027-03-22", "休日"),        # spring equinox on a sunday
    ("2019-05-01", "休日（祝日扱い）"),   # the new emperor's accession
    ("2019-10-22", "休日（祝日扱い）"),   # his enthronement
    ("2018-12-23", "天皇誕生日"),   # the previous emperor's birthday
])
def test_known_holidays(day, name):
    assert kc.holidays()[D.fromisoformat(day)] == name


@pytest.mark.parametrize("day", [
    "2019-12-23",   # no emperor's birthday in 2019
    "2020-07-20", "2020-10-12",   # marine day and sports day moved for the olympics
    "2021-07-19", "2021-08-11", "2021-10-11",   # and again in 2021
    "2026-05-07", "2026-12-25"])
def test_known_working_days(day):
    r = row(day)
    assert not r.holiday and not r.day_off


def _law(year):
    """The holiday act worked out by hand, as a second opinion on the official list.
    Equinoxes use the usual approximation for 1980-2099. Not used outside tests."""
    def monday(month, n):
        first = D(year, month, 1)
        return first + dt.timedelta(days=(7 - first.weekday()) % 7 + 7 * (n - 1))

    def equinox(month, base):
        return D(year, month, int(base + 0.242194 * (year - 1980) - (year - 1980) // 4))

    days = {D(year, 1, 1), monday(1, 2), D(year, 2, 11), equinox(3, 20.8431), D(year, 4, 29), D(year, 5, 3),
            D(year, 5, 4), D(year, 5, 5), monday(7, 3), D(year, 8, 11), monday(9, 3), equinox(9, 23.2488),
            monday(10, 2), D(year, 11, 3), D(year, 11, 23)}
    if year <= 2018:
        days.add(D(year, 12, 23))
    if year >= 2020:
        days.add(D(year, 2, 23))
    if year == 2019:
        days |= {D(2019, 5, 1), D(2019, 10, 22)}
    if year == 2020:
        days = days - {monday(7, 3), D(2020, 8, 11), monday(10, 2)} | {D(2020, 7, 23), D(2020, 7, 24), D(2020, 8, 10)}
    if year == 2021:
        days = days - {monday(7, 3), D(2021, 8, 11), monday(10, 2)} | {D(2021, 7, 22), D(2021, 7, 23), D(2021, 8, 8)}
    one = dt.timedelta(days=1)
    extra = set()
    for d in days:
        if d.weekday() == 6:                        # art. 3-2
            s = d + one
            while s in days:
                s += one
            extra.add(s)
        if d + 2 * one in days and d + one not in days:   # art. 3-3
            extra.add(d + one)
    return days | extra


@pytest.mark.parametrize("year", range(2016, 2028))
def test_official_list_agrees_with_the_law_worked_out_by_hand(year):
    assert {d for d in kc.holidays() if d.year == year} == _law(year)


# ---------------------------------------------------------------- reading the list

def test_parse_synthetic_list():
    assert kc.parse_holidays(synthetic(*YEAR_2099)) == {D(2099, 1, 1): "元日", D(2099, 11, 23): "勤労感謝の日"}


@pytest.mark.parametrize("data,msg", [
    (b"", "empty"),
    (b"<html>maintenance</html>", "header"),
    (synthetic(*YEAR_2099, head="date,name\r\n"), "header"),
    (synthetic(), "no holidays"),
    (synthetic("2099/13/1,元日"), "line 2"),
    (synthetic("2099/1/1"), "line 2"),
    (synthetic("2099/1/1, "), "no name"),
    (synthetic("2099/1/1,元日", "2099/1/1,元日"), "comes after"),
    (synthetic("2099/1/1,元日"), "incomplete"),
    (synthetic("2097/1/1,元日", "2097/11/23,勤労感謝の日", *YEAR_2099), "year is missing"),
    ((HEAD + "2099/1/1,元日").encode("utf-8"), "header|Shift-JIS"),
])
def test_a_bad_list_is_refused(data, msg):
    with pytest.raises(kc.CalendarError, match=msg):
        kc.parse_holidays(data)


class FakeSession:
    def __init__(self, content, status=200):
        self.content, self.status_code = content, status

    def get(self, url, timeout=None, headers=None):
        assert url == kc.HOLIDAY_URL
        return self


def test_fetch_writes_only_changes_and_names_them(tmp_path):
    path = tmp_path / "list.csv"
    old = synthetic(*YEAR_2099)
    assert kc.fetch(FakeSession(old), path) == ("new", [])
    assert kc.fetch(FakeSession(old), path) == ("unchanged", [])
    new = synthetic(YEAR_2099[0], "2099/2/2,SYNTHETIC", YEAR_2099[1])
    assert kc.fetch(FakeSession(new), path) == ("changed", ["2099-02-02: - -> SYNTHETIC"])
    assert path.read_bytes() == new


def test_fetch_keeps_the_old_file_when_the_new_one_is_bad_or_shorter(tmp_path):
    path = tmp_path / "list.csv"
    good = synthetic("2098/1/1,元日", "2098/11/23,勤労感謝の日", *YEAR_2099)
    path.write_bytes(good)
    with pytest.raises(FetchError):
        kc.fetch(FakeSession(b"<html>,</html>"), path)
    with pytest.raises(FetchError):
        kc.fetch(FakeSession(b"", 404), path)
    with pytest.raises(kc.CalendarError, match="ends 2098"):
        kc.fetch(FakeSession(synthetic("2098/1/1,元日", "2098/11/23,勤労感謝の日")), path)
    assert path.read_bytes() == good


# ---------------------------------------------------------------- day features

@pytest.mark.parametrize("year,first,last", [
    (2019, D(2019, 4, 27), D(2019, 5, 6)),    # the ten-day one
    (2024, D(2024, 4, 27), D(2024, 5, 6)),
    (2025, D(2025, 4, 29), D(2025, 5, 6)),
    (2026, D(2026, 4, 29), D(2026, 5, 6)),
    (2027, D(2027, 4, 29), D(2027, 5, 5))])
def test_golden_week(year, first, last):
    assert kc.golden_week(year) == (first, last)
    df = kc.days(D(year, 4, 1), D(year, 6, 1))
    inside = df.loc[df["golden_week"], "date"]
    assert (inside.min(), inside.max(), len(inside)) == (first, last, (last - first).days + 1)


def test_golden_week_2019_was_ten_days_off_in_a_row():
    df = kc.days("2019-04-26", "2019-05-08")
    assert list(df["days_off_run"]) == [0] + [10] * 10 + [0]


def test_new_year_crosses_the_year_and_the_run_is_seen_from_any_range():
    df = kc.days("2026-12-28", "2027-01-05")
    assert list(df["new_year"]) == [False] + [True] * 6 + [False]
    assert list(df["days_off_run"]) == [0] + [6] * 6 + [0]   # tuesday 29 dec to sunday 3 jan
    assert row("2027-01-01").days_off_run == 6   # one day asked for, same answer


def test_the_last_covered_day_still_knows_its_run():
    last = kc.coverage()[1]
    r = row(last.isoformat())
    assert r.next_day_off and r.days_off_run >= 6


def test_obon_is_not_a_day_off_but_makes_bridges():
    df = kc.days("2026-08-07", "2026-08-19").set_index("date")
    assert [d.day for d in df.index[df["obon"]]] == [13, 14, 15, 16]
    assert not df.loc[D(2026, 8, 13), "day_off"]
    # monday the 10th (sunday | mountain day) and wednesday the 12th (mountain day | obon)
    assert [d.day for d in df.index[df["bridge"]]] == [10, 12]


def test_neighbours_and_weekday():
    fri, sat, sun, mon = (row(f"2026-06-{d:02d}") for d in (5, 6, 7, 8))
    assert [r.dow for r in (fri, sat, sun, mon)] == [4, 5, 6, 0]
    assert fri.next_day_off and not fri.prev_day_off and not fri.day_off
    assert mon.prev_day_off and not mon.next_day_off
    assert sat.days_off_run == sun.days_off_run == 2


def test_past_the_list_is_an_error_not_a_working_day():
    _, hi = kc.coverage()
    with pytest.raises(kc.CoverageError, match="--fetch"):
        kc.days(hi, hi + dt.timedelta(days=2))
    with pytest.raises(kc.CoverageError):
        kc.days("1954-12-31", "1955-01-02")
    with pytest.raises(ValueError, match="empty"):
        kc.days("2026-01-02", "2026-01-02")


# ---------------------------------------------------------------- school breaks

@pytest.mark.parametrize("area,day,expected", [
    ("09", "2026-07-21", 0.0), ("09", "2026-07-22", 1.0), ("09", "2026-08-26", 1.0), ("09", "2026-08-27", 0.0),
    ("09", "2026-12-31", 1.0), ("09", "2027-01-06", 1.0), ("09", "2027-01-07", 0.0),   # over new year
    ("02", "2026-08-25", 0.0), ("05", "2026-08-25", 1.0),   # tohoku goes back a week earlier
    ("01", "2026-03-26", 1.0), ("01", "2026-06-01", 0.0),
])
def test_school_breaks(area, day, expected):
    assert row(day, area).school_break == expected


@pytest.mark.parametrize("area,day", [
    ("01", "2026-08-01"), ("01", "2027-01-20"),   # hokkaido: each school picks 25 days in a window
    ("10", "2026-08-01"),                         # okinawa: nothing documented
    ("09", "2020-08-01"),                         # covid
    (None, "2026-08-01")])                        # no area asked for
def test_undocumented_school_dates_are_missing_not_guessed(area, day):
    assert math.isnan(row(day, area).school_break)


def test_unknown_area():
    with pytest.raises(ValueError, match="unknown area"):
        kc.days("2026-01-01", "2026-01-02", "11")


def test_every_area_is_listed_and_every_rule_has_a_source():
    cfg = json.loads(kc.SCHOOL_JSON.read_text(encoding="utf-8"))
    assert sorted(cfg["areas"]) == sorted(AREAS)
    for area, rule in cfg["areas"].items():
        if rule is None:
            continue
        assert rule["url"].startswith("https://") and rule["read_on"] and rule["text"]
        for spans in (rule["breaks"], rule.get("undated", {})):
            for a, b in spans.values():
                for md in (a, b):
                    D.fromisoformat(f"2024-{md}")   # a real month and day
        assert set(rule["breaks"]) | set(rule.get("undated", {})) == {"summer", "winter", "spring"}


def test_sources_are_cited():
    src = json.loads((kc.CAL_DIR / "sources.json").read_text(encoding="utf-8"))
    assert src["holidays"]["url"] == kc.HOLIDAY_URL and src["holidays"]["credit"]
    for key in ("holiday_act", "new_year", "obon"):
        assert src[key]["url"].startswith("https://")


# ---------------------------------------------------------------- half hours

def test_slots_use_the_date_in_japan():
    start = pd.Series(pd.to_datetime(["2025-12-31T14:30Z", "2025-12-31T15:00Z"]), index=[7, 3])
    out = kc.for_slots(start)
    assert list(out.index) == [7, 3] and list(out.columns) == kc.FEATURES
    assert list(out["holiday"]) == [False, True]   # 23:30 on the 31st, 0:00 on new year's day


def test_slots_repeat_the_day_48_times_and_keep_the_order():
    start = pd.Series(pd.date_range("2026-05-02", periods=96, freq="30min", tz=kc.TZ))[::-1]
    out = kc.for_slots(start, "09")
    assert out.index.equals(start.index)
    assert list(out["dow"]) == [6] * 48 + [5] * 48


def test_slots_refuse_naive_or_missing_times():
    with pytest.raises(ValueError, match="timezone"):
        kc.for_slots(pd.Series(pd.to_datetime(["2026-01-01"])))
    with pytest.raises(ValueError, match="missing"):
        kc.for_slots(pd.Series(pd.to_datetime(["2026-01-01", None])).dt.tz_localize(kc.TZ))


def test_no_slots():
    empty = pd.Series([], dtype=f"datetime64[ns, {kc.TZ}]")
    assert list(kc.for_slots(empty).columns) == kc.FEATURES


# ---------------------------------------------------------------- the report

def test_demand_by_kind_recovers_a_planted_effect():
    cal = kc.days("2026-04-01", "2026-09-01")
    effect = {"working day": 1.0, "saturday": 0.9, "sunday": 0.8, "obon weekday": 0.7}
    demand = [1000 * effect.get(kc.kind(r), 0.85) for r in cal.itertuples()]   # SYNTHETIC
    out = kc.demand_by_kind(pd.DataFrame({"date": cal["date"], "demand_mw": demand}), cal)
    for name, ratio in effect.items():
        assert out.loc[name, "median"] == pytest.approx(ratio)
    assert out.loc["obon weekday", "count"] == 2   # thursday 13 and friday 14
    assert set(out.index) <= set(kc.KINDS) | {"working day"}


def test_kind_takes_the_most_specific_label():
    assert kc.kind(row("2026-01-01")) == "new year"
    assert kc.kind(row("2026-05-03")) == "sunday"
    assert kc.kind(row("2026-05-04")) == "weekday holiday"
    assert kc.kind(row("2026-05-01")) == "golden week, working day"
    assert kc.kind(row("2026-08-12")) == "bridge day"
    assert kc.kind(row("2026-06-03")) == "working day"
