"""Tests for kaze/weather/index.py (day 18): capacity-weighted weather per area.

Every case is hand-made: SYNTHETIC points, capacities and weather values small
enough to check by hand. The release date 2099-01-31 says they aren't real.
"""
from __future__ import annotations

import csv
import math

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kaze.capacity import build
from kaze.capacity.municipality import PREFECTURES
from kaze.weather import index as wi
from kaze.weather import points as wp
from kaze.weather.parse import JST

AS_OF = "2099-01-31"
PTS = [
    wp.Point("aa", "A-city", 35.0, 139.0, "03", name_ja="東京都"),
    wp.Point("bb", "B-city", 36.0, 140.0, "03", name_ja="茨城県"),
    wp.Point("cc", "C-city", 34.0, 135.0, "06", name_ja="大阪府"),
]


def row(pref, area, kind="solar", status="operating", output="0.0", pv="", split="no", as_of=AS_OF):
    return {"as_of": as_of, "pref_code": "", "prefecture": pref, "area": area, "split": split, "kind": kind,
            "status": status, "facilities": "1", "output_kw": output, "pv_kw": pv}


def table():
    """東京 300 kW, 茨城 100 kW (+ things that must not count), 大阪 50 kW."""
    return [
        row("東京都", "03", output="300.0", pv="400.0"),
        row("東京都", "03", status="not_reported", output="1000.0", pv="1000.0"),  # not built: left out
        row("東京都", "03", kind="wind_onshore", output="5000.0"),                 # not solar: left out
        row("茨城県", "03", output="100.0", pv="100.0"),
        row("大阪府", "06", output="50.0", pv="60.0", split="no"),
    ]


def hours(n=3, start="2099-01-01 10:00"):
    return pd.date_range(start, periods=n, freq="h", tz=JST)


def obs(values: dict[str, list[float | None]], area_of=None, start="2099-01-01 10:00"):
    """Long table: point -> GHI per hour (other columns derived from it)."""
    area_of = area_of or {p.id: p.area for p in PTS}
    rows = []
    for pid, vals in values.items():
        for t, v in zip(hours(len(vals), start), vals):
            v = np.nan if v is None else float(v)
            rows.append({"time": t, "area": area_of[pid], "point": pid, "ghi_wm2": v, "dni_wm2": v,
                         "dhi_wm2": v / 2, "temp_c": 10.0, "cloud_pct": 50.0, "source_file": "SYNTHETIC"})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ weights

def test_weights_by_operating_solar_output():
    w = wi.capacity_weights(PTS, table()).set_index("point")
    assert w.loc["aa", "capacity_kw"] == 300.0
    assert w.loc["bb", "capacity_kw"] == 100.0
    assert w.loc["aa", "weight"] == pytest.approx(0.75)
    assert w.loc["bb", "weight"] == pytest.approx(0.25)
    assert w.loc["cc", "weight"] == pytest.approx(1.0)
    assert set(w["as_of"]) == {AS_OF}
    assert w.loc["aa", "basis"] == "capacity (solar, operating, output_kw)"


def test_weights_by_panels_or_including_not_reported():
    w = wi.capacity_weights(PTS, table(), measure="pv_kw").set_index("point")
    assert w.loc["aa", "weight"] == pytest.approx(400 / 500)
    w = wi.capacity_weights(PTS, table(), status=("operating", "not_reported")).set_index("point")
    assert w.loc["aa", "capacity_kw"] == 1300.0
    assert w.loc["aa", "weight"] == pytest.approx(1300 / 1400)


def test_split_prefecture_is_flagged():
    t = table()
    t[3] = row("茨城県", "03", output="100.0", split="yes")
    w = wi.capacity_weights(PTS, t).set_index("point")
    assert bool(w.loc["bb", "split"]) and not bool(w.loc["aa", "split"])


def test_prefecture_without_solar_gets_weight_zero():
    t = [r for r in table() if r["prefecture"] != "茨城県"] + [row("茨城県", "03", kind="wind_onshore", output="9.0")]
    w = wi.capacity_weights(PTS, t).set_index("point")
    assert w.loc["bb", "weight"] == 0.0 and w.loc["aa", "weight"] == 1.0


