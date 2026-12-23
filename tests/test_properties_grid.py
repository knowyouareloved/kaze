"""Property-based tests for the grid readers and for time (v2).

An example-based test says "this file gives this table". A property says what
must hold for *every* file, and Hypothesis looks for one where it doesn't,
then shrinks it to the smallest. Every file here is SYNTHETIC and made up on
the spot.

Bugs these tests found are kept as plain examples at the bottom, so they stay
fixed even if the search never lands on them again.

Look further than CI does:

    HYPOTHESIS_PROFILE=explore python -m pytest tests/test_properties_grid.py
"""
from __future__ import annotations

import calendar
import datetime as dt
import math
from dataclasses import dataclass

import pandas as pd
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from test_grid_legacy import make_legacy_csv
from test_grid_parse import HEADER_20, HEADER_22, make_csv

from kaze.grid import fetch as gf
from kaze.grid import legacy
from kaze.grid import parse as gp

JST = "Asia/Tokyo"
# month ends, year ends and leap days are not special-cased: any month of any year will do
months = st.tuples(st.integers(1990, 2120), st.integers(1, 12))
megawatts = st.one_of(st.integers(-99_999, 99_999).map(str), st.just(""), st.just(" "),
                      st.floats(-1e5, 1e5, allow_nan=False).map(lambda x: f"{x:.2f}"),
                      st.integers(1000, 99_999).map(lambda n: f'"{n:,}"'))


def value(cell: str) -> float:
    cell = cell.strip().strip('"').replace(",", "")
    return float(cell) if cell else math.nan


@dataclass
class File:
    """A SYNTHETIC monthly file and what it should be read as."""
    data: bytes
    area: str
    month: tuple[int, int]
    expected: list[tuple[dt.date, int, dict[str, float]]]


@st.composite
def monthly_files(draw) -> File:
    """Any layout the operators use: slot start or end, dates with or without
    slashes, UTF-8 (with a BOM or not) or Shift-JIS, CRLF, LF or bare CR."""
    area = draw(st.sampled_from(sorted(gp.AREA_TIME_LABEL)))
    y, m = draw(months)
    header = draw(st.sampled_from([HEADER_20, HEADER_22]))
    end = gp.AREA_TIME_LABEL[area] == "end"
    slashes = draw(st.booleans())
    last_day = calendar.monthrange(y, m)[1]
    slots = draw(st.lists(st.tuples(st.integers(1, last_day), st.integers(0, 47)), unique=True, min_size=1,
                          max_size=12))
    lines = [["単位[MW平均]", "", "", draw(st.sampled_from(["供給力(確報)", "供給力"]))], header]
    expected = []
    for d, slot in slots:
        cells = draw(st.lists(megawatts, min_size=len(header) - 2, max_size=len(header) - 2))
        minute = (slot + end) * 30
        date = f"{y}/{m}/{d}" if slashes else f"{y}{m:02d}{d:02d}"
        lines.append([date, f"{minute // 60}:{minute % 60:02d}", *cells])
        if any(c.strip() for c in cells):  # an all-blank row is a slot that hasn't happened yet
            row = {gp.column_name(gp._norm(h)): value(c) for h, c in zip(header[2:], cells, strict=True)}
            expected.append((dt.date(y, m, d), slot, row))
    text = draw(st.sampled_from(["\r\n", "\n", "\r"])).join(",".join(line) for line in lines)
    return File(text.encode(draw(st.sampled_from(["utf-8", "utf-8-sig", "cp932"]))), area, (y, m), expected)


@given(monthly_files())
def test_every_layout_reads_back_what_was_written(f):
    df = gp.parse_bytes(f.data, area=f.area, month=f.month)
    want = sorted(f.expected, key=lambda e: e[:2])
    assert list(zip(df["date"], df["slot"], strict=True)) == [e[:2] for e in want]
    flip = -1 if gp.AREA_INTERCONNECTOR_SIGN[f.area] == "import" else 1
    for got, (_, _, row) in zip(df.to_dict("records"), want, strict=True):
        for c in gp.VALUE_COLUMNS:
            x = row.get(c, math.nan) * (flip if c == "interconnector_mw" else 1)
            assert got[c] == x or (math.isnan(got[c]) and math.isnan(x)), c


