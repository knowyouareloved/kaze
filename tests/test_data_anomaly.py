"""Tests for kaze.data.anomaly and its fault-injection evaluation.

`synthetic()` builds a SYNTHETIC grid table (smooth daily curves plus small seeded
noise, areas 01-09 with exports that cancel out); each test plants one thing and
looks for it. The last tests read the committed files."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from kaze import sun
from kaze.data import anomaly as an
from kaze.data import anomaly_eval as ev
from kaze.grid import parse as gp

DAY = 48


def synthetic(days: int = 60, areas=("09",), start: str = "2025-05-01", seed: int = 0) -> pd.DataFrame:
    """SYNTHETIC. gas closes the balance, so every row adds up exactly."""
    rng = np.random.default_rng(seed)
    t = pd.date_range(start, periods=days * DAY, freq="30min", tz=gp.JST)
    hour = t.hour + t.minute / 60 + 0.25
    flows = rng.normal(0, 100, (len(areas), len(t))).cumsum(axis=1) * 0.05 + rng.normal(0, 40, (len(areas), len(t)))
    flows -= flows.mean(axis=0)  # what one exports another imports
    out = []
    for k, a in enumerate(areas):
        up = np.clip(np.sin(np.radians(sun.area_elevation(t + pd.Timedelta(minutes=15), a))), 0, None)
        d = pd.DataFrame({"start": t, "date": t.date, "slot": np.arange(len(t)) % DAY, "area": a, "final": True,
                          "source_file": [f"eria_jukyu_{x:%Y%m}_{a}.csv" for x in t]})
        for c in gp.VALUE_COLUMNS:
            d[c] = 0.0
        d["demand_mw"] = (9000 + 1500 * np.sin((hour - 9) / 24 * 2 * np.pi) + rng.normal(0, 40, len(t))).round()
        d["solar_mw"] = (6000 * up * np.repeat(rng.uniform(0.6, 1, days), DAY)).round()
        d["hydro_mw"] = (700 + rng.normal(0, 15, len(t))).round()
        d["other_mw"] = (100 + rng.normal(0, 5, len(t))).round()
        d["wind_mw"] = (400 + rng.normal(0, 30, len(t))).round()
        d["interconnector_mw"] = flows[k].round()
        d["supply_total_mw"] = d["demand_mw"]
        d["thermal_lng_mw"] = d["demand_mw"] + d["interconnector_mw"] - d[["solar_mw", "hydro_mw", "other_mw", "wind_mw"]].sum(axis=1)
        out.append(d[gp.OUTPUT_COLUMNS])
    return pd.concat(out, ignore_index=True)


@pytest.fixture(scope="module")
def clean():
    return synthetic()


def checks(df, **kw):
    return {(a.check, a.column) for a in an.scan(df, **kw)}


def add(df, i, column, delta):
    """one reading wrong, totals consistent"""
    sign = -1 if column == "interconnector_mw" else 1
    df.loc[i, column] += delta
    df.loc[i, ["supply_total_mw", "demand_mw"]] += sign * delta
    return df


def test_clean_data_raises_nothing_that_contradicts_physics(clean):
    assert gp.balance_residual(clean).abs().max() == 0
    assert [a for a in an.scan(clean) if a.severity == "high"] == []


def test_scan_never_changes_the_table(clean):
    before = clean.copy(deep=True)
    an.scan(clean)
    pd.testing.assert_frame_equal(clean, before)


def test_balance_names_the_wrong_column(clean):
    d = clean.copy()
    d.loc[1000, "hydro_mw"] += 400
    a = next(a for a in an.scan(d) if a.check == "balance")
    assert (a.start, a.slots, a.severity, a.score) == (an._stamp(d.loc[1000, "start"]), 1, "high", 400)
    assert "`hydro_mw`" in a.evidence and "+400 MW" in a.evidence


def test_solar_at_night_needs_the_sun_to_be_down(clean):
    d = clean.copy()
    night = d.index[(d["slot"] == 46) & (d["date"].astype(str) >= "2025-06-10")][:3]
    d.loc[night, "solar_mw"] = 60.0
    dusk = d.index[d["slot"] == 38][5]  # 19:00-19:30 in may: the sun is just down, twilight is allowed
    d.loc[dusk, "solar_mw"] = 60.0
    found = [a for a in an.scan(d) if a.check == "night_solar"]
    assert [(a.slots, a.severity, a.value) for a in found] == [(3, "high", 60.0)]


def test_a_small_night_offset_does_not_hide_a_large_one(clean):
    d = clean.copy()
    dark = an.highest_sun(d) < sun.DARK_DEG
    d.loc[dark, "solar_mw"] = 2.0
    d.loc[d.index[dark][600:604], "solar_mw"] = 300.0
    found = {a.severity: a.slots for a in an.scan(d) if a.check == "night_solar"}
    assert found == {"high": 4, "medium": int(dark.sum()) - 4}


def test_a_feed_that_hangs(clean):
    d = clean.copy()
    d.loc[2001:2004, gp.VALUE_COLUMNS] = d.loc[2000, gp.VALUE_COLUMNS].to_numpy(float)
    a = next(a for a in an.scan(d) if a.check == "frozen_rows")
    assert (a.start, a.slots) == (an._stamp(d.loc[2001, "start"]), 4)


def test_one_meter_that_sticks(clean):
    d = clean.copy()
    noon = 20 * DAY + 20
    d.loc[noon + 1: noon + 6, "solar_mw"] = d.loc[noon, "solar_mw"]
    assert ("stuck", "solar_mw") in checks(d)
    assert ("stuck", "solar_mw") not in checks(clean)


def test_spike_and_jump_find_one_wrong_half_hour(clean):
    got = checks(add(clean.copy(), 1500, "demand_mw", 900))
    assert {("spike", "demand_mw"), ("jump", "demand_mw")} <= got


def test_jump_ignores_the_usual_morning_ramp(clean):
    d = clean.copy()
    eight = d["slot"] == 16
    d.loc[eight, ["demand_mw", "supply_total_mw", "thermal_lng_mw"]] += 1200  # every day at 8:00
    assert not [a for a in an.scan(d) if a.check == "jump"]


def test_a_clock_shifted_by_one_slot(clean):
    d = clean.copy()
    i, j = 20 * DAY, 34 * DAY
    d.loc[i + 1: j, gp.VALUE_COLUMNS] = clean.loc[i: j - 1, gp.VALUE_COLUMNS].to_numpy()
    a = next(a for a in an.scan(d) if a.check == "solar_clock")
    assert a.value - a.expected == pytest.approx(30, abs=4)  # minutes
    assert not [a for a in an.scan(clean) if a.check == "solar_clock"]


def test_relabelling_shows_two_columns_stepping_against_each_other():
    d = synthetic(200, start="2025-03-01")
    later = d["date"].astype(str) >= "2025-06-01"
    d.loc[later, "hydro_mw"] -= 150
    d.loc[later, "other_mw"] += 150
    found = [a for a in an.scan(d) if a.check == "level_shift" and a.column == "hydro_mw"]
    assert found and "`other_mw` steps the other way" in found[0].evidence and found[0].severity == "medium"
    assert found[0].start.startswith("2025-06-01")


def test_exports_that_do_not_add_up_name_the_area():
    d = synthetic(20, an.CONNECTED)
    i = d.index[(d["area"] == "02")][400]
    add(d, i, "interconnector_mw", -900)
    add(d, i + 1, "interconnector_mw", 900)
    a = next(a for a in an.scan(d) if a.check == "interconnector_sum")
    assert (a.area, a.severity, a.slots) == ("02", "high", 2) and "booked in the wrong one" in a.evidence


def test_the_sum_check_needs_all_nine_areas():
    d = synthetic(20, an.CONNECTED[:8])
    assert an.check_interconnector_sum(d) == []


def test_yardstick_is_not_moved_by_a_few_bad_values():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 10, 20_000)
    y = x.copy()
    y[:5] = 1e6
    assert an.yardstick(y) == pytest.approx(an.yardstick(x), rel=0.1)
    assert an.yardstick(np.zeros(100)) == 1.0 and an.yardstick(np.array([np.nan])) == np.inf


@pytest.mark.parametrize("mask,gap,want", [
    ([0, 1, 1, 0, 1], 0, [(1, 2), (4, 4)]), ([0, 1, 1, 0, 1], 1, [(1, 4)]), ([0, 0], 3, []), ([1], 0, [(0, 0)])])
def test_runs(mask, gap, want):
    assert [(int(i), int(j)) for i, j in an._runs(np.array(mask, bool), gap)] == want


def test_report_has_every_alarm_and_valid_json(clean, tmp_path, monkeypatch):
    d = clean.copy()
    d.loc[1000, "hydro_mw"] += 400
    rep = an.build(d)
    assert rep["areas"]["09"]["checks"]["balance"] == 1 and rep["interconnector_sum"] is None
    assert sum(rep["areas"]["09"]["severity"].values()) == len(rep["alarms"])
    monkeypatch.setattr(an, "build", lambda: rep)
    assert an.main(["--out-json", str(tmp_path / "q.json"), "--out-md", str(tmp_path / "Q.md")]) == 0
    back = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
    assert len(back["alarms"]) == len(rep["alarms"])
    assert "## high (1)" in (tmp_path / "Q.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- the evaluation

def test_planted_faults_are_where_they_say_and_nowhere_else():
    d = synthetic(365, ("05", "09"), start="2025-04-01")
    keep = d.copy(deep=True)
    planted, faults = ev.plant(d, np.random.default_rng(3))
    pd.testing.assert_frame_equal(d, keep)  # the original is never touched
    assert len(faults) == 2 * (ev.SHORT_FAULTS + 1)
    same = (planted[gp.VALUE_COLUMNS].to_numpy() == keep[gp.VALUE_COLUMNS].to_numpy()).all(axis=1)
    inside = np.zeros(len(d), bool)
    for f in faults:
        rows = (keep["area"] == f.area) & (keep["start"] >= f.first) & (keep["start"] <= f.last)
        inside |= rows.to_numpy()
        assert not same[rows.to_numpy()].all(), f.kind
    assert same[~inside].all()


def test_consistent_faults_pass_the_balance_and_one_cell_does_not():
    d = synthetic(365, ("09",), start="2025-04-01")
    for k in range(3):
        planted, faults = ev.plant(d, np.random.default_rng(k), k)
        bad = planted.loc[gp.balance_residual(planted).abs() > an.BALANCE_MW, "start"]
        cells = [f for f in faults if f.kind == "one cell"]
        assert all(any(f.first <= t <= f.last for f in cells) for t in bad)


def test_an_alarm_that_was_there_before_gets_no_credit():
    d = synthetic(365, ("09",), start="2025-04-01")
    up = ev._elevations(d)
    planted_alarms = an.scan(ev.plant(d, np.random.default_rng(5))[0], up)
    r = ev.one_round(d, ev._key(planted_alarms), np.random.default_rng(5), 0, up)
    assert not any(f[2] for f in r["faults"]) and not r["true"]


def test_wilson_interval():
    assert ev._wilson(8, 10) == (0.49, 0.943)  # textbook example
    assert ev._wilson(0, 0) == (0.0, 1.0)


# ---------------------------------------------------------------- the real files

def test_real_february_the_gigawatt_in_the_wrong_half_hour():
    """2026-02-25 15:00 and 15:30: the nine areas' exports are off by −1,238 and +1,240 MW, and Tohoku's
    own flow jumps by about that. Found on 2026-12-23."""
    from kaze.data import store as ds
    d = ds.load(an.CONNECTED, "2026-02-20", "2026-03-01")
    top = max(an.check_interconnector_sum(d), key=lambda a: a.score)
    assert (top.area, top.start, top.end, top.severity) == ("02", "2026-02-25 15:00", "2026-02-25 15:30", "high")
    total = d[d["start"] == pd.Timestamp("2026-02-25 15:30", tz=gp.JST)]["interconnector_mw"].sum()
    assert total == 1240


def test_the_limits_in_use_are_the_ones_the_evaluation_picked():
    rep = json.loads(ev.OUT_JSON.read_text(encoding="utf-8"))
    assert rep["limits_used"] == an.LIMITS
    assert {c: an.LIMITS[c] for c in ev.TUNED} == rep["tuning"]["chosen"]
