"""Tests for kaze.publish (day 12), the data file behind the web page.

The tables are SYNTHETIC (the made-up file from test_grid_parse). The last
test runs on the two committed inputs and checks shape, not particular values."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from test_grid_parse import make_csv

from kaze import publish
from kaze.grid import curtailment as gc
from kaze.grid import parse as gp
from kaze.grid import summary as gs

ROOT = Path(__file__).resolve().parents[1]


def inputs() -> tuple[dict, dict]:
    """SYNTHETIC summary + ledger for one area, two days."""
    df = gp.parse_bytes(make_csv(days=2), area="09")
    head = {"name": "Kyushu", "first": str(df["start"].min()), "last": str(df["start"].max())}
    summary = {"areas": {"09": {**head, "credit": "Source: SYNTHETIC", **gs.summarize(df)}}}
    ledger = {"material_day_mwh": gc.MATERIAL_DAY_MWH, "areas": {"09": {**head, **gc.ledger(df)}}}
    return summary, ledger


def test_curtailed_share_is_potential_minus_delivered():
    summary, ledger = inputs()
    page = publish.build(summary, ledger)
    (a,), s = page["areas"], summary["areas"]["09"]
    assert any(v > 0 for v in a["curtailed_share"][0])
    for got, p, d in zip(a["curtailed_share"][0], s["potential_solar_share"][0], s["solar_share"][0], strict=True):
        assert got == pytest.approx(p - d, abs=1e-9)
    assert a["solar_share"] == s["solar_share"]


def test_missing_cells_stay_missing():
    assert publish._curtailed_share([0.5, None], [0.25, None]) == [0.25, None]


def test_potential_below_delivered_is_an_error():
    with pytest.raises(ValueError, match="below the delivered"):
        publish._curtailed_share([0.2], [0.3])


def test_monthly_numbers_come_straight_from_the_ledger():
    summary, ledger = inputs()
    (a,) = publish.build(summary, ledger)["areas"]
    for row, want in zip(a["months"], ledger["areas"]["09"]["by_month"], strict=True):
        assert row == {k: want[k] for k in row}
    for row, want in zip(a["fiscal_years"], ledger["areas"]["09"]["by_fiscal_year"], strict=True):
        assert row == {k: want[k] for k in row}


def test_inputs_from_different_fetches_are_refused():
    summary, ledger = inputs()
    stale = copy.deepcopy(ledger)
    stale["areas"]["09"]["last"] = "2098-12-31 23:30:00+09:00"
    with pytest.raises(ValueError, match="area 09: last slot differs"):
        publish.build(summary, stale)


def test_an_area_in_only_one_input_is_refused():
    summary, ledger = inputs()
    ledger["areas"]["03"] = ledger["areas"]["09"]
    with pytest.raises(ValueError, match=r"\['03'\] are in only one"):
        publish.build(summary, ledger)


def test_no_areas_is_refused():
    with pytest.raises(ValueError, match="no areas"):
        publish.build({"areas": {}}, {"areas": {}, "material_day_mwh": 20})


def test_table_shows_the_three_newest_fiscal_years():
    summary, ledger = inputs()   # SYNTHETIC january 2099 = fiscal year 2098
    assert publish.build(summary, ledger)["fiscal_years"] == [2096, 2097, 2098]


def test_file_is_valid_json_and_the_same_every_time(tmp_path):
    summary, ledger = inputs()
    page = publish.build(summary, ledger)
    assert json.loads(publish.dumps(page)) == page
    (tmp_path / "s.json").write_text(json.dumps(summary), encoding="utf-8")
    (tmp_path / "c.json").write_text(json.dumps(ledger), encoding="utf-8")
    out = tmp_path / "site" / "areas.json"
    args = ["--summary", str(tmp_path / "s.json"), "--ledger", str(tmp_path / "c.json"), "--out", str(out)]
    assert publish.main(args) == 0
    first = out.read_bytes()
    assert publish.main(args) == 0
    assert out.read_bytes() == first == publish.dumps(page).encode()


def test_real_inputs_build():
    page = publish.build(json.loads(publish.SUMMARY.read_text(encoding="utf-8")),
                         json.loads(publish.LEDGER.read_text(encoding="utf-8")))
    for a in page["areas"]:
        assert len(a["months"]) == len(a["solar_share"]) == len(a["curtailed_share"])
        assert all(len(row) == 24 for row in a["solar_share"] + a["curtailed_share"])
        assert a["credit"], f"area {a['code']} has no source credit"
