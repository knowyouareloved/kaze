"""Tests for kaze.grid.summary (day 06).

The tables built here are SYNTHETIC (made-up numbers, simple enough to check
by hand). The last test checks the committed summary.json against the real
files' basic shape, without asserting any particular number."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest
from test_grid_parse import make_csv, start_csv

from kaze.grid import parse as gp
from kaze.grid import summary as gs

ROOT = Path(__file__).resolve().parents[1]


def synthetic_table(area: str = "09", days: int = 2, **kw) -> pd.DataFrame:
    """SYNTHETIC two-day table in the tidy format (Kyushu-style file)."""
    return gp.parse_bytes(make_csv(days=days, **kw), area=area)


def test_share_is_energy_weighted_and_handles_zero():
    assert gs._share(50.0, 200.0) == 0.25
    assert gs._share(1.0, 0.0) is None
    assert gs._share(float("nan"), 1.0) is None


def test_summarize_by_hand():
    df = synthetic_table()
    out = gs.summarize(df)
    assert out["months"] == ["2099-01"]
    assert len(out["solar_share"]) == 1 and len(out["solar_share"][0]) == 24
    # SYNTHETIC demand is 7430 MW at night (no solar) …
    assert out["solar_share"][0][0] == 0.0
    # … and at hour 12 (slots 24 and 25) solar is 4000 MW in both slots after
    # curtailment, with 2000 and 1400 MW curtailed; demand = supply_total
    rows = df[df["start"].dt.hour == 12]
    expect = round(rows["solar_mw"].sum() / rows["demand_mw"].sum(), 4)
    assert out["solar_share"][0][12] == expect
    pot = round((rows["solar_mw"] + rows["solar_curtailed_mw"]).sum() / rows["demand_mw"].sum(), 4)
    assert out["potential_solar_share"][0][12] == pot
    assert pot > expect                                  # curtailment makes potential larger
    m = out["by_month"][0]
    assert m["days"] == 2 and m["complete_days"] == 2 and m["final"] is True
    assert m["solar_mwh"] == round(df["solar_mw"].sum() * 0.5)
    assert out["peak_cell"]["solar_share"] == max(v for v in out["solar_share"][0] if v is not None)


def test_hour_comes_from_the_slot_start_in_both_conventions():
    # slot 0 is 00:00-00:30 whether the file writes it as 0:30 (end) or 0:00 (start)
    end = gs.summarize(gp.parse_bytes(make_csv(days=1, final=False), area="09"))
    start = gs.summarize(gp.parse_bytes(start_csv(days=1), area="08"))
    assert end["solar_share"] == start["solar_share"]


def test_partial_day_counts_but_is_not_complete():
    df = synthetic_table(days=2, final=False, slots_last_day=20)
    m = gs.summarize(df)["by_month"][0]
    assert m["days"] == 2 and m["complete_days"] == 1 and m["final"] is False


def test_missing_hours_are_none():
    df = synthetic_table(days=1, final=False, slots_last_day=20)  # slots 0..19 = hours 0..9
    share = gs.summarize(df)["solar_share"][0]
    assert share[9] is not None and share[10] is None


def test_summarize_rejects_empty_and_mixed_areas():
    with pytest.raises(ValueError):
        gs.summarize(synthetic_table().iloc[0:0])
    mixed = pd.concat([synthetic_table("09"), synthetic_table("09").assign(area="08")])
    with pytest.raises(ValueError):
        gs.summarize(mixed)


@pytest.mark.parametrize("share,color", [(None, gs.EMPTY), (0.0, gs.ZERO), (-0.01, gs.ZERO),
                                         (0.01, gs.RAMP[0]), (0.79, gs.RAMP[-1]), (1.5, gs.RAMP[-1])])
def test_color_for(share, color):
    assert gs.color_for(share, vmax=0.8) == color


def test_color_ramp_is_monotonic_light_to_dark():
    def lum(h):
        r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    ls = [lum(c) for c in gs.RAMP]
    assert ls == sorted(ls, reverse=True)


def test_heatmap_svg_has_a_cell_per_month_and_hour_with_a_tooltip():
    block = {"name": "Test", "credit": "SYNTHETIC", **gs.summarize(synthetic_table())}
    svg = gs.heatmap_svg("09", block)
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert len(re.findall(r"<title>2099-01 \d\d:00", svg)) == 24
    assert "Test (09)" in svg and "SYNTHETIC" in svg


def test_build_and_write(tmp_path):
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    (raw / "08").mkdir()
    (raw / "04").mkdir()                       # an area with no csv files is skipped, not an error
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=2))
    (raw / "08" / "eria_jukyu_209901_08.csv").write_bytes(start_csv(days=2))
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps({"areas": {"09": {"credit": "SYNTHETIC credit"}}}), encoding="utf-8")
    s = gs.build(raw, sources)
    assert set(s["areas"]) == {"08", "09"}
    assert s["skipped"] == {"04": "no monthly csv files"}
    assert s["areas"]["09"]["credit"] == "SYNTHETIC credit"
    assert s["areas"]["08"]["validation"]["errors"] == []
    out_json, out_svg = tmp_path / "summary.json", tmp_path / "svg"
    written = gs.write(s, out_json, out_svg)
    assert len(written) == 3
    first = out_json.read_bytes()
    gs.write(gs.build(raw, sources), out_json, out_svg)
    assert out_json.read_bytes() == first      # same inputs, same bytes (no timestamp)


def test_unparseable_area_is_skipped_with_the_reason(tmp_path):
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(b"not,a,grid,file\n")
    s = gs.build(raw, tmp_path / "missing.json")
    assert s["areas"] == {} and s["skipped"]["09"].startswith("parse error")


SUMMARY = ROOT / "data" / "grid" / "summary.json"


@pytest.mark.skipif(not SUMMARY.exists(), reason="summary.json not built yet")
def test_committed_summary_is_well_formed():
    s = json.loads(SUMMARY.read_text(encoding="utf-8"))
    assert s["areas"], "no areas"
    for area, b in s["areas"].items():
        assert len(b["solar_share"]) == len(b["months"]) == len(b["by_month"])
        for row_s, row_p in zip(b["solar_share"], b["potential_solar_share"]):
            assert len(row_s) == 24
            for v, p in zip(row_s, row_p):
                if v is not None:
                    assert p >= v - 1e-9          # potential never below delivered
        assert (ROOT / "site" / "heatmaps" / f"solar-share-{area}.svg").exists()
