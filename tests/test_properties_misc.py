"""Property-based tests for the calendar, the note checker and the EDINET
reader (v2). Everything made up here is SYNTHETIC; the calendar uses the real
committed holiday list. `HYPOTHESIS_PROFILE=explore` searches further."""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from kaze import calendar as kc
from kaze import notes as kn
from kaze.edinet import parse as ep

ONE = dt.timedelta(days=1)
LAST = kc.coverage()[1]
dates = st.dates(dt.date(1955, 1, 1), LAST)
near_new_year = st.integers(1955, LAST.year - 1).flatmap(lambda y: st.dates(dt.date(y, 12, 20), dt.date(y + 1, 1, 12)))


# ---------------------------------------------------------------- calendar

def is_off(day: dt.date) -> bool:
    """A day off, straight from the definition in the module doc."""
    return (day.weekday() >= 5 or day in kc.holidays()
            or (day.month, day.day) in {(12, 29), (12, 30), (12, 31), (1, 1), (1, 2), (1, 3)})


@given(dates | near_new_year, st.sampled_from([None, "01", "03", "09"]))
def test_one_day_matches_the_definitions(day, area):
    row = kc.days(day, day + ONE, area).iloc[0]
    assert row["dow"] == day.weekday() and row["day_off"] == is_off(day)
    assert row["prev_day_off"] == is_off(day - ONE) and row["next_day_off"] == is_off(day + ONE)
    run = 0
    if is_off(day):
        first = last = day
        while is_off(first - ONE):
            first -= ONE
        while is_off(last + ONE):
            last += ONE
        run = (last - first).days + 1
    assert row["days_off_run"] == run
    assert not (row["bridge"] and row["day_off"])


@given(dates | near_new_year, st.integers(1, 40), st.integers(1, 40))
def test_a_range_doesnt_depend_on_where_it_is_cut(start, a, b):
    """Asking for two halves gives the same rows as asking for the whole, so
    a feature never depends on which other days were asked for with it."""
    mid, end = start + a * ONE, start + (a + b) * ONE
    if end - ONE > LAST:
        with pytest.raises(kc.CoverageError):
            kc.days(start, end, "03")
        return
    whole = kc.days(start, end, "03")
    halves = pd.concat([kc.days(start, mid, "03"), kc.days(mid, end, "03")], ignore_index=True)
    # pandas picks holiday_name's dtype from what's in the range; its values are compared
    names = [x.pop("holiday_name").fillna("").tolist() for x in (whole, halves)]
    assert names[0] == names[1]
    pd.testing.assert_frame_equal(whole, halves)


@given(st.datetimes(dt.datetime(2020, 1, 1), dt.datetime(2026, 12, 30), timezones=st.timezones()))
def test_a_slot_belongs_to_its_day_in_japan(when):
    start = pd.Series([pd.Timestamp(when).tz_convert("UTC")], index=[7])
    got = kc.for_slots(start, "09")
    japan = pd.Timestamp(when).tz_convert("Asia/Tokyo").date()
    want = kc.days(japan, japan + ONE, "09")[kc.FEATURES]
    assert got.index.tolist() == [7] and got.iloc[0].equals(want.iloc[0].rename(7))


# ---------------------------------------------------------------- numbers in notes

@given(st.integers(0, 9_999_999), st.integers(1, 99), st.sampled_from([" MW", " GWh of it", "%", " days off"]))
def test_no_number_with_decimals_hides(whole, part, unit):
    """Whatever it looks like (2024.5 is not a year), a typed number is reported."""
    text = f"{whole}.{part:02d}"
    assert kn.numbers_in(f"it was {text}{unit}.") == [text + ("%" if unit == "%" else "")]


@pytest.mark.parametrize("text,hidden", [("about 2024.5 MW", "2024.5"), ("a share of 0.2026", "0.2026"),
                                         ("17 may be switched off", "17"), ("from 1200-50 MW", "1200")])
def test_found_numbers_that_looked_like_dates(text, hidden):
    assert hidden in kn.numbers_in(text)


# ---------------------------------------------------------------- edinet

cells = st.text(st.characters(codec="utf-8", exclude_characters="\t\r\n\"\x00\ufeff", exclude_categories=["C", "Z"]),
                min_size=1, max_size=8)


@given(st.lists(st.tuples(cells, cells, cells, cells), max_size=4),
       st.sampled_from(["utf-16", "utf-16-le", "utf-8", "utf-8-sig"]))
def test_edinet_csv_reads_the_same_in_every_encoding(rows, encoding):
    lines = [["要素ID", "項目名", "コンテキストID", "単位", "値"], *([e, "x", c, u, v] for e, c, u, v in rows)]
    data = "\r\n".join("\t".join(line) for line in lines).encode(encoding)
    got = [(f.element, f.context, f.unit, f.raw) for f in ep.read_csv_bytes(data)]
    assert got == [tuple(x.strip() for x in r[:3]) + (r[3],) for r in rows]


@given(st.text(max_size=12), st.sampled_from([*ep.UNIT_SCALE, "", "株"]))
def test_edinet_number_is_finite_or_none(raw, unit):
    x = ep.Fact("e", "c", unit, raw).number()
    assert x is None or math.isfinite(x)


@pytest.mark.parametrize("raw", ["nan", "inf", "1_000", "1e999"])
def test_found_python_spellings_in_a_filing(raw):
    assert ep.Fact("e", "c", "円", raw).number() is None


def test_found_utf8_of_even_length_was_read_as_utf16():
    data = "要素ID\t項目名\tコンテキストID\t単位\t値\r\na\tb\tc\t円\t12\r\n".encode()
    data += b"" if len(data) % 2 == 0 else b"\n"
    assert [f.number() for f in ep.read_csv_bytes(data)] == [12.0]


def test_every_error_class_in_kaze_belongs_to_the_family():
    """So that `except KazeError` keeps the promise in kaze/errors.py."""
    import importlib
    import pkgutil

    import kaze
    from kaze.errors import KazeError
    found = {v for m in pkgutil.walk_packages(kaze.__path__, "kaze.") if not m.name.endswith("__main__")
             for v in vars(importlib.import_module(m.name)).values()
             if isinstance(v, type) and issubclass(v, Exception) and v.__module__.startswith("kaze")}
    assert len(found) > 8
    assert not [v.__qualname__ for v in found if not issubclass(v, KazeError)]
