"""Tests for kaze.data.provenance: every link from a number to its published cell,
and what happens when one is broken. SYNTHETIC files (year 2099) in a small git repo;
the last tests walk the chain on the committed files."""
from __future__ import annotations

import hashlib
import json
import zipfile

import pandas as pd
import pytest
import yaml
from test_grid_parse import make_csv
from test_grid_revisions import T1, commit, git, put

from kaze.data import provenance as pv
from kaze.data import store as ds

JAN, FEB = "eria_jukyu_209901_09.csv", "eria_jukyu_209902_09.csv"


def manifest(raw, area="09"):
    files = {p.name: {"url": f"https://example.invalid/{p.name}", "bytes": p.stat().st_size,
                      "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
             for p in sorted((raw / area).iterdir()) if p.name != "manifest.json"}
    (raw / area / "manifest.json").write_text(json.dumps({"area": area, "files": files}), encoding="utf-8")


def marked(row, d, s):
    if (d, s) == (3, 24):
        row["太陽光出力制御量"] = "157"


@pytest.fixture
def raw(tmp_path):
    r = tmp_path / "repo" / "data" / "grid" / "raw"
    r.mkdir(parents=True)
    git(tmp_path / "repo", "init", "-q")
    put(r, make_csv(days=31, tweak=marked))
    manifest(r)
    commit(r, T1)
    return r


def test_a_half_hour_leads_to_one_published_cell(raw):
    c = pv.cell("09", "2099-01-03 12:00", "solar_curtailed_mw", raw)
    assert (c.value, c.cell, c.header) == (157, "157", "太陽光出力制御量")
    text = (raw / "09" / JAN).read_bytes().decode("cp932").splitlines()[c.line - 1]
    assert text.startswith("20990103,12:30") and ",157," in text  # kyushu writes the end of the half hour
    f = c.file
    assert (f.path, f.url) == (f"data/grid/raw/09/{JAN}", f"https://example.invalid/{JAN}")
    assert f.sha256 == hashlib.sha256((raw / "09" / JAN).read_bytes()).hexdigest()
    assert f.commit == git(raw, "rev-parse", "HEAD").strip() and f.recorded == "2099-01-03 10:00 UTC"


def test_times_in_utc_and_jst_are_the_same_cell(raw):
    assert pv.cell("09", "2099-01-03T03:00:00Z", "demand_mw", raw) == pv.cell("09", "2099-01-03 12:00", "demand_mw", raw)


def test_changed_bytes_break_the_chain(raw):
    p = raw / "09" / JAN
    p.write_bytes(p.read_bytes().replace(b",157,", b",158,"))
    with pytest.raises(pv.ProvenanceError, match="aren't the ones the fetch recorded"):
        pv.cell("09", "2099-01-03 12:00", "solar_curtailed_mw", raw)
    assert pv.verify(raw) == (1, [f"09/{JAN}: the bytes aren't the ones the fetch recorded"])


def test_a_new_file_has_no_commit_yet(raw):
    put(raw, make_csv(days=3, month=2, final=False), FEB)
    manifest(raw)
    f = pv.file_origin("09", "2099-02", raw)
    assert (f.commit, f.recorded) == (None, None) and f.url
    assert "not committed yet" in "\n".join(f.lines())


def test_a_month_in_a_zip_names_the_zip_and_the_csv_inside(raw):
    body = make_csv(days=28, month=2)
    with zipfile.ZipFile(raw / "09" / "eria_jukyu_2099.zip", "w") as z:
        z.writestr(zipfile.ZipInfo(FEB, (2099, 3, 2, 9, 44, 0)), body)
    manifest(raw)
    f = pv.cell("09", "2099-02-03 12:00", "demand_mw", raw).file
    assert (f.member, f.member_sha256, f.packed) == (FEB, hashlib.sha256(body).hexdigest(), "2099-03-02 09:44")
    assert f.sha256 != f.member_sha256 and f.url.endswith("eria_jukyu_2099.zip")


@pytest.mark.parametrize("args,match", [
    (("09", "2099-01-03 12:10", "demand_mw"), "not the start of a half hour"),
    (("09", "2099-01-03 12:00", "sunshine"), "unknown column"),
    (("09", "2098-01-03 12:00", "demand_mw"), "no file for 2098-01"),
    (("09", "2099-01-03 12:00", "biomass_curtailed_mw"), "no column for"),
    (("08", "2099-01-03 12:00", "demand_mw"), "no monthly files")])
def test_questions_without_an_answer_say_why(raw, args, match):
    with pytest.raises(pv.ProvenanceError, match=match):
        pv.cell(*args, raw)


def test_verify_lists_unlisted_and_missing_files(raw):
    put(raw, make_csv(days=3, month=2), FEB)
    n, problems = pv.verify(raw)
    assert n == 2 and problems == [f"09/{FEB}: on disk but not in manifest.json, so its url isn't recorded"]
    (raw / "09" / FEB).unlink()
    (raw / "09" / JAN).unlink()
    assert pv.verify(raw) == (0, [f"09/{JAN}: in manifest.json but not on disk"])


def ledger(tmp_path, mwh):
    row = {"fiscal_year": 2098, "solar_curtailed_mwh": mwh}
    p = tmp_path / "ledger.json"
    p.write_text(json.dumps({"areas": {"09": {"by_fiscal_year": [row], "by_month": [
        {"month": "2099-01", "solar_curtailed_mwh": mwh}]}}}), encoding="utf-8")
    return p


def test_a_total_is_added_up_again_and_must_agree(raw, tmp_path):
    d = ds.load("09", raw=raw, store=tmp_path / "store")
    mwh = d["solar_curtailed_mw"].sum() / 2
    kw = dict(raw=raw, store=tmp_path / "store")
    t = pv.total("09", fy=2098, ledger=ledger(tmp_path, round(mwh)), **kw)
    assert t["recomputed_mwh"] == mwh and [m["month"] for m in t["months"]] == ["2099-01"]
    assert t["months"][0]["file"].commit and "2099-01" in pv.total_text(t)
    assert pv.total("09", month="2099-01", ledger=ledger(tmp_path, round(mwh)), **kw)["half_hours"] == 31 * 48
    with pytest.raises(pv.ProvenanceError, match="different fetches"):
        pv.total("09", fy=2098, ledger=ledger(tmp_path, round(mwh) + 5), **kw)


# ---------------------------------------------------------------- the committed files

def test_real_files_all_match_their_manifests():
    n, problems = pv.verify()
    assert n > 250 and problems == []


def test_real_peak_of_17_may_2026():
    """the hour the first week note is about: kyushu, sunday noon"""
    c = pv.cell("09", "2026-05-17 12:00", "solar_curtailed_mw")
    assert c.value == float(c.cell) == 5361 and c.file.url.endswith("/eria_jukyu_202605_09.csv")


def test_real_import_shows_the_flipped_sign():
    c = pv.cell("04", "2024-05-03 11:30", "interconnector_mw")
    assert (c.value, c.cell, c.flipped, c.file.member) == (32, "-32", True, "eria_jukyu_202405_04.csv")


def test_real_ledger_total_of_a_closed_year():
    t = pv.total("09", fy=2025)
    assert len(t["months"]) == 12 and t["half_hours"] == 365 * 48
    assert abs(t["recomputed_mwh"] - t["ledger_mwh"]) <= 1
    assert pd.Series([m["mwh"] for m in t["months"]]).sum() == pytest.approx(t["recomputed_mwh"], abs=1)


def test_main_answers_and_explains(capsys):
    assert pv.main(["09", "2026-05-17 12:00"]) == 0
    assert "九州電力送配電" in capsys.readouterr().out
    assert pv.main(["09", "2023-05-17 12:00"]) == 1
    assert "it has 2024-03 to" in capsys.readouterr().err
    assert pv.main(["--verify"]) == 0


def test_the_workflow_checks_the_manifests_before_it_commits():
    text = (ds.ROOT / ".github" / "workflows" / "fetch-grid.yml").read_text(encoding="utf-8")
    steps = {s.get("name"): (i, s) for i, s in enumerate(yaml.safe_load(text)["jobs"]["fetch"]["steps"])}
    gate, commit_ = steps["Check raw files against their manifests"], steps["Commit changed files"]
    assert gate[0] < commit_[0] and "continue-on-error" not in gate[1] and "pipefail" in gate[1]["run"]
    assert "steps.provenance.outcome" in commit_[1]["run"].split("git add")[0]
    for made in ("data/grid/FINALITY.md", "data/grid/finality.json", "data/grid/finality.svg", "data/quality.json", "data/QUALITY.md"):
        assert made in commit_[1]["run"] and (ds.ROOT / made).exists()
