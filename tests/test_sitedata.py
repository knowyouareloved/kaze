"""Tests for kaze.sitedata, the half hours behind the day explorer.

The tables are SYNTHETIC (the made-up file from test_grid_parse) except in the
last tests, which read the committed files in site/data/."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_grid_parse import make_csv

from kaze import sitedata as sd
from kaze.grid import parse as gp

DAYS = sd.OUT / "days"


def table(days: int = 3) -> pd.DataFrame:
    """SYNTHETIC tidy half hours for Kyushu, from 1 january 2099."""
    return gp.parse_bytes(make_csv(days=days), area="09")


def made_up_days(start: str, end: str, solar: float = 100.0, off: float = 0.0) -> pd.DataFrame:
    """SYNTHETIC: every half hour the same, for the date arithmetic."""
    when = pd.date_range(start, end, freq="30min", tz="Asia/Tokyo", inclusive="left")
    return sd.daily(pd.DataFrame({"start": when, "solar": solar, "solar_off": off}))


# --- steps ---

def test_steps_and_back():
    values = [7806, 7892, None, 7956, 0, -5]
    assert sd.steps(values) == [7806, 86, None, 64, -7956, -5]
    assert sd.undo_steps(sd.steps(values)) == values


def test_the_file_gives_back_every_half_hour():
    df = table()
    _, _, months = sd.area_files("09", "Kyushu", df)
    (content,) = months.values()
    for name, cols in sd.SERIES.items():
        want = df[cols].sum(axis=1, min_count=1).round()
        if want.isna().all():
            assert name not in content["series"]
            continue
        got = pd.Series(sd.undo_steps(content["series"][name]), dtype="float64")
        np.testing.assert_array_equal(got.to_numpy(), want.to_numpy())


def test_a_blank_column_is_left_out_and_a_blank_cell_is_null():
    df = table(1)
    df["battery_mw"] = np.nan
    df.loc[3, "wind_mw"] = np.nan
    _, _, months = sd.area_files("09", "Kyushu", df)
    series = next(iter(months.values()))["series"]
    assert "battery" not in series
    assert series["wind"][3] is None


def test_a_missing_half_hour_is_an_error_not_a_shift():
    with pytest.raises(ValueError, match="area 09, 2099-01: expected the half hour"):
        sd.area_files("09", "Kyushu", table().drop(index=10))


# --- days ---

def test_daily_is_energy_not_power():
    d = made_up_days("2025-04-01", "2025-04-03", solar=100, off=20)
    assert list(d["slots"]) == [48, 48]
    assert list(d["solar"]) == [2400.0, 2400.0]     # 100 MW for 24 h
    assert list(d["off"]) == [480.0, 480.0]
    assert list(d["peak"]) == [20.0, 20.0]


def test_record_is_the_biggest_half_hour():
    t = sd.series_table(table())
    t.loc[70, "solar_off"] = 9999
    assert sd.record(t) == {"day": "2099-01-02", "slot": 22, "solar_off_mw": 9999, "solar_mw": int(t.loc[70, "solar"])}
    t["solar_off"] = 0
    t.loc[25, "solar"] = 9999
    assert sd.record(t)["slot"] == 25               # nothing switched off: the sunniest


def test_same_days_compares_the_same_part_of_each_year():
    d = pd.concat([made_up_days("2024-04-01", "2025-04-01", off=0),
                   made_up_days("2025-04-01", "2025-06-11", off=100)])
    d = pd.concat([d, made_up_days("2025-06-11", "2025-06-11 05:00")])     # today, not over yet
    got = sd.same_days(d)
    assert [(r["fiscal_year"], r["to"], r["days"], r["rate"]) for r in got] == [
        (2024, "2024-06-10", 71, 0.0), (2025, "2025-06-10", 71, 0.5)]


def test_same_days_skips_a_year_that_starts_late_and_survives_29_february():
    d = made_up_days("2026-04-10", "2028-03-01")    # data starts after 1 april 2026, ends 29 feb 2028
    assert [(r["fiscal_year"], r["to"]) for r in sd.same_days(d)] == [(2027, "2028-02-29")]
    d = made_up_days("2026-04-01", "2028-03-01")
    assert [(r["fiscal_year"], r["to"]) for r in sd.same_days(d)] == [(2026, "2027-02-28"), (2027, "2028-02-29")]


def test_holidays_are_the_weekday_ones():
    got = sd.holidays(dt.date(2026, 5, 1), dt.date(2026, 5, 7))
    assert got == {"2026-05-04": "みどりの日", "2026-05-05": "こどもの日", "2026-05-06": "休日"}


# --- everything together ---

def inputs() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in (sd.LEDGER, sd.REVISIONS, sd.FINALITY)]


def test_trust_lists_only_the_months_whose_total_moved():
    ledger, revisions, finality = inputs()
    month = {"area": "04", "file": "eria_jukyu_209811_04.csv", "days_after_month_end": [2, 11],
             "curtailed_mwh_before": 1520.5, "curtailed_mwh_after": 1424.5}
    other = {**month, "area": "07", "curtailed_mwh_after": 1520.5}      # corrected, but nothing about curtailment
    got = sd.trust(ledger, revisions, {**finality, "closed_months": [month, other]})["revisions"]
    assert got["corrected_months"] == [
        {"area": "04", "month": "2098-11", "days_after": [2, 11], "mwh_before": 1520, "mwh_after": 1424}]
    assert sd.jst_date("2026-12-08T19:47:00+00:00") == "2026-12-09"     # a fetch in the evening is the next day in japan


def test_an_unreadable_area_is_left_out_instead_of_stopping_the_page(tmp_path, monkeypatch, capsys):
    from kaze import data
    asked = []
    monkeypatch.setattr(data, "build", lambda: None)
    monkeypatch.setattr(data, "areas", lambda: {"01": "a file didn't parse", "09": None})
    monkeypatch.setattr(data, "load", lambda area, refresh: asked.append(area) or table())
    monkeypatch.setattr(sd, "holidays", lambda first, last: {})
    assert sd.main(["--out", str(tmp_path)]) == 0
    assert asked == ["09"] and "area 01 left out: a file didn't parse" in capsys.readouterr().out
    assert list(json.loads((tmp_path / "days" / "index.json").read_text(encoding="utf-8"))["areas"]) == ["09"]


def test_build_is_repeatable_and_writes_only_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "holidays", lambda first, last: {})     # the list ends before 2099
    files = sd.build({"09": table()}, {"09": "Kyushu"}, *inputs())
    assert files == sd.build({"09": table()}, {"09": "Kyushu"}, *inputs())
    assert set(files) == {"days/index.json", "days/09/index.json", "days/09/2099-01.json", "days/record.svg", "trust.json"}
    path = tmp_path / "a" / "b.json"
    assert sd._write(path, "x") and not sd._write(path, "x") and sd._write(path, "y")
    with pytest.raises(ValueError, match="no areas"):
        sd.build({}, {}, *inputs())


def test_picture_says_the_same_as_the_data():
    t = sd.series_table(table(1))
    svg = sd.record_svg("Kyushu", "2099-01-01", t)
    title = re.search(r"<title>(.*)</title>", svg).group(1)
    delivered, off = t["solar"].sum() / 2000, t["solar_off"].sum() / 2000
    assert title == f"Kyushu, 1 january 2099: {delivered:.1f} GWh of solar delivered, {off:.1f} GWh switched off"
    assert "<script" not in svg and "href" not in svg


# --- the committed files ---

def committed(path: str) -> dict:
    return json.loads((DAYS / path).read_text(encoding="utf-8"))


def test_committed_calendar_matches_the_ledger():
    """The day files and the day 07 ledger come from the same half hours, so a
    fiscal year that is over has to have the same energy in both."""
    ledger = inputs()[0]
    for code, entry in committed("index.json")["areas"].items():
        index = committed(f"{code}/index.json")
        first = dt.date.fromisoformat(index["first"])
        off: dict[int, float] = {}
        for i, mwh in enumerate(index["solar_off_mwh"]):
            year = sd.fiscal_year(first + dt.timedelta(days=i))
            off[year] = off.get(year, 0) + mwh
        for row in ledger["areas"][code]["by_fiscal_year"]:
            if row["complete"]:
                # each day is rounded to a MWh, so a year may be off by half of its days
                assert off[row["fiscal_year"]] == pytest.approx(row["solar_curtailed_mwh"], abs=183), (code, row["fiscal_year"])
        assert entry["name"] == ledger["areas"][code]["name"]


def test_committed_day_files_add_up_to_the_calendar():
    index = committed("index.json")
    code, rec = index["default_area"], index["areas"][index["default_area"]]["record"]
    month = committed(f"{code}/{rec['day'][:7]}.json")
    at = (int(rec["day"][8:]) - 1) * 48
    off = sd.undo_steps(month["series"]["solar_off"])[at:at + 48]
    assert max(off) == off[rec["slot"]] == rec["solar_off_mw"]
    area = committed(f"{code}/index.json")
    i = (dt.date.fromisoformat(rec["day"]) - dt.date.fromisoformat(area["first"])).days
    assert area["solar_off_mwh"][i] == round(sum(off) / 2) and area["peak_off_mw"][i] == max(off)


def test_every_month_of_every_area_has_its_file():
    for code, entry in committed("index.json")["areas"].items():
        months = [str(p) for p in pd.period_range(entry["first"][:7], entry["last"][:7], freq="M")]
        assert [p.stem for p in sorted((DAYS / code).glob("2*.json"))] == months


def test_size_budget():
    """What a visitor downloads. Over the wire GitHub Pages sends gzip."""
    def kb(path: Path) -> float:
        return len(gzip.compress(path.read_bytes(), 6)) / 1000

    months = [p for p in DAYS.glob("*/2*.json")]
    assert max(kb(p) for p in months) < 30
    assert max(kb(p) for p in DAYS.glob("*/index.json")) < 12
    assert kb(DAYS / "index.json") < 6
    assert sum(p.stat().st_size for p in months) < 100_000 * len(months)
