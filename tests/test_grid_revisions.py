"""Tests for kaze.grid.revisions (day 10): git history as the snapshot store,
`as_of()` and the revision report.

Each synthetic test builds a small git repo in a temporary folder and commits
SYNTHETIC files (`make_csv`, year 2099) at chosen times. The last tests read
the real history of data/grid/raw/ and are skipped on a shallow clone (CI)."""
from __future__ import annotations

import json
import os
import subprocess
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from test_grid_parse import make_csv

from kaze.grid import parse as gp
from kaze.grid import revisions as gr

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "grid" / "raw"
JAN = "eria_jukyu_209901_09.csv"

T1 = "2099-01-03T10:00:00+00:00"  # 19:00 JST on 3 jan
T2 = "2099-01-04T10:00:00+00:00"  # D+1 for 3 jan
T3 = "2099-01-06T10:00:00+00:00"  # D+5 for 1 jan


def git(repo: Path, *args: str, when: str | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if when:
        env |= {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    p = subprocess.run(["git", "-C", str(repo), "-c", "user.name=SYNTHETIC", "-c", "user.email=s@example.invalid",
                        *args], capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    return p.stdout


def put(raw: Path, body: bytes, name: str = JAN, area: str = "09") -> None:
    (raw / area).mkdir(parents=True, exist_ok=True)
    (raw / area / name).write_bytes(body)


def commit(raw: Path, when: str) -> None:
    git(raw, "add", "-A", ".")
    git(raw, "commit", "-q", "-m", "data: SYNTHETIC", when=when)


def edits(changes: dict):
    """tweak for make_csv: {(day, slot): {header: delta}} added to the synthetic value."""
    def tweak(row, d, s):
        for h, delta in changes.get((d, s), {}).items():
            row[h] = str(int(row[h]) + delta)
    return tweak


SOLAR_FIX = {(3, 23): {"太陽光発電実績": 7, "合計": 7, "エリア需要": 7}}
LATE_FIX = {**SOLAR_FIX, (1, 20): {"火力（石炭）": -5, "合計": -5, "エリア需要": -5}}


@pytest.fixture
def raw(tmp_path):
    """3 jan: first look (3 jan partial). 4 jan: 3 jan noon solar corrected +7.
    6 jan: 1 jan corrected by -5 MW, five days late."""
    r = tmp_path / "repo" / "data" / "raw"
    r.mkdir(parents=True)
    git(tmp_path / "repo", "init", "-q")
    put(r, make_csv(days=3, final=False, slots_last_day=38))
    commit(r, T1)
    put(r, make_csv(days=4, final=False, slots_last_day=38, tweak=edits(SOLAR_FIX)))
    commit(r, T2)
    put(r, make_csv(days=6, final=False, slots_last_day=38, tweak=edits(LATE_FIX)))
    commit(r, T3)
    return r


def value(df, start, col="solar_mw"):
    return df.loc[df["start"] == pd.Timestamp(start, tz=gp.JST), col].item()


# ---------------------------------------------------------------- history

def test_history_lists_every_version_oldest_first(raw):
    h = gr.history(raw)
    assert list(h) == [("09", JAN)]
    vs = h[("09", JAN)]
    assert [v.seen_at for v in vs] == [pd.Timestamp(t) for t in (T1, T2, T3)]
    assert all(v.committed for v in vs)


def test_history_uses_the_author_date_not_the_commit_date(raw):
    """the workflow rebases before pushing, which moves the commit date but not the author date"""
    git(raw, "commit", "-q", "--amend", "--no-edit", when="2099-01-09T00:00:00+00:00")
    assert gr.history(raw)[("09", JAN)][-1].seen_at == pd.Timestamp(T3)


def test_uncommitted_bytes_are_one_more_version(raw):
    put(raw, make_csv(days=7, final=False, slots_last_day=10))
    last = gr.history(raw, seen_at="2099-01-07T01:00:00Z")[("09", JAN)][-1]
    assert not last.committed and last.seen_at == pd.Timestamp("2099-01-07T01:00:00Z")
    assert gr.read_version(last, raw)["date"].nunique() == 7


def test_uncommitted_version_cannot_be_older_than_the_last_commit(raw):
    put(raw, make_csv(days=7, final=False))
    with pytest.raises(gr.RevisionError, match="before its last committed version"):
        gr.history(raw, seen_at=T1)


def test_report_before_the_commit_equals_the_report_after_it(raw):
    """the workflow builds the report first and commits with --date seen_at; tomorrow's
    run must not produce a diff when no data changed"""
    when = "2099-01-07T01:00:00+00:00"
    put(raw, make_csv(days=7, final=False, slots_last_day=10, tweak=edits(LATE_FIX)))
    before = gr.build(raw, seen_at=when)
    commit(raw, when)
    assert gr.build(raw) == before


def test_history_survives_a_merge_and_ignores_other_files(raw):
    git(raw, "checkout", "-q", "-b", "side", "HEAD~1")
    (raw / "09" / "manifest.json").write_text("{}")
    (raw / "09" / "eria_jukyu_2099.zip").write_bytes(b"PK\x03\x04SYNTHETIC")
    commit(raw, "2099-01-05T00:00:00+00:00")
    git(raw, "merge", "-q", "--no-edit", "-")
    with pytest.warns(UserWarning, match="can't be read"):  # not a real zip: left out, and said
        h = gr.history(raw)
    assert list(h) == [("09", JAN)] and len(h[("09", JAN)]) == 3


def test_shallow_clone_fails_loudly(raw, tmp_path):
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{tmp_path / 'repo'}", str(tmp_path / "shallow"))
    with pytest.raises(gr.RevisionError, match="shallow clone"):
        gr.history(tmp_path / "shallow" / "data" / "raw")


def test_not_a_git_repo_fails_loudly(tmp_path):
    with pytest.raises(gr.RevisionError, match="git"):
        gr.history(tmp_path)


# ---------------------------------------------------------------- months inside yearly zips

FEB = "eria_jukyu_209902_09.csv"


def put_zip(raw: Path, members: dict, packed=(2099, 1, 3, 12, 0, 0), name="eria_jukyu_2099.zip") -> None:
    """SYNTHETIC yearly zip; `packed` is the zip's own clock, read as Japan time"""
    with zipfile.ZipFile(raw / "09" / name, "w") as z:
        for member, body in members.items():
            z.writestr(zipfile.ZipInfo(member, packed), body)


def test_a_month_that_only_exists_in_a_zip_has_a_history(raw):
    put_zip(raw, {FEB: make_csv(days=2, month=2, final=False)})
    commit(raw, "2099-03-01T00:00:00+00:00")
    put_zip(raw, {FEB: make_csv(days=2, month=2, final=False, tweak=edits(SOLAR_FIX | {(1, 23): {"水力": 4}}))},
            packed=(2099, 3, 4, 9, 0, 0))
    commit(raw, "2099-03-05T00:00:00+00:00")
    vs = gr.history(raw)[("09", FEB)]
    assert [v.archive for v in vs] == ["eria_jukyu_2099.zip"] * 2 and vs[0].blob != vs[1].blob
    assert vs[1].origin == f"eria_jukyu_2099.zip:{FEB}"
    assert vs[1].packed_at == pd.Timestamp("2099-03-04T00:00:00Z")  # 9:00 in japan
    a, b = (gr.read_version(v, raw) for v in vs)
    assert value(b, "2099-02-01 11:30", "hydro_mw") - value(a, "2099-02-01 11:30", "hydro_mw") == 4


def test_a_repacked_zip_with_the_same_bytes_inside_is_not_a_new_version(raw):
    for packed, when in (((2099, 3, 1, 0, 0, 0), "2099-03-01T00:00:00+00:00"),
                         ((2099, 3, 2, 0, 0, 0), "2099-03-02T00:00:00+00:00")):
        put_zip(raw, {FEB: make_csv(days=2, month=2)}, packed)
        commit(raw, when)
    assert len(gr.history(raw)[("09", FEB)]) == 1


def test_a_zip_is_ordered_by_when_it_was_packed_and_known_from_when_we_got_it(raw):
    """the zip arrives last but holds the january numbers of 3 jan: older, not newer, than the csv"""
    first = make_csv(days=3, final=False, slots_last_day=20)
    put_zip(raw, {JAN: first}, packed=(2099, 1, 3, 12, 0, 0))
    commit(raw, "2099-01-08T00:00:00+00:00")
    vs = gr.history(raw)[("09", JAN)]
    assert [v.archive is not None for v in vs] == [True, False, False, False]
    pd.testing.assert_frame_equal(gr.as_of("09", "2099-02-01T00:00:00Z", raw), gp.parse_dir(raw / "09"))
    pd.testing.assert_frame_equal(gr.as_of("09", T1, raw), gr.read_version(vs[1], raw))
    md = gr.report_md(gr.build(raw))
    assert "not covered: Okinawa" in md


def test_an_uncommitted_zip_is_one_more_version(raw):
    put_zip(raw, {FEB: make_csv(days=2, month=2)})
    vs = gr.history(raw, seen_at="2099-03-01T00:00:00Z")[("09", FEB)]
    assert len(vs) == 1 and not vs[0].committed
    assert len(gr.read_version(vs[0], raw)) == 96


# ---------------------------------------------------------------- as_of

def test_as_of_returns_what_was_known_then(raw):
    noon = "2099-01-03 11:30"
    old, new = gr.as_of("09", T1, raw), gr.as_of("09", T2, raw)
    assert value(new, noon) - value(old, noon) == 7
    assert old["start"].max() < pd.Timestamp(T1)
    assert list(old.columns) == gp.OUTPUT_COLUMNS


def test_as_of_never_sees_a_later_version(raw):
    """one second before a version lands, it isn't there"""
    just_before = pd.Timestamp(T2) - pd.Timedelta(seconds=1)
    pd.testing.assert_frame_equal(gr.as_of("09", just_before, raw), gr.as_of("09", T1, raw))


def test_as_of_now_is_the_current_table(raw):
    pd.testing.assert_frame_equal(gr.as_of("09", "2099-02-01T00:00:00Z", raw), gp.parse_dir(raw / "09"))


def test_as_of_before_the_first_snapshot_or_without_files_raises(raw):
    with pytest.raises(gr.RevisionError, match="nothing recorded by"):
        gr.as_of("09", "2099-01-01T00:00:00Z", raw)
    with pytest.raises(gr.RevisionError, match="no files"):
        gr.as_of("03", T3, raw)


def test_as_of_needs_a_timezone(raw):
    with pytest.raises(ValueError, match="no timezone"):
        gr.as_of("09", "2099-01-04 10:00", raw)


# ---------------------------------------------------------------- settled

def test_is_settled_counts_in_japan_days():
    days = ["2099-01-01", "2099-01-02", "2099-01-03"]
    # 14:59 utc = 23:59 jst on 3 jan; one minute later it's 4 jan in japan
    assert gr.is_settled(days, "2099-01-03T14:59:00Z").tolist() == [True, False, False]
    assert gr.is_settled(days, "2099-01-03T15:00:00Z").tolist() == [True, True, False]


@pytest.mark.parametrize("k,label", [(0, "D+0"), (2, "D+2"), (3, "D+3 to D+7"), (7, "D+3 to D+7"), (8, "D+8 and later")])
def test_bucket(k, label):
    assert gr.bucket(k) == label


def test_bucket_rejects_the_future():
    with pytest.raises(ValueError):
        gr.bucket(-1)


# ---------------------------------------------------------------- comparing

def test_compare_tells_changed_filled_and_blanked_apart():
    old = gp.parse_bytes(make_csv(days=1), area="09")
    new = gp.parse_bytes(make_csv(days=2), area="09")
    new.loc[0, "demand_mw"] += 3
    old.loc[1, "wind_mw"] = float("nan")
    new.loc[2, "hydro_mw"] = float("nan")
    d = gr.compare(old, new)
    odd = d[d["kind"] != "same"].set_index("column")
    assert odd["kind"].to_dict() == {"demand_mw": "changed", "wind_mw": "filled", "hydro_mw": "blanked"}
    assert odd.loc["demand_mw", "delta"] == 3
    assert d["start"].nunique() == 48  # day 2 is new, not a change
    assert "thermal_curtailed_mw" not in set(d["column"])  # blank in both


# ---------------------------------------------------------------- the report

def test_report_counts_by_hand(raw):
    rep = gr.build(raw)
    a = rep["areas"]["09"]
    assert (a["files"], a["files_changed"], rep["fetches"]) == (1, 1, [T1, T2, T3])

    # first number vs newest, slots with a later look: 2*48+38 at T1, then 10+38 at T2
    solar, demand = a["columns"]["solar_mw"], a["columns"]["demand_mw"]
    assert (solar["compared"], solar["changed"], solar["max_abs_mw"]) == (182, 1, 7)
    assert (demand["compared"], demand["changed"], demand["max_abs_mw"]) == (182, 2, 7)
    assert demand["net_mean_mw"] == round((7 - 5) / 182, 3)
    assert a["columns"]["wind_mw"]["changed"] == 0

    # by age: at T1 3 jan is D+0 (solar still wrong), 1 jan D+2 (demand still wrong)
    assert (a["by_age"]["solar_mw"]["D+0"]["compared"], a["by_age"]["solar_mw"]["D+0"]["changed"]) == (76, 1)
    assert a["by_age"]["solar_mw"]["D+1"]["changed"] == 0  # fixed by then
    # 1 jan is looked at on D+2 (T1) and D+3 (T2), wrong both times
    assert a["by_age"]["demand_mw"]["D+2"]["changed"] == 1
    assert a["by_age"]["demand_mw"]["D+3 to D+7"]["changed"] == 1

    check = rep["settled_check"]
    assert check["solar_mw"]["changed"] == 0 and check["solar_mw"]["worst_area"] is None
    # looks at D+2 or later: 1 jan at T1, 1 and 2 jan at T2
    assert (check["demand_mw"]["compared"], check["demand_mw"]["changed"]) == (144, 2)
    assert check["demand_mw"]["worst_area"] == "09"


def test_a_curtailment_that_disappears_is_a_flip(raw):
    """a size correction keeps the yes/no label, a correction to zero flips it"""
    def cut(values):
        def tweak(row, d, s):
            if (d, s) in values:
                row["太陽光出力制御量"] = str(values[(d, s)])
        return tweak
    put(raw, make_csv(days=7, final=False, tweak=cut({(7, 20): 0, (7, 24): 157, (7, 25): 30})))
    commit(raw, "2099-01-07T16:00:00+00:00")
    put(raw, make_csv(days=7, final=False, tweak=cut({(7, 20): 0, (7, 24): 137, (7, 25): 0})))
    commit(raw, "2099-01-08T10:00:00+00:00")
    old, new = (gr.read_version(v, raw) for v in gr.history(raw)[("09", JAN)][-2:])
    rows = gr.compare(old, new).query("column == 'solar_curtailed_mw' and date == date.max()")
    t = gr._Tally()
    t.add(rows)
    assert (t.changed, t.flipped) == (2, 1)


def test_report_events_say_how_far_back_a_fetch_reached(raw):
    ev = gr.build(raw)["events"]
    assert [(e["seen_at"], e["oldest_day"], e["reaches_back_days"]) for e in ev] == [
        (T2, "2099-01-03", 1), (T3, "2099-01-01", 5)]
    assert ev[0]["columns"] == ["demand_mw", "solar_mw", "supply_total_mw"]
    assert ev[1]["max_slot"] == "2099-01-01 10:00" and ev[1]["max_abs_mw"] == 5


def test_two_fetches_on_one_day_both_count(raw):
    """a correction between a morning and an evening fetch has to show up at that age"""
    put(raw, make_csv(days=7, final=False, slots_last_day=10, tweak=edits(LATE_FIX)))
    commit(raw, "2099-01-06T20:00:00+00:00")  # 5:00 jst on 7 jan
    fix = {**LATE_FIX, (4, 24): {"太陽光発電実績": 21, "合計": 21, "エリア需要": 21}}
    put(raw, make_csv(days=7, final=False, slots_last_day=40, tweak=edits(fix)))
    commit(raw, "2099-01-07T11:00:00+00:00")  # 20:00 jst, same day
    ages = gr.build(raw)["areas"]["09"]["by_age"]["solar_mw"]
    assert ages["D+3 to D+7"]["changed"] == 1 and ages["D+3 to D+7"]["max_abs_mw"] == 21


def test_delay_is_measured_at_every_fetch(raw):
    d = gr.build(raw)["areas"]["09"]["delay"]
    # newest half hour ends 19:00 jst = the fetch time, every time
    assert (d["fetches"], d["min_hours"], d["max_hours"]) == (3, 0.0, 0.0)
    # a fetch that brought this area nothing new still counts: the delay grew by a day
    fetches = [pd.Timestamp(t) for t in (T1, T2)]
    newest = [(pd.Timestamp(T1), pd.Timestamp("2099-01-03 19:00", tz=gp.JST))]
    late = gr._delay(fetches, newest, fetches[0])
    assert (late["min_hours"], late["max_hours"]) == (0.0, 24.0)


def test_removed_slots_and_added_columns_are_reported_not_counted(raw):
    from test_grid_parse import HEADER_22
    put(raw, make_csv(days=5, final=False, header=HEADER_22, tweak=edits(LATE_FIX)))
    commit(raw, "2099-01-07T10:00:00+00:00")
    rep = gr.build(raw)
    assert rep["slots_removed"][0]["slots"] == 38
    blanks = rep["areas"]["09"]["blanks"]["thermal_curtailed_mw"]
    assert blanks == {"filled": 5 * 48, "blanked": 0}
    assert "thermal_curtailed_mw" not in rep["areas"]["09"]["columns"]
    md = gr.report_md(rep)
    assert "38 slots removed" in md and "240 blanks filled" in md


def test_month_going_final_is_recorded(raw):
    rep = gr.build(raw)
    assert rep["went_final"] == [] and rep["provisional_months"] == []  # no final month to compare with
    fix = {**LATE_FIX, (2, 2): {"水力": 4, "合計": 4, "エリア需要": 4}}
    put(raw, make_csv(days=31, final=True, tweak=edits(fix)))
    commit(raw, "2099-02-10T00:00:00+00:00")
    off = edits({(1, 5): {"エリア需要": 30}})
    put(raw, make_csv(days=9, month=2, final=False, tweak=off), "eria_jukyu_209902_09.csv")
    commit(raw, "2099-02-11T00:00:00+00:00")
    rep = gr.build(raw)
    assert [(w["file"], w["slots_changed"], w["columns"]["hydro_mw"]) for w in rep["went_final"]] == [(JAN, 1, 4.0)]
    assert rep["areas"]["09"]["past_month_files_changed"] == [JAN]
    assert [(p["file"], p["slots_gap_over_2mw"], p["max_gap_mw"]) for p in rep["provisional_months"]] == [
        ("eria_jukyu_209902_09.csv", 1, 30.0)]
    assert "went final at 2099-02-10 09:00 JST" in gr.report_md(rep)


def test_main_writes_both_files(raw, tmp_path, capsys):
    j, m = tmp_path / "r.json", tmp_path / "R.md"
    assert gr.main(["--raw", str(raw), "--out-json", str(j), "--out-md", str(m)]) == 0
    assert json.loads(j.read_text(encoding="utf-8")) == gr.build(raw)  # one row per line, nothing lost
    text = m.read_text(encoding="utf-8")
    for rule in gr.RULES:
        assert rule in text
    assert "still changing at D+2 or later" in capsys.readouterr().out


# ---------------------------------------------------------------- the real history

@pytest.fixture(scope="module")
def real():
    try:
        return gr.history(RAW)
    except gr.RevisionError as e:
        pytest.skip(str(e))


def test_real_history_ends_at_the_committed_files(real):
    csvs = {(p.parent.name, p.name) for p in RAW.glob("*/eria_jukyu_*.csv")}
    zipped = {("04", n) for p in RAW.glob("04/*.zip") for n in zipfile.ZipFile(p).namelist()}
    assert set(real) == csvs | zipped and len(zipped - csvs) >= 31  # chubu's months that exist only in zips
    for (area, name), vs in real.items():
        ages = [v.packed_at or v.seen_at for v in vs]
        assert ages == sorted(ages), name
    assert len(real[("09", "eria_jukyu_202612_09.csv")]) >= 11


def test_real_chubu_november_moved_after_the_zip_was_packed(real):
    """the 2026 zip (packed 2 december) and the november csv (downloaded 11 december JST) differ:
    solar up and その他 down by the same amount, and 13 changed values of solar curtailment"""
    a, b = (gr.read_version(v, RAW) for v in real[("04", "eria_jukyu_202611_04.csv")][:2])
    d = gr.compare(a, b)
    d = d[d["kind"] == "changed"]
    assert d["column"].value_counts().to_dict() == {"solar_mw": 264, "other_mw": 264, "solar_curtailed_mw": 13}
    wide = d.pivot(index="start", columns="column", values="delta")
    assert (wide["solar_mw"].fillna(0) + wide["other_mw"].fillna(0) == 0).all()


def test_real_as_of_has_nothing_from_the_future(real):
    """at every recorded moment, every half hour in the table had already ended"""
    vs = real[("07", "eria_jukyu_202612_07.csv")]
    only = {("07", "eria_jukyu_202612_07.csv"): vs}
    for v in vs:
        df = gr.as_of("07", v.seen_at, RAW, only)
        assert df["start"].max() + pd.Timedelta(minutes=30) <= v.seen_at


def test_real_chubu_moved_hydro_into_other_on_10_december(real):
    """2026-12-10: same totals, up to 88 MW moved from 水力 to その他"""
    a, b = (gr.read_version(v, RAW) for v in real[("04", "eria_jukyu_202612_04.csv")][:2])
    d = gr.compare(a, b)
    d = d[d["date"].astype(str) == "2026-12-10"].pivot(index="start", columns="column", values="delta")
    assert len(d) == 48 and d["other_mw"].max() == 88
    assert (d["hydro_mw"] + d["other_mw"] == 0).all() and (d["supply_total_mw"] == 0).all()


def test_one_bad_download_in_git_does_not_end_every_later_report(raw):
    """committed once, a broken copy is in the history for ever; the reports go round it"""
    from kaze.grid import finality as gf
    put(raw, b"SYNTHETIC, not a grid file\r\n")
    commit(raw, "2099-01-07T01:00:00+00:00")
    put(raw, make_csv(days=6, final=False, tweak=edits({**LATE_FIX, (2, 20): {"太陽光発電実績": 9}})))
    commit(raw, "2099-01-08T01:00:00+00:00")
    assert len(gr.history(raw)[("09", JAN)]) == 5
    with pytest.warns(UserWarning, match="doesn't parse"):
        rep = gr.build(raw)
    assert [e["slots_changed"] for e in rep["events"]] == [1, 1, 1]      # the good copies are still compared
    with pytest.warns(UserWarning, match="doesn't parse"):
        gf.build(raw)
