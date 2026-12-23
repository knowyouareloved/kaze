"""Tests for kaze.grid.finality: survival curves for "when does a value stop
changing", checked against hand calculations and a simulation with a known answer.
The history itself is a small git repo of SYNTHETIC files, as in test_grid_revisions."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from test_grid_parse import make_csv
from test_grid_revisions import FEB, commit, edits, put, put_zip, raw  # noqa: F401

from kaze.grid import finality as gf
from kaze.grid import revisions as gr


def test_tally_follows_values_until_they_first_change():
    ages = np.array([0.5, 1.5, 2.5])
    v = np.array([[10, 10, 10], [10, 12, 12], [10, 10, 14], [np.nan, 10, 10], [10, np.nan, 11]], float)
    # 4 have a number at the start; one disappears before the second look and is no longer watched
    assert gf.tally(ages, v, 0) == [(0, 4, 3, 1), (4, 8, 2, 1)]
    assert gf.tally(ages, v, 0, tol=2) == [(0, 4, 3, 0), (4, 8, 3, 1)]
    assert gf.tally(ages, v, 3) == [] and gf.follow(ages, v, (3, 4)) == []


def test_every_age_in_a_group_is_its_own_start():
    """first seen on day 20, corrected on day 33: a start on day 20 alone would call it unchanged for 7 days"""
    ages = np.arange(20.0, 41.0)
    v = np.where(ages < 33, 5.0, 9.0)[None, :]
    assert gf.survival([[gf.tally(ages, v, 20)]], 7) == 1
    starts = gf.follow(ages, v, (15, 30))
    assert len(starts) == 11 and gf.survival([starts], 7) < 1
    assert gf.estimate([starts], 7, np.random.default_rng(0))["days"] == 1  # still one day of evidence


def test_two_looks_minutes_apart_are_still_two_looks():
    t = gf.tally(np.array([1.0, 1.01, 2.01]), np.array([[1, 2, 2], [1, 1, 3]], float), 1)
    assert t == [(0, 1, 2, 1), (1, 4, 1, 1)]


def test_survival_is_the_example_in_the_module_doc():
    """100 values, 10 change on the first day; only 50 of the 90 left are watched on, 5 change"""
    days = [[[(0, 4, 55, 5), (4, 8, 50, 5)]], [[(0, 4, 45, 5)]]]
    assert gf.survival(days, 2) == pytest.approx(0.9 * 0.9)


def test_a_change_in_a_long_gap_counts_for_the_part_inside_the_horizon():
    """1 of 10 changed somewhere in a 9-day gap: 7/9 of it falls in the first 7 days"""
    gap = [[[(0, 9 * gf.STEPS_PER_DAY, 10, 1)]]]
    assert gf.survival(gap, 7) == pytest.approx(1 - 0.1 * 7 / 9)
    assert gf.survival(gap, 9) == pytest.approx(0.9)


def test_nothing_watched_long_enough_gives_no_number():
    assert gf.survival([[[(0, 8, 48, 3)]]], 7) is None
    assert gf.estimate([[], [[(0, 8, 48, 3)]]], 7, np.random.default_rng(0)) is None


def test_no_change_seen_gives_the_rule_of_three_over_days_not_half_hours():
    watched = [[[(0, 28, 48, 0)]]] * 30
    e = gf.estimate(watched, 7, np.random.default_rng(0))
    assert (e["p"], e["low"], e["days"], e["days_changed"]) == (0, 0, 30, 0)
    assert e["high"] == pytest.approx(3 / 30, abs=0.006)  # 48 half hours a day don't make it 1440 pieces of evidence


def test_censoring_is_handled_where_a_simple_share_is_wrong():
    """a simulated operator that changes 8% of the values each day, watched for 1 to 12 days:
    the share of values seen to change is far too low, the survival curve is right"""
    rng = np.random.default_rng(1)
    hazard, tallies, seen, total = 0.08, [], 0, 0
    for _ in range(400):
        looks = int(rng.integers(1, 13))
        change_day = rng.geometric(hazard, 48)
        v = np.column_stack([(change_day <= d) * 1.0 for d in range(looks + 1)])
        tallies.append([gf.tally(np.arange(looks + 1.0), v, 0)])
        first_week = v[:, min(looks, 7)]
        seen, total = seen + first_week.sum(), total + 48
    truth = 1 - (1 - hazard) ** 7
    assert 1 - gf.survival(tallies, 7) == pytest.approx(truth, abs=0.01)
    assert seen / total < truth - 0.08


def test_the_interval_covers_the_truth_about_as_often_as_it_says():
    """days that change as a whole (all 48 half hours or none), true chance 20%"""
    rng, hits = np.random.default_rng(2), 0
    for _ in range(120):
        days = [[[(0, 28, 48, 48 * int(rng.random() < 0.2))]] for _ in range(60)]
        e = gf.estimate(days, 7, rng)
        hits += e["low"] <= 0.2 <= e["high"]
    assert hits / 120 >= 0.88


@pytest.mark.parametrize("events,exposure,upper", [(0, 1, 2.996), (0, 1000, 0.002996), (3, 1, 7.754)])
def test_poisson_upper_limit(events, exposure, upper):
    assert gf.poisson_upper(events, exposure) == pytest.approx(upper, rel=1e-3)  # textbook values


def test_final_from_needs_every_later_group_below_the_limit():
    def e(p, high, days=50):
        return {"p": p, "high": high, "days": days}
    ages = {"D+0": e(0.2, 0.3), "D+1": e(0.001, 0.04), "D+2": e(0.02, 0.05), "D+3 to 4": e(0.0, 0.009),
            "D+5 to 7": e(0.0, 0.008), "D+8 to 14": e(0.5, 0.9, days=2)}
    assert gf._final_from(ages) == {"best_guess": 3, "with_95_confidence": 3}  # the 2-day group isn't used
    assert gf._final_from({"D+0": e(0.2, 0.3)}) == {"best_guess": None, "with_95_confidence": None}


# ---------------------------------------------------------------- on a git history

def test_a_zip_is_a_look_when_it_was_packed(raw):  # noqa: F811
    """a zip packed on 3 march and a csv downloaded on 11 march are two looks eight days apart"""
    put_zip(raw, {FEB: make_csv(days=20, month=2, final=False)}, packed=(2099, 3, 3, 9, 0, 0))
    commit(raw, "2099-03-11T00:00:00+00:00")
    put(raw, make_csv(days=20, month=2, final=False, tweak=edits({(20, 23): {"太陽光発電実績": 50}})), FEB)
    commit(raw, "2099-03-11T00:10:00+00:00")
    hist = gr.history(raw)
    looks = gf.file_looks(hist[("09", FEB)], gf.looks_of("09", hist))
    assert [i for _, i in looks] == [0, 1] and looks[0][0] == pd.Timestamp("2099-03-03T00:00:00Z")


def test_a_month_seen_once_in_a_zip_is_not_counted_as_unchanged(raw):  # noqa: F811
    put_zip(raw, {FEB: make_csv(days=20, month=2, final=False)})
    commit(raw, "2099-03-11T00:00:00+00:00")
    rep = gf.build(raw)
    assert rep["older_files"]["zip_only_files"] == 1 and rep["older_files"]["files"] == 0


def test_report_counts_by_hand_and_is_reproducible(raw):  # noqa: F811
    rep = gf.build(raw)
    solar = rep["areas"]["09"]["columns"]["solar_mw"]
    assert (solar["changes"], solar["size_mw"]["max"], solar["lag_days"]["max"]) == (1, 7, 1)  # 3 jan, fixed on 4 jan
    demand = rep["areas"]["09"]["columns"]["demand_mw"]
    assert (demand["changes"], demand["lag_days"]["max"]) == (2, 5)  # and 1 jan, five days late
    assert rep == gf.build(raw)
    md = gf.report_md(rep)
    assert "not shown yet" in md and "[" in md  # three looks can't show anything is final
    assert gf.chart_svg(rep).startswith("<svg")


def test_a_day_without_new_bytes_is_not_a_look(raw):  # noqa: F811
    """another area's commit doesn't prove this area's server answered"""
    put(raw, make_csv(days=3), "eria_jukyu_209901_08.csv", "08")
    commit(raw, "2099-01-20T00:00:00+00:00")
    assert len(gf.looks_of("09", gr.history(raw))) == 3