@pytest.mark.parametrize("change, message", [
    (lambda t: t + [row("京都府", "06", as_of="2099-02-28")], "releases"),
    (lambda t: [r for r in t if r["prefecture"] != "茨城県"], "isn't in the capacity table"),
    (lambda t: [r if r["prefecture"] != "茨城県" else {**r, "area": "02"} for r in t], "is in area 02"),
    (lambda t: [r if r["prefecture"] != "大阪府" else {**r, "output_kw": "0.0"} for r in t], "no solar capacity"),
    (lambda t: [r if r["prefecture"] != "大阪府" else {**r, "output_kw": "-5"} for r in t], "output_kw"),
    (lambda t: [r if r["prefecture"] != "大阪府" else {**r, "output_kw": ""} for r in t], "no output_kw"),
    (lambda t: t + [row("東京都", "04", kind="hydro")], "areas 03 and 04"),
])
def test_weights_refuse_a_table_that_doesnt_make_sense(change, message):
    with pytest.raises(wi.WeightError, match=message):
        wi.capacity_weights(PTS, change(table()))


def test_unknown_measure_refused():
    with pytest.raises(wi.WeightError, match="measure"):
        wi.capacity_weights(PTS, table(), measure="facilities")


def test_equal_weights_and_fallback(tmp_path):
    w = wi.equal_weights(PTS).set_index("point")
    assert w.loc["aa", "weight"] == 0.5 and w.loc["cc", "weight"] == 1.0
    assert set(w["basis"]) == {"equal"}
    missing = tmp_path / "prefecture.csv"
    with pytest.raises(wi.WeightError, match="fetch-capacity"):
        wi.load_weights(missing, PTS)
    assert set(wi.load_weights(missing, PTS, fallback=True)["basis"]) == {"equal"}


def test_load_weights_reads_the_csv(tmp_path):
    path = tmp_path / "prefecture.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=build.FIELDS_P, lineterminator="\n")
        w.writeheader()
        w.writerows(table())
    got = wi.load_weights(path, PTS, fallback=True).set_index("point")
    assert got.loc["aa", "weight"] == pytest.approx(0.75)  # file there: no fallback


def test_check_weights():
    w = wi.capacity_weights(PTS, table())
    wi.check_weights(w)
    with pytest.raises(wi.WeightError, match="sum to 1"):
        wi.check_weights(w.assign(weight=w["weight"] * 0.9))
    with pytest.raises(wi.WeightError, match="twice"):
        wi.check_weights(pd.concat([w, w.iloc[[0]]]))
    with pytest.raises(wi.WeightError, match="finite"):
        wi.check_weights(w.assign(weight=[np.nan, 1.0, 1.0]))


def test_every_real_point_gets_a_weight_from_a_complete_table():
    """The real point list (day 15) against a SYNTHETIC table for all 47
    prefectures in the areas day 17's rule gives them."""
    pts = wp.load_points()
    areas = build.prefecture_areas()
    t = [row(p, a, output=f"{100 + i}.0") for i, (p, a) in enumerate(areas.items())]
    w = wi.capacity_weights(pts, t)
    wi.check_weights(w)
    assert len(w) == len(pts) == 46  # Okinawa has no point and no grid data yet
    assert sorted(w["area"].unique()) == wp.GRID_AREAS
    assert set(w["prefecture"]) == set(PREFECTURES) - {"沖縄県"}


# ------------------------------------------------------------------ the index

def test_index_is_the_weighted_mean_by_hand():
    w = wi.capacity_weights(PTS, table())
    x = wi.area_index(obs({"aa": [100, 200, 0], "bb": [500, 0, 0], "cc": [40, 50, 60]}), w)
    tokyo = x[x["area"] == "03"].reset_index(drop=True)
    # 0.75·100 + 0.25·500 = 200; 0.75·200 + 0.25·0 = 150; night stays 0
    assert tokyo["ghi_wm2"].tolist() == pytest.approx([200.0, 150.0, 0.0])
    assert tokyo["dhi_wm2"].tolist() == pytest.approx([100.0, 75.0, 0.0])
    assert tokyo["temp_c"].tolist() == pytest.approx([10.0] * 3)
    assert tokyo["coverage"].tolist() == pytest.approx([1.0] * 3)
    assert tokyo["points"].tolist() == [2, 2, 2]
    kansai = x[x["area"] == "06"]
    assert kansai["ghi_wm2"].tolist() == pytest.approx([40.0, 50.0, 60.0])  # one point: itself
    assert list(x.columns) == ["time", "area", "ghi_wm2", "dni_wm2", "dhi_wm2", "temp_c", "cloud_pct",
                               "coverage", "points"]


