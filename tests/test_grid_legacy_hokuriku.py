"""Tests for Hokuriku's older hourly files (day 24): the `names_over_units` layout in
kaze.grid.legacy_formats and the file list in kaze.grid.legacy.SOURCES["05"].

The REAL_ snippets are rows of real files, copied from the operator's archive page
(https://www.rikuden.co.jp/nw_jyukyudata/area_jisseki.html) on 2026-12-30
(credit: 北陸電力送配電, エリア需給実績). Everything else is SYNTHETIC: made-up hours of
the year 2099 that add up exactly, in the same layout."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from test_grid_fetch import FakeResponse, FakeSession

from kaze.data import store as ds
from kaze.grid import fetch as gf
from kaze.grid import legacy
from kaze.grid import legacy_formats as lf

ROOT = Path(__file__).resolve().parents[1]

NOTES = ("※データは速報値であり、推計値などが含まれます,,,,,,,,,,,,,\n"
         "※データは過去にさかのぼり修正する場合があります,,,,,,,,,,,,,\n"
         "※四捨五入の関係で合計が合わないことがあります,,,,,,,,,,,,,\n"
         "※例えば、0:00の実績値は、0時00分から1時00分までの1時間平均値を示します,,,,,,,,,,,,,\n")
NAMES = ",,エリア需要,原子力,火力,水力,地熱,バイオマス,太陽光実績,太陽光抑制量,風力実績,風力抑制量,揚水,連系線\n"
UNITS = "DATE,TIME,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh,MWh\n"
HEAD = NOTES + NAMES + UNITS
REAL_2016 = HEAD + ("2016/4/1,0:00,2929,0,2395,661,0,10,0,0,12,0,0,-148\n"
                    "2016/4/1,1:00,3072,0,2349,714,0,10,0,0,9,0,0,-10\n"
                    "2016/4/1,2:00,3265,0,2472,842,0,10,0,0,8,0,0,-67\n")
# the first hours with solar curtailed in these files; 地熱 blank, as from 2017-01 on
REAL_2023_CURTAILED = HEAD + ("2023/4/8,9:00,2882,0,1000,1397,,69,85,13,12,5,0,320\n"
                              "2023/4/8,10:00,2833,0,778,1345,,67,322,49,28,12,0,294\n"
                              "2023/4/8,11:00,2806,0,652,1388,,67,574,87,64,28,0,60\n")
# the last rows of the last file, with the operator's CRLF line ends
REAL_2024_LAST = (HEAD + "2024/3/31,22:00,2432,0,1242,1283,,67,0,0,2,0,0,-161\n"
                  "2024/3/31,23:00,2374,0,1162,1287,,66,0,0,4,0,0,-143\n").replace("\n", "\r\n")

COLS = ["エリア需要", "原子力", "火力", "水力", "地熱", "バイオマス", "太陽光実績", "太陽光抑制量", "風力実績", "風力抑制量",
        "揚水", "連系線"]


def parse(text: str) -> pd.DataFrame:
    return legacy.parse_bytes(text.encode("cp932"), "05", "file.csv")


def hour_values(h: int) -> dict:
    """SYNTHETIC: 300 MW come in over the interconnector (published positive), 20% of the noon solar is switched off."""
    solar = max(0, 800 - 160 * abs(h - 12))
    off = int(solar * 0.2)
    v = {"原子力": 0, "火力": 1500 + 10 * h, "水力": 700, "地熱": "", "バイオマス": 60, "太陽光実績": solar - off,
         "太陽光抑制量": off, "風力実績": 40, "風力抑制量": 0, "揚水": -50, "連系線": 300}
    return v | {"エリア需要": sum(x for k, x in v.items() if "抑制量" not in k and x != "")}


def month_csv(year: int, month: int, days: int, *, trailing_blank_rows: int = 2) -> str:
    """SYNTHETIC: one month in Hokuriku's layout, with the rows of only commas some real files end with."""
    body = "".join(f"{year}/{month}/{d},{h}:00," + ",".join(str(hour_values(h)[c]) for c in COLS) + "\n"
                   for d in range(1, days + 1) for h in range(24))
    return HEAD + body + ",,,,,,,,,,,,,\n" * trailing_blank_rows


# ---------------------------------------------------------------- real rows

@pytest.mark.parametrize("text,first,demand,exports", [
    (REAL_2016, "2016-04-01 00:00", 2929, 148),
    (REAL_2023_CURTAILED, "2023-04-08 09:00", 2882, -320),
    (REAL_2024_LAST, "2024-03-31 22:00", 2432, 161)])
def test_real_rows_read_and_balance(text, first, demand, exports):
    df = parse(text)
    assert df["start"].iloc[0].strftime("%Y-%m-%d %H:%M") == first
    assert df["demand_mw"].iloc[0] == demand
    assert df["interconnector_mw"].iloc[0] == exports  # tidy: + = export, so the published sign is flipped
    assert df.attrs == {"unit": "MWh", "time_label": "start", "interconnector_sign": "import", "total_computed": True}
    # no 合計 in the file: generation − exports, within the rounding the notes warn about
    assert ((df["supply_total_mw"] - df["demand_mw"]).abs() <= legacy.BALANCE_MW).all()
    assert set(df["resolution_min"]) == {60} and set(df["area"]) == {"05"}


def test_real_curtailment_and_blank_geothermal():
    df = parse(REAL_2023_CURTAILED)
    assert df["solar_curtailed_mw"].tolist() == [13, 49, 87] and df["solar_mw"].tolist() == [85, 322, 574]
    assert df["geothermal_mw"].isna().all()


# ---------------------------------------------------------------- SYNTHETIC: the reader's rules