def test_a_closed_month_that_is_corrected_shows_its_new_total(raw):  # noqa: F811
    """january is over; on 20 february every hydro value and one curtailment value change"""
    def cut(mw, hydro=0):
        def tweak(row, d, s):
            row["太陽光出力制御量"] = str(mw if (d, s) == (5, 24) else 0)
            row["水力"], row["合計"], row["エリア需要"] = (str(int(row[c]) + hydro) for c in ("水力", "合計", "エリア需要"))
        return tweak
    put(raw, make_csv(days=31, final=False, tweak=cut(40)))
    commit(raw, "2099-02-03T00:00:00+00:00")
    assert gf.build(raw)["closed_months"] == []  # the month's own growth isn't a correction
    put(raw, make_csv(days=31, final=False, tweak=cut(100, hydro=2)))
    commit(raw, "2099-02-20T00:00:00+00:00")
    rep = gf.build(raw)
    m, = rep["closed_months"]
    assert (m["days_after_month_end"], m["slots_changed"], m["slots"]) == ([3, 20], 31 * 48, 31 * 48)
    assert (m["curtailed_mwh_before"], m["curtailed_mwh_after"], m["max_column"]) == (20, 50, "solar_curtailed_mw")
    assert "| 3 to 20 days | 1,488 of 1,488 |" in gf.report_md(rep) and "20 → 50" in gf.report_md(rep)


def test_main_writes_the_three_files(raw, tmp_path, capsys):  # noqa: F811
    out = [tmp_path / n for n in ("f.json", "F.md", "f.svg")]
    assert gf.main(["--raw", str(raw), "--out-json", str(out[0]), "--out-md", str(out[1]), "--out-svg", str(out[2])]) == 0
    assert json.loads(out[0].read_text(encoding="utf-8")) == gf.build(raw)
    assert "D+2" in capsys.readouterr().out