def test_capacity_weighting_differs_from_a_plain_mean():
    w = wi.capacity_weights(PTS, table())
    o = obs({"aa": [100], "bb": [500], "cc": [0]})
    cw = wi.area_index(o, w)
    eq = wi.area_index(o, wi.equal_weights(PTS))
    assert cw.loc[cw["area"] == "03", "ghi_wm2"].item() == pytest.approx(200.0)
    assert eq.loc[eq["area"] == "03", "ghi_wm2"].item() == pytest.approx(300.0)


def test_missing_point_makes_the_hour_missing_not_shifted():
    w = wi.capacity_weights(PTS, table())
    o = obs({"aa": [100, 100], "bb": [500, None], "cc": [1, 1]})
    x = wi.area_index(o, w)
    tokyo = x[x["area"] == "03"].reset_index(drop=True)
    assert tokyo.loc[0, "ghi_wm2"] == pytest.approx(200.0)
    assert math.isnan(tokyo.loc[1, "ghi_wm2"])  # not 100: that would be aa alone
    assert tokyo.loc[1, "coverage"] == pytest.approx(0.75)
    assert tokyo.loc[1, "points"] == 1
    # asked for less coverage, it averages over what is there
    y = wi.area_index(o, w, min_coverage=0.7)
    assert y[y["area"] == "03"]["ghi_wm2"].tolist() == pytest.approx([200.0, 100.0])
    z = wi.area_index(o, w, min_coverage=0.8)
    assert math.isnan(z[z["area"] == "03"]["ghi_wm2"].iloc[1])


def test_a_point_absent_from_the_table_for_an_hour_counts_as_missing():
    w = wi.capacity_weights(PTS, table())
    o = obs({"aa": [100, 100], "bb": [500], "cc": [1, 1]})  # bb has no row for the 2nd hour
    tokyo = wi.area_index(o, w).query("area == '03'").reset_index(drop=True)
    assert tokyo.loc[0, "ghi_wm2"] == pytest.approx(200.0)
    assert math.isnan(tokyo.loc[1, "ghi_wm2"]) and tokyo.loc[1, "coverage"] == pytest.approx(0.75)


def test_zero_weight_point_missing_doesnt_matter():
    t = [r for r in table() if r["prefecture"] != "茨城県"] + [row("茨城県", "03", kind="wind_onshore", output="9.0")]
    w = wi.capacity_weights(PTS, t)
    x = wi.area_index(obs({"aa": [100], "bb": [None], "cc": [1]}), w)
    assert x.loc[x["area"] == "03", "ghi_wm2"].item() == pytest.approx(100.0)


def test_one_point_in_one_area_only():
    w = wi.capacity_weights(PTS, table())
    x = wi.area_index(obs({"cc": [7, 8]}), w)
    assert x["area"].unique().tolist() == ["06"]


@pytest.mark.parametrize("bad, message", [
    (lambda o: o.assign(point=o["point"].replace("cc", "zz")), "no weight"),
    (lambda o: o.assign(area=o["area"].where(o["point"] != "cc", "07")), "another area"),
    (lambda o: pd.concat([o, o.iloc[[0]]]), "twice"),
])
def test_index_refuses_rows_it_cant_place(bad, message):
    w = wi.capacity_weights(PTS, table())
    with pytest.raises(wi.WeightError, match=message):
        wi.area_index(bad(obs({"aa": [1], "bb": [2], "cc": [3]})), w)


@pytest.mark.parametrize("cov", [0, -0.1, 1.5])
def test_min_coverage_must_make_sense(cov):
    with pytest.raises(wi.WeightError, match="min_coverage"):
        wi.area_index(obs({"aa": [1]}), wi.capacity_weights(PTS, table()), min_coverage=cov)


def test_empty_input_gives_an_empty_table():
    o = obs({"aa": [1]}).iloc[0:0]
    x = wi.area_index(o, wi.capacity_weights(PTS, table()))
    assert x.empty and "coverage" in x.columns


