"""The experiment ledger and `kaze report` (day 27).

Every table here is SYNTHETIC, made up in this file: 48 slots a day, a made-up
per-kW curve, a target that is a known multiple of it. No real data. The last
tests read the committed `experiments/ledger.jsonl`, whose runs are on the real
committed data.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess

import numpy as np
import pandas as pd
import pytest

from kaze import cli
from kaze.backtest import baselines as bb
from kaze.backtest import score
from kaze.experiments import ledger as xl
from kaze.experiments import suites

D0 = dt.date(2025, 3, 1)
AT = dt.datetime(2027, 1, 2, 6, 0, tzinfo=dt.timezone.utc)
CODE = {"commit": "a" * 40, "dirty": False, "source": "b" * 64}
ENV = {"python": "3.12", "pandas": "x"}


def curve(slot: int) -> float:
    """SYNTHETIC per-kW output: 0 at night, a triangle between slots 12 and 36."""
    return max(0.0, 1.0 - abs(slot - 24) / 12.0)


def toy(n_days: int = 80, areas=("09",), k=lambda i, a: 5.0, lag: int = 3) -> pd.DataFrame:
    """SYNTHETIC: area × day × 48 slots; phys_pu = curve(slot), target = k(i, area) × phys_pu."""
    rows = []
    for a in areas:
        for i in range(n_days):
            d = D0 + dt.timedelta(days=i)
            for s in range(48):
                p = curve(s)
                rows.append({"area": a, "date": d, "slot": s, "known_through": d - dt.timedelta(days=lag),
                             bb.PHYS: p, bb.TARGET: k(i, a) * p, "target_solar_mw": k(i, a) * p})
    return pd.DataFrame(rows)


def preds(errors: dict[tuple[str, int], float], actual: float = 10.0) -> pd.DataFrame:
    """SYNTHETIC predictions: one slot per (area, day index), pred = actual + error."""
    return pd.DataFrame([{"area": a, "date": D0 + dt.timedelta(days=i), "slot": 0, "actual": actual,
                          "pred": actual + e} for (a, i), e in errors.items()])


def line(p: pd.DataFrame | None = None, **kw) -> dict:
    p = preds({("09", 0): 1.0, ("09", 1): -3.0}) if p is None else p
    args = dict(name="toy", model="Toy", params={"w": 1}, data={"hash": "d" * 64, "rows": 2}, code=CODE,
                env=ENV, at=AT)
    args.update(kw)
    return xl.entry(p, **args)


# ------------------------------------------------------------------ hashes

def test_frame_hash_is_about_content_not_column_order():
    t = toy(5)
    assert xl.frame_hash(t) == xl.frame_hash(t.copy())
    assert xl.frame_hash(t) == xl.frame_hash(t[list(reversed(t.columns))])
    t2 = t.copy()
    t2.loc[7, bb.TARGET] += 1e-9
    assert xl.frame_hash(t2) != xl.frame_hash(t)


def test_frame_hash_row_order_counts():
    t = toy(3)
    assert xl.frame_hash(t.iloc[::-1]) != xl.frame_hash(t)
    assert xl.frame_hash(t.iloc[::-1].reset_index(drop=True)) != xl.frame_hash(t)


def test_frame_hash_one_zero_one_nan_and_numbers_as_float():
    a = pd.DataFrame({"x": [0.0, np.nan, 1.0]})
    b = pd.DataFrame({"x": [-0.0, float("nan"), 1.0]})
    assert xl.frame_hash(a) == xl.frame_hash(b)
    assert xl.frame_hash(pd.DataFrame({"x": [1, 2]})) == xl.frame_hash(pd.DataFrame({"x": [1.0, 2.0]}))
    assert xl.frame_hash(pd.DataFrame({"x": [1.0, 2.0]})) != xl.frame_hash(pd.DataFrame({"x": [1.0, 3.0]}))


def test_frame_hash_text_missing_is_not_the_word_nan_and_names_count():
    assert (xl.frame_hash(pd.DataFrame({"s": ["a", None]}))
            != xl.frame_hash(pd.DataFrame({"s": ["a", "None"]})))
    assert (xl.frame_hash(pd.DataFrame({"s": ["a", None]}))
            != xl.frame_hash(pd.DataFrame({"s": ["a", "nan"]})))
    assert xl.frame_hash(pd.DataFrame({"x": [1.0]})) != xl.frame_hash(pd.DataFrame({"y": [1.0]}))
    assert xl.frame_hash(pd.DataFrame({"x": [1.0]})) != xl.frame_hash(pd.DataFrame({"x": [1.0, 1.0]}))


def test_keys_hash_ignores_order_and_repeats():
    p = preds({("09", 0): 1.0, ("08", 1): 2.0})
    twice = pd.concat([p, p.iloc[::-1]], ignore_index=True)
    assert xl.keys_hash(p) == xl.keys_hash(twice)
    assert xl.keys_hash(p) != xl.keys_hash(p.iloc[:1])


def test_source_hash_and_code_version_in_a_git_repo(tmp_path):
    (tmp_path / "kaze").mkdir()
    (tmp_path / "kaze" / "a.py").write_text("x = 1\n")
    (tmp_path / "notes.md").write_text("hi\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*git, "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "one"], cwd=tmp_path, check=True)
    v = xl.code_version(tmp_path)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    assert v["commit"] == head and v["dirty"] is False
    (tmp_path / "notes.md").write_text("changed, but not code\n")
    assert xl.code_version(tmp_path)["dirty"] is False
    before = v["source"]
    (tmp_path / "kaze" / "a.py").write_text("x = 2\n")
    v2 = xl.code_version(tmp_path)
    assert v2["dirty"] is True and v2["commit"] == head and v2["source"] != before


def test_code_version_without_git(tmp_path):
    (tmp_path / "kaze").mkdir()
    (tmp_path / "kaze" / "a.py").write_text("x = 1\n")
    v = xl.code_version(tmp_path)
    assert v["commit"] is None and v["dirty"] is None and len(v["source"]) == 64


# ------------------------------------------------------------------ one line

def test_metrics_are_harness_scores_worked_out_by_hand():
    p = preds({("09", 0): 1.0, ("09", 1): -3.0, ("08", 0): 2.0})    # actual 10 everywhere
    m = xl.metrics(p, by=["area"])
    assert m["all"]["rows"] == 3 and m["all"]["days"] == 3
    assert m["all"]["mae"] == pytest.approx(2.0)
    assert m["all"]["nmae"] == pytest.approx(6 / 30)
    assert m["all"]["bias"] == pytest.approx(0 / 30)
    assert m["all"]["rmse"] == pytest.approx(np.sqrt((1 + 9 + 4) / 3))
    assert m["area"]["09"]["nmae"] == pytest.approx(4 / 20)
    assert m["area"]["08"]["bias"] == pytest.approx(2 / 10)
    s = score(p, by="area").set_index("area")
    assert m["area"]["09"]["rmse"] == pytest.approx(s.loc["09", "rmse"])


def test_metrics_by_season():
    p = pd.DataFrame({"area": ["09", "09"], "date": [dt.date(2025, 1, 5), dt.date(2025, 7, 5)],
                      "actual": [10.0, 10.0], "pred": [11.0, 13.0]})
    m = xl.metrics(p, by=["season"])
    assert m["season"]["DJF"]["mae"] == pytest.approx(1.0)
    assert m["season"]["JJA"]["mae"] == pytest.approx(3.0)


def test_entry_holds_everything_and_no_nan():
    p = preds({("09", 0): 1.0})
    p.loc[len(p)] = {"area": "09", "date": D0 + dt.timedelta(days=5), "slot": 0, "actual": 0.0, "pred": np.nan}
    e = line(p, settings={"window_days": 7, "seconds": 1.5, "hidden": ("target_a",)})
    for k in xl.REQUIRED:
        assert k in e
    assert e["seconds"] == 1.5 and "seconds" not in e["settings"]
    assert e["settings"]["hidden"] == ["target_a"]
    assert e["eval"]["slots"] == 1 and e["eval"]["area_days"] == 1     # the NaN forecast isn't scored
    assert e["at"] == "2027-01-02T06:00:00Z" and e["id"].startswith("r20270102T060000Z-")
    json.dumps(e, allow_nan=False)
    z = line(preds({("09", 0): 0.0}, actual=0.0))                       # Σ actual = 0: nMAE undefined
    assert z["metrics"]["all"]["nmae"] is None


def test_entry_id_follows_the_content():
    assert line()["id"] == line()["id"]
    assert line()["id"] != line(params={"w": 2})["id"]


def test_entry_refuses_what_it_cant_record():
    with pytest.raises(xl.LedgerError, match="pred"):
        xl.entry(pd.DataFrame({"area": [], "date": [], "actual": []}), name="x", model="M", data={})
    with pytest.raises(xl.LedgerError, match="table"):
        xl.entry(preds({("09", 0): 1.0}), name="x", model="M")
    with pytest.raises(xl.LedgerError, match="name"):
        xl.entry(preds({("09", 0): 1.0}), name="", model="M", data={})


def test_data_info_from_a_table():
    t = toy(4, areas=("09", "08"))
    d = xl.data_info(t, features_key="k")
    assert d["rows"] == len(t) and d["areas"] == ["08", "09"]
    assert d["first"] == str(D0) and d["last"] == str(D0 + dt.timedelta(days=3))
    assert d["hash"] == xl.frame_hash(t) and d["features_key"] == "k"


# ------------------------------------------------------------------ the file

def test_append_only_and_read_back(tmp_path):
    led = tmp_path / "x" / "ledger.jsonl"
    assert xl.read(led) == []
    a = xl.append(line(), led)
    first = led.read_bytes()
    b = xl.append(line(params={"w": 2}), led)
    assert led.read_bytes().startswith(first)                           # the old line is untouched
    got = xl.read(led)
    assert [e["id"] for e in got] == [a["id"], b["id"]]
    assert got[0] == json.loads(first.decode())
    with pytest.raises(xl.LedgerError, match="already"):
        xl.append(line(), led)


def test_read_refuses_broken_lines(tmp_path):
    led = tmp_path / "ledger.jsonl"
    good = json.dumps(line(), sort_keys=True)
    led.write_text(good + "\n{not json\n")
    with pytest.raises(xl.LedgerError, match=":2: not JSON"):
        xl.read(led)
    led.write_text(good + "\n" + json.dumps({"id": "x"}) + "\n")
    with pytest.raises(xl.LedgerError, match=":2: no"):
        xl.read(led)
    led.write_text(good + "\n" + good + "\n")
    with pytest.raises(xl.LedgerError, match="twice"):
        xl.read(led)
    led.write_text(good + "\n\n")
    with pytest.raises(xl.LedgerError, match="empty line"):
        xl.read(led)


def test_append_refuses_a_cut_off_file_and_a_short_line(tmp_path):
    led = tmp_path / "ledger.jsonl"
    led.write_text(json.dumps(line(), sort_keys=True))                  # no newline at the end
    with pytest.raises(xl.LedgerError, match="newline"):
        xl.append(line(params={"w": 3}), led)
    with pytest.raises(xl.LedgerError, match="needs"):
        xl.append({"id": "x"}, tmp_path / "other.jsonl")


def test_record_is_entry_then_append(tmp_path):
    led = tmp_path / "ledger.jsonl"
    e = xl.record(preds({("09", 0): 1.0}), ledger=led, name="a", model="M", data={"hash": "h"}, code=CODE,
                  env=ENV, at=AT)
    assert xl.read(led) == [e]


def test_select(tmp_path):
    es = [line(name="physics 14", batch="b1"), line(name="physics 28", batch="b1", params={"w": 2}),
          line(name="persistence", batch="b2", params={"w": 3})]
    assert [e["name"] for e in xl.select(es, batch="b1")] == ["physics 14", "physics 28"]
    assert [e["name"] for e in xl.select(es, name="PHYS")] == ["physics 14", "physics 28"]
    assert [e["name"] for e in xl.select(es, last=1)] == ["persistence"]
    assert xl.select(es, last=0) == []
    assert xl.select(es, ids=[es[2]["id"]]) == [es[2]]
    with pytest.raises(xl.LedgerError, match="3 runs match"):
        xl.select(es, ids=["r2027"])
    with pytest.raises(xl.LedgerError, match="0 runs match"):
        xl.select(es, ids=["nope"])


# ------------------------------------------------------------------ comparing runs

def test_compare_shows_only_the_settings_that_differ():
    p = preds({("09", 0): 1.0, ("09", 1): -3.0})
    a = line(p, name="w14", params={"window_days": 14, "column": "phys_pu"}, settings={"refit_every": 1})
    b = line(p, name="w28", params={"window_days": 28, "column": "phys_pu"}, settings={"refit_every": 1})
    df = xl.compare([a, b])
    assert "params.window_days" in df.columns
    assert "params.column" not in df.columns and "settings.refit_every" not in df.columns
    assert list(df["params.window_days"]) == [14, 28]
    assert df.attrs["same_rows"] and df.attrs["same_data"] and df.attrs["same_code"]
    assert df.loc[0, "nmae"] == pytest.approx(4 / 20) and df.loc[0, "slots"] == 2
    text = xl.render(df)
    assert "| w14 | Toy | 14 |" in text
    assert "like for like" in text and "not like" not in text
    assert "20.00%" in text


def test_compare_says_when_runs_are_not_like_for_like():
    a = line(preds({("09", 0): 1.0, ("09", 1): -3.0}), name="a")
    b = line(preds({("09", 0): 1.0}), name="b", data={"hash": "e" * 64}, code={**CODE, "source": "c" * 64})
    df = xl.compare([a, b])
    assert not df.attrs["same_rows"] and not df.attrs["same_data"] and not df.attrs["same_code"]
    text = xl.render(df)
    assert "not like for like" in text and "input tables differ" in text and "code differs" in text


def test_compare_by_area():
    p = preds({("09", 0): 1.0, ("08", 0): 3.0})
    df = xl.compare([line(p, name="a"), line(p, name="b", params={"w": 9})], by="area", metric="mae")
    assert list(df[["08", "09", "all mae"]].iloc[0]) == pytest.approx([3.0, 1.0, 2.0])
    assert "| 3 | 1 | 2 |" in xl.render(df)
    # a setting one run has and the other hasn't shows as –, not nan
    df2 = xl.compare([line(p, name="a", params={"days": 7}), line(p, name="b", params={"window_days": 28})])
    assert "nan" not in xl.render(df2) and "| 7 | – |" in xl.render(df2)
    with pytest.raises(xl.LedgerError, match="by 'season'"):
        xl.compare([line(p)], by="season")


def test_compare_nothing():
    assert xl.compare([]).empty
    assert xl.render(xl.compare([])) == "_no runs._\n"


# ------------------------------------------------------------------ suites through the harness

def test_suite_runs_are_scored_on_the_same_rows_and_written_as_one_batch(tmp_path):
    led = tmp_path / "ledger.jsonl"
    lines, cmp = suites.run_suite(toy(70, areas=("09", "08")), "physics-window", ledger=led, data={"hash": "h"},
                                  at=AT)
    assert [e["name"] for e in lines] == ["physics, k over 14 days", "physics, k over 28 days",
                                          "physics, k over 56 days"]
    assert len({e["eval"]["hash"] for e in lines}) == 1 and len({e["batch"] for e in lines}) == 1
    assert xl.read(led) == lines
    # target = 5 × phys_pu exactly: every window finds k = 5, no error
    for e in lines:
        assert e["metrics"]["all"]["mae"] == pytest.approx(0.0, abs=1e-9)
    # the 56-day window needs 28 complete days known: days 0 … D − 3 are D − 2 days, so D = 30 is the first
    assert e["eval"]["first"] == str(D0 + dt.timedelta(days=30))
    assert e["eval"]["area_days"] == 2 * (70 - 30)
    df = xl.compare(lines)
    assert list(df["params.window_days"]) == [14, 28, 56] and df.attrs["same_rows"]


def test_suite_ranks_windows_the_way_worked_out_by_hand(tmp_path):
    """SYNTHETIC panels that grow from k = 4 to k = 6 on day 60: a short window catches up sooner.
    With a lag of 3 and min_days = window/2, the 14-day k is exact again from day 60 + 3 + 13 = 76,
    the 28-day one from day 90, the 56-day one from day 118; so on days 63 → 129 the errors rank 14 < 28 < 56."""
    t = toy(130, k=lambda i, a: 4.0 if i < 60 else 6.0)
    lines, _ = suites.run_suite(t, "physics-window", ledger=tmp_path / "l.jsonl", data={"hash": "h"},
                                first=D0 + dt.timedelta(days=63), at=AT)
    nm = [e["metrics"]["all"]["nmae"] for e in lines]
    assert nm[0] < nm[1] < nm[2]
    # by hand for the 14-day window: on target day D (i = 63 … 129) k = (4·a + 6·b) / 14 over the
    # 14 days ending at D − 3, a = days before 60, b = days from 60
    tot_err = tot_act = 0.0
    for i in range(63, 130):
        days = range(i - 3 - 13, i - 3 + 1)
        k = sum(4.0 if j < 60 else 6.0 for j in days) / 14
        tot_err += abs(k - 6.0)
        tot_act += 6.0
    assert nm[0] == pytest.approx(tot_err / tot_act)


def test_baselines_suite_matches_day_26(tmp_path):
    t = toy(40, k=lambda i, a: float(i))                       # target = day number × phys_pu
    lines, cmp = suites.run_suite(t, "baselines", ledger=tmp_path / "l.jsonl", data={"hash": "h"}, at=AT)
    assert [e["model"] for e in lines] == ["Persistence", "SlotMean", "Physics"]
    direct = bb.compare(bb.run_all(t))
    assert np.allclose(cmp["persistence"], direct["persistence"])
    assert np.allclose(cmp["7-day slot average"], direct["mean7"])
    assert np.allclose(cmp["physics, k over 28 days"], direct["physics"])
    # persistence is off by exactly the lag: error = −3 × phys_pu when actual = day number × phys_pu
    assert np.allclose((cmp["persistence"] - cmp["actual"]).to_numpy(),
                       -3 * np.array([curve(s) for s in cmp["slot"]]))


def test_unknown_suite_and_empty_batch():
    with pytest.raises(suites.SuiteError, match="unknown suite"):
        suites.specs("nope")
    with pytest.raises(suites.SuiteError, match="no area-day"):
        suites.run_suite(toy(10), "physics-window", write=False, data={"hash": "h"})
    with pytest.raises(suites.SuiteError, match="one name"):
        s = suites.specs("physics-window")[0]
        suites.run_suite(toy(40), [s, s], write=False, data={"hash": "h"})


# ------------------------------------------------------------------ the command line

def test_cli_report_and_runs(tmp_path, capsys):
    led = tmp_path / "ledger.jsonl"
    suites.run_suite(toy(70), "physics-window", ledger=led, data={"hash": "h"}, at=AT)
    assert cli.main(["report", "--ledger", str(led)]) == 0
    out = capsys.readouterr().out
    assert "params.window_days" in out and out.count("| r20270102T060000Z-") == 3
    out_file = tmp_path / "r" / "cmp.md"
    assert cli.main(["report", "--ledger", str(led), "--name", "56", "--by", "area", "--out", str(out_file)]) == 0
    assert "physics, k over 56 days" in out_file.read_text() and "| 09 |" in out_file.read_text()
    capsys.readouterr()
    assert cli.main(["runs", "--ledger", str(led)]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 3
    assert cli.main(["report", "--ledger", str(led), "--batch", "nope"]) == 1
    led.write_text("{bad\n")
    assert cli.main(["report", "--ledger", str(led)]) == 2


# ------------------------------------------------------------------ the committed ledger

def test_the_committed_ledger_reads_and_each_batch_is_like_for_like():
    entries = xl.read()
    assert entries, "experiments/ledger.jsonl is empty"
    for b in {e["batch"] for e in entries}:
        runs = xl.select(entries, batch=b)
        df = xl.compare(runs)
        assert df.attrs["same_rows"] and df.attrs["same_data"], b
        assert all(e["code"]["commit"] and e["code"]["dirty"] is False for e in runs), b


def test_the_committed_ledger_has_two_runs_with_different_settings_in_one_table():
    """Day 27's 'done when'."""
    runs = [e for e in xl.read() if e["batch"] and e["batch"].startswith("physics-window-")]
    df = xl.compare(runs)
    assert len(df) >= 2 and "params.window_days" in df.columns
    assert df["params.window_days"].nunique() == len(df)