def test_a_synthetic_month_validates():
    df = parse(month_csv(2099, 6, 30))
    assert len(df) == 30 * 24
    rep = legacy.validate(df)
    assert rep.ok, rep.errors
    assert rep.warnings == [f"{30 * 24} blank values in geothermal_mw, kept as NaN"]
    noon = df[df["hour"] == 12].iloc[0]
    assert (noon["solar_mw"], noon["solar_curtailed_mw"], noon["interconnector_mw"]) == (640, 160, -300)


def test_time_is_the_start_of_the_hour():
    df = parse(month_csv(2099, 1, 1))
    assert df["start"].min().strftime("%H:%M") == "00:00" and df["start"].max().strftime("%H:%M") == "23:00"
    with pytest.raises(legacy.ParseError, match="isn't H:00"):
        parse(HEAD + "2099/1/1,0:30," + ",".join(str(hour_values(0)[c]) for c in COLS) + "\n")


@pytest.mark.parametrize("bad,match", [
    (UNITS.replace("MWh,MWh\n", "MWh,MW\n"), "different units"),
    (UNITS.replace("MWh", "GWh"), "unknown unit"),
    (UNITS.rsplit(",", 1)[0] + "\n", "12 column names but 11 units"),
])
def test_the_unit_row_must_be_whole_and_one_known_unit(bad, match):
    text = NOTES + NAMES + bad + "2016/4/1,0:00,2929,0,2395,661,0,10,0,0,12,0,0,-148\n"
    with pytest.raises(legacy.ParseError, match=match):
        parse(text)


def test_an_unknown_column_stops_the_file():
    text = month_csv(2099, 1, 1).replace(",火力,", ",火力計,")  # made-up name
    with pytest.raises(legacy.ParseError, match=r"unknown column\(s\) \['火力計'\]"):
        parse(text)


def test_rows_that_dont_add_up_stop_the_file():
    lines = month_csv(2099, 1, 1).splitlines(keepends=True)
    out = []
    for line in lines:
        if line.startswith("2099/1/1,"):
            cells = line.rstrip("\n").split(",")
            cells[2] = str(int(cells[2]) + 50)  # demand 50 MW more than generation + 連系線
            line = ",".join(cells) + "\n"
        out.append(line)
    with pytest.raises(legacy.ParseError, match="doesn't balance 合計 with either 連系線 sign"):
        parse("".join(out))


def test_no_names_row_above_date_time_is_an_error():
    with pytest.raises(legacy.ParseError, match="row of names above it"):
        parse(UNITS + "2016/4/1,0:00,2929,0,2395,661,0,10,0,0,12,0,0,-148\n")


# ---------------------------------------------------------------- the file list

def test_the_file_list_is_the_page_list():
    files = legacy.SOURCES["05"].files()
    names = [n for n, _ in files]
    assert len(names) == 76 and len(set(names)) == 76
    assert names[:2] == ["area_jisseki_rikuden201604_06.csv", "area_jisseki_rikuden201607_09.csv"]
    assert names[9:11] == ["area_jisseki_rikuden201807_09.csv", "area_jisseki_rikuden201810.csv"]
    assert "area_jisseki_rikuden201910_01.csv" in names and "area_jisseki_rikuden201910.csv" not in names
    assert names[-1] == "area_jisseki_rikuden202403.csv"
    assert all(u == "https://www.rikuden.co.jp/nw_jyukyudata/attach/" + n for n, u in files)
    assert all(legacy.match(n, "05") for n in names)
    assert not legacy.match("eria_jukyu_202404_05.csv", "05")  # the 30-minute files stay with kaze.grid.parse


def test_sources_json_lists_the_same_urls():
    h = json.loads((ROOT / "data" / "grid" / "sources.json").read_text(encoding="utf-8"))["areas"]["05"]["history"]
    assert h["status"] == "verified"
    assert h["file_urls"] == [u for _, u in legacy.SOURCES["05"].files()]
    assert h["page"] == legacy.SOURCES["05"].page


def test_the_backlog_takes_three_runs(tmp_path):
    files = legacy.SOURCES["05"].files()
    session = FakeSession({u: FakeResponse(200, month_csv(2099, 1, 1).encode("cp932")) for _, u in files})
    first = gf.fetch_legacy(session, tmp_path, "05", pause=0)
    assert gf.summarize(first) == {"new": 26, "queued": 50} and gf.legacy_exit_code(first) == 0
    gf.fetch_legacy(session, tmp_path, "05", pause=0)
    last = gf.fetch_legacy(session, tmp_path, "05", pause=0)
    assert gf.summarize(last) == {"kept": 52, "new": 24} and len(session.calls) == 76
    # an explicit budget still wins over the source's own
    assert gf.summarize(gf.fetch_legacy(session, tmp_path / "x", "05", pause=0, budget=2)) == {"new": 2, "queued": 74}


def test_older_files_go_to_the_hourly_store(tmp_path):
    raw = tmp_path / "raw"
    (raw / "05").mkdir(parents=True)
    (raw / "05" / "area_jisseki_rikuden209901.csv").write_bytes(month_csv(2099, 1, 31).encode("cp932"))
    (raw / "05" / "area_jisseki_rikuden209910_01.csv").write_bytes(month_csv(2099, 10, 31).encode("cp932"))
    store = tmp_path / "store"
    ds.build(raw, store)
    res = ds.build_hourly(raw, store)
    assert not res.errors, res.errors
    df = ds.load_hourly("05", raw=raw, store=store, refresh=False)
    assert len(df) == 62 * 24 and set(df["source_file"]) == {"area_jisseki_rikuden209901.csv",
                                                             "area_jisseki_rikuden209910_01.csv"}


def test_layout_is_registered():
    assert legacy.SOURCES["05"].layout == "names_over_units" and "names_over_units" in lf.LAYOUTS