def test_forecasts_keep_leads_apart_and_take_the_latest_available_by():
    w = wi.capacity_weights(PTS, table())
    t = hours(1)[0]
    rows = []
    for lead, (a, b) in {1: (100, 500), 2: (0, 400)}.items():
        for pid, v, avail in (("aa", a, "2098-12-31 00:00"), ("bb", b, "2098-12-31 01:00")):
            rows.append({"time": t, "area": "03", "point": pid, "model": "jma_msm", "lead_days": lead,
                         "ghi_wm2": float(v), "dni_wm2": 0.0, "dhi_wm2": 0.0, "temp_c": 0.0, "cloud_pct": 0.0,
                         "available_by": pd.Timestamp(avail, tz=JST) - pd.Timedelta(days=lead - 1),
                         "source_file": "SYNTHETIC"})
    raw = wi.area_index(pd.DataFrame(rows), w)
    assert list(raw.columns[:4]) == ["time", "area", "model", "lead_days"]
    assert raw["available_by"].iloc[0].tzinfo is not None
    x = raw.set_index("lead_days")
    assert x.loc[1, "ghi_wm2"] == pytest.approx(200.0)
    assert x.loc[2, "ghi_wm2"] == pytest.approx(100.0)
    assert x.loc[1, "available_by"] == pd.Timestamp("2098-12-31 01:00", tz=JST)
    assert x.loc[2, "available_by"] == pd.Timestamp("2098-12-30 01:00", tz=JST)


@settings(max_examples=60, deadline=None)
@given(caps=st.lists(st.floats(0.0, 1e6), min_size=2, max_size=2).filter(lambda c: sum(c) > 0),
       ghi=st.lists(st.floats(0.0, 1412.0), min_size=2, max_size=2))
def test_index_stays_between_its_points(caps, ghi):
    t = [row("東京都", "03", output=str(caps[0])), row("茨城県", "03", output=str(caps[1])),
         row("大阪府", "06", output="1.0")]
    w = wi.capacity_weights(PTS, t)
    assert w.groupby("area")["weight"].sum().tolist() == pytest.approx([1.0, 1.0])
    v = wi.area_index(obs({"aa": [ghi[0]], "bb": [ghi[1]], "cc": [0]}), w)
    got = v.loc[v["area"] == "03", "ghi_wm2"].item()
    assert min(ghi) - 1e-6 <= got <= max(ghi) + 1e-6


def test_load_index_with_given_weights(tmp_path):
    """load_index reads raw months from disk; an empty folder gives nothing."""
    x = wi.load_index(weights=wi.equal_weights(PTS), raw=tmp_path)
    assert x.empty


# ------------------------------------------------------------------ report

def test_report_before_the_capacity_table_exists(tmp_path):
    out = tmp_path / "INDEX.md"
    text = wi.write_report(out, pref_csv=tmp_path / "missing.csv", raw=tmp_path, points=PTS)
    assert out.read_text(encoding="utf-8") == text
    assert "not built yet" in text and "3 points in 2 areas" in text
    assert "Open-Meteo" in text and "fit-portal" in text  # both credits


def test_report_with_weights_and_comparison():
    w = wi.capacity_weights(PTS, table())
    o = obs({"aa": [100, 0], "bb": [500, 0], "cc": [40, 0]})
    text = wi.build_report(w, o, PTS)
    assert "release as of 2099-01-31" in text
    assert "| 03 Tokyo | aa | 東京都 | 0.3 | 75.0% |  |" in text
    assert "| 03 Tokyo | 2 | aa 75.0% | 0.0% | 50.0% |" in text
    # one daylight hour: plain 300, weighted 200, diff 100
    assert "| 03 Tokyo | 1 | 2099-01-01 | 2099-01-01 | 300.0 | 200.0 | 100.0 | 100.0 |" in text
    assert "| 06 Kansai | 1 | 2099-01-01 | 2099-01-01 | 40.0 | 40.0 | 0.0 | 0.0 |" in text
    assert wi.build_report(w, o, PTS) == text  # no date of its own: same data, same file


def test_compare_skips_night_and_incomplete_hours():
    w = wi.capacity_weights(PTS, table())
    c = wi.compare(obs({"aa": [100, 0, 50], "bb": [500, 0, None], "cc": [1, 0, 1]}), w).set_index("area")
    assert c.loc["03", "hours"] == 1  # night (0) and the hour bb is missing are left out
    assert c.loc["06", "hours"] == 2


def test_committed_report_is_the_stub_until_capacity_lands():
    """data/weather/INDEX.md is rebuilt by the workflows; while
    data/capacity/prefecture.csv isn't there it must be the stub."""
    committed = (wp.ROOT / "data" / "weather" / "INDEX.md").read_text(encoding="utf-8")
    if wi.PREF_CSV.exists():
        assert "## weights (FIT/FIP release as of" in committed or "not built yet" in committed
    else:
        assert committed == wi.build_report(None, None, wp.load_points())