@given(monthly_files())
def test_half_hours_are_half_hours_in_japan(f):
    """Japan has had no daylight saving since 1951, so a slot is always 30
    minutes after the one before and midnight is always at +09:00, also over
    a month end, a year end and 29 February."""
    df = gp.parse_bytes(f.data, area=f.area)
    for start, day, slot in zip(df["start"], df["date"], df["slot"], strict=True):
        assert start.utcoffset() == dt.timedelta(hours=9)
        assert start.date() == day and start.hour * 60 + start.minute == slot * 30
    minutes = df["date"].map(dt.date.toordinal) * 1440 + df["slot"] * 30
    assert ((df["start"] - df["start"].iloc[0]).dt.total_seconds() / 60 == minutes - minutes.iloc[0]).all() \
        if len(df) else True


@given(st.integers(0, 47))
def test_start_and_end_labels_name_the_same_half_hour(slot):
    text = lambda m: f"{m // 60}:{m % 60:02d}"
    assert gp.slot_from_time(text(slot * 30), "start") == gp.slot_from_time(text(slot * 30 + 30), "end") == slot


@given(st.integers(0, 99), st.integers(0, 99), st.sampled_from(["start", "end"]))
@example(0, 90, "start")
@example(0, 60, "end")
def test_only_48_texts_a_day_are_a_slot(hour, minute, label):
    end = label == "end"
    real = minute in (0, 30) and (end <= hour * 2 + minute // 30 <= 47 + end)
    if real:
        assert 0 <= gp.slot_from_time(f"{hour}:{minute:02d}", label) <= 47
    else:
        with pytest.raises(gp.ParseError):
            gp.slot_from_time(f"{hour}:{minute:02d}", label)


@given(st.dates(dt.date(1000, 1, 1)))
def test_both_date_styles_round_trip(day):
    assert gp.date_from_text(f"{day.year}{day.month:02d}{day.day:02d}") == day
    assert gp.date_from_text(f"{day.year}/{day.month}/{day.day}") == day


@given(st.text(max_size=12))
@example("1_000")
@example("nan")
@example("-Infinity")
def test_a_number_is_finite_or_refused(cell):
    try:
        x = gp.number(cell)
    except ValueError:
        return
    assert math.isfinite(x) or not cell.strip().replace(",", "").strip()


@given(st.lists(st.one_of(megawatts.map(lambda c: c.strip('"')), st.sampled_from(["x", "1_0", "nan", "1e400"])),
                min_size=1, max_size=20))
def test_the_fast_column_reader_is_the_slow_one(cells):
    values, bad = gp.number_column(cells)
    for k, cell in enumerate(cells):
        try:
            want = gp.number(cell)
        except ValueError:
            assert bad == k
            return
        assert values[k] == want or (math.isnan(values[k]) and math.isnan(want))
    assert bad is None


@given(st.data())
def test_the_error_named_is_the_first_one_in_the_file(data):
    lines = make_csv(days=1).decode("cp932").split("\r\n")[:-1]
    broken = data.draw(st.lists(st.tuples(st.integers(3, len(lines)), st.sampled_from([0, 1, 2, 7])), min_size=1,
                                max_size=4, unique=True))
    for row, col in broken:
        cells = lines[row - 1].split(",")
        cells[col] = "oops"
        lines[row - 1] = ",".join(cells)
    with pytest.raises(gp.ParseError) as e:
        gp.parse_bytes("\r\n".join(lines).encode("cp932"), area="09")
    row, col = min(broken)
    if any(c == 1 for _, c in broken):  # an unreadable TIME stops the start/end detection first
        assert "unexpected TIME" in str(e.value)
    else:
        assert f"row {row}: " in str(e.value)
        assert {0: "DATE", 2: "demand_mw", 7: "thermal_other_mw"}[col] in str(e.value)


def mutated(data, original: bytes) -> bytes:
    """Cut, overwrite or insert a few bytes, like a broken download would."""
    out = bytearray(original)
    for _ in range(data.draw(st.integers(1, 4))):
        at = data.draw(st.integers(0, len(out)))
        cut = data.draw(st.integers(0, 60))
        out[at:at + cut] = data.draw(st.one_of(st.binary(max_size=8), st.sampled_from([b"\r\n", b",", b'"', b"\x00"])))
    return bytes(out)


@given(st.data())
def test_a_damaged_file_is_read_or_refused_never_a_crash(data):
    """The store turns a ParseError into "this month isn't served" and keeps
    going. Any other exception would stop every area."""
    try:
        df = gp.parse_bytes(mutated(data, make_csv(days=1)), area="09")
    except gp.ParseError:
        return
    assert list(df.columns) == gp.OUTPUT_COLUMNS and df["slot"].between(0, 47).all()
    gp.validate(df)


@given(st.data())
def test_a_damaged_hourly_file_is_read_or_refused_never_a_crash(data):
    try:
        df = legacy.parse_bytes(mutated(data, make_legacy_csv(days=1)), area="03")
    except gp.ParseError:
        return
    assert list(df.columns) == legacy.HOURLY_COLUMNS
    legacy.validate(df)


@given(st.binary(max_size=300))
def test_any_bytes_at_all(data):
    for read in (lambda: gp.parse_bytes(data, area="09"), lambda: legacy.parse_bytes(data, area="03")):
        with pytest.raises(gp.ParseError):
            read()


# ---------------------------------------------------------------- hours from half hours

@given(st.lists(st.booleans(), min_size=48, max_size=48))
def test_an_hour_needs_both_halves(present):
    half = gp.parse_bytes(make_csv(days=1), area="09")
    kept = half[present]
    hourly = legacy.to_hourly(kept)
    want = [h for h in range(24) if present[2 * h] and present[2 * h + 1]]
    assert hourly["hour"].tolist() == want
    for h, solar in zip(hourly["hour"], hourly["solar_mw"], strict=True):
        assert solar == half["solar_mw"][[2 * h, 2 * h + 1]].mean()


# ---------------------------------------------------------------- months

@given(months, st.integers(0, 400))
def test_month_arithmetic(month, n):
    earlier = gf.months_before(month, n)
    run = gf.month_range(earlier, month)
    assert run[0] == earlier and run[-1] == month and len(run) == n + 1
    assert run == sorted(set(run)) and all(1 <= m <= 12 for _, m in run)
    assert gf.parse_month(f"{month[0]}-{month[1]:02d}") == month


@given(st.datetimes(dt.datetime(1960, 1, 1), dt.datetime(2100, 1, 1), timezones=st.timezones()))
def test_the_current_month_is_japans(now):
    japan = pd.Timestamp(now).tz_convert(JST)
    assert gf.current_month(now) == (japan.year, japan.month)


# ---------------------------------------------------------------- what the search found

def test_found_minutes_past_59_were_a_slot():
    # "0:90" was read as 1:30, "0:60" as 1:00
    with pytest.raises(gp.ParseError, match="unexpected TIME '0:90'"):
        gp.slot_from_time("0:90", "start")


@pytest.mark.parametrize("cell", ["nan", "inf", "-Infinity", "1_000"])
def test_found_python_number_spellings_were_values(cell):
    # "nan" became a silent gap, "inf" went into the store, "1_000" was 1000
    def tweak(row, day, slot):
        if slot == 5:
            row["原子力"] = cell
    with pytest.raises(gp.ParseError, match="row 8: nuclear_mw is not a number"):
        gp.parse_bytes(make_csv(days=1, tweak=tweak), area="09")


def test_found_a_file_in_man_kwh_failed_its_own_balance_check():
    # rounding to 10 MW is allowed when the unit is 万kWh; validate() used the
    # tolerance of a file in MWh, so the file parsed and was then thrown away
    def off(row, day, hour):
        row["合計"] = str(int(row["合計"]) + 1)
        row["東京エリア需要"] = row["合計"]
    df = legacy.parse_bytes(make_legacy_csv(unit="万kWh", tweak=off), area="03")
    assert (legacy.balance_residual(df).abs() > legacy.BALANCE_MW).any()
    assert legacy.validate(df).ok
    assert not legacy.validate(df, tol_mw=legacy.BALANCE_MW).ok
