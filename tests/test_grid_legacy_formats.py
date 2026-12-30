"""Tests for kaze.grid.legacy_formats: the older hourly files of Hokkaido, Kansai and Kyushu.

The REAL_ snippets are the first (or last) rows of real files, copied from the operators'
sites on 2026-12-23 (credit: 北海道電力ネットワーク, 関西電力送配電, 九州電力送配電; urls in
data/grid/sources.json). Everything else is SYNTHETIC: made-up hours of the year 2099 that
add up exactly, in the same layouts."""
from __future__ import annotations

import pandas as pd
import pytest
from test_grid_fetch import FakeResponse, FakeSession

from kaze.data import backfill
from kaze.data import store as ds
from kaze.grid import fetch as gf
from kaze.grid import legacy
from kaze.grid import legacy_formats as lf

HEAD = (",,,,,,,太陽光,太陽光,風力,風力,,\n"
        "DATE_TIME,エリア需要〔MWh〕,原子力〔MWh〕,火力〔MWh〕,水力〔MWh〕,地熱〔MWh〕,バイオマス〔MWh〕,実績〔MWh〕,抑制量〔MWh〕,"
        "実績〔MWh〕,抑制量〔MWh〕,揚水〔MWh〕,連系線〔MWh〕\n")
REAL_KANSAI_2016 = HEAD + ("2016/4/1 0:00,12918,0,10405,758,0,0,0,0,41,0,89,1625\n"
                           "2016/4/1 1:00,12835,0,10453,580,0,0,0,0,24,0,0,1778\n"
                           "2016/4/1 2:00,13351,0,10952,528,0,0,0,0,27,0,0,1844\n")
REAL_KANSAI_2023 = HEAD + ("2024/2/29 21:00,18116,4542,11513,1827,0,152,0,0,109,0,151,-178\n"
                           "2024/2/29 22:00,17127,4542,10868,1690,0,152,0,0,62,0,138,-325\n"
                           "2024/2/29 23:00,16035,4542,10046,1481,0,152,0,0,54,0,-27,-213\n")
REAL_KYUSHU_2016 = HEAD + ("2016/4/1 0:00,7449,1782,6381,374,145,23,0,0,44,0,0,-1300\n"
                           "2016/4/1 1:00,7658,1782,6665,304,145,23,0,0,35,0,0,-1296\n"
                           "2016/4/1 2:00,8180,1781,7249,363,145,23,0,0,43,0,0,-1424\n")
REAL_KYUSHU_2023 = HEAD.replace("揚水", "揚水等") + ("2024/1/1 0:00,7918,2994,4498,159,158,593,0,0,158,0,152,-794\n"
                                                "2024/1/1 1:00,7796,2994,4450,156,158,592,0,0,149,0,137,-840\n")
HEAD_KYUSHU_2018 = HEAD.replace("火力", "火力等").replace("揚水", "揚水等").replace("連系線", "連系線潮流")
REAL_KYUSHU_2018 = HEAD_KYUSHU_2018 + ("2018/10/1 0:00,6665,4072,3184,931,117,287,0,0,150,0,-390,-1686\n"
                                       "2018/10/1 1:00,6533,4076,3074,919,117,287,0,0,148,0,-588,-1500\n")
HEAD_01 = ("単位[MWh],,,,,,,,,,,,,,\n,,,供給力,,,,,,,,,,,\n"
           "月日,時刻,エリア需要,原子力,火力,水力,地熱,バイオマス,太陽光実績,太陽光抑制量,風力実績,風力抑制量,揚水,連系線,供給力合計\n"
           ",,,,,,,,,,,,,,\n")
REAL_HOKKAIDO_2023 = HEAD_01 + ("2024/1/1,0時,3811,0,2479,410,16,277,0,0,474,0,0,154,3811\n"
                                ",1時,3917,0,2581,437,17,277,0,0,450,0,0,155,3917\n"
                                ",2時,4019,0,2785,535,16,277,0,0,369,0,38,-1,4019\n"
                                ",3時,4102,0,2809,638,17,277,0,0,320,0,73,-31,4102\n")


def parse(text: str, area: str) -> pd.DataFrame:
    return legacy.parse_bytes(text.encode("cp932"), area, "file.csv")


def hour_values(h: int) -> dict:
    """SYNTHETIC: 300 MW go out over the interconnector (published negative), 40% of the noon solar is switched off."""
    solar = max(0, 1000 - 200 * abs(h - 12))
    off = int(solar * 0.4)
    v = {"原子力": 500, "火力": 2000 + 10 * h, "水力": 300, "地熱": 20, "バイオマス": 80, "太陽光実績": solar - off,
         "太陽光抑制量": off, "風力実績": 60, "風力抑制量": 0, "揚水": -100, "連系線": -300}
    return v | {"エリア需要": sum(x for k, x in v.items() if "抑制量" not in k)}


def date_time_csv(year: int, month: int, days: int, sign: int = 1) -> str:
    cols = ["エリア需要", "原子力", "火力", "水力", "地熱", "バイオマス", "太陽光実績", "太陽光抑制量", "風力実績", "風力抑制量", "揚水"]
    return HEAD + "".join(
        f"{year}/{month}/{d} {h}:00," + ",".join(str(hour_values(h)[c]) for c in cols) + f",{sign * hour_values(h)['連系線']}\n"
        for d in range(1, days + 1) for h in range(24))


def date_once_csv(year: int, month: int, days: int) -> str:
    cols = ["エリア需要", "原子力", "火力", "水力", "地熱", "バイオマス", "太陽光実績", "太陽光抑制量", "風力実績", "風力抑制量", "揚水", "連系線",
            "エリア需要"]
    return HEAD_01 + "".join(
        (f"{year}/{month}/{d}" if h == 0 else "") + f",{h}時," + ",".join(str(hour_values(h)[c]) for c in cols) + "\n"
        for d in range(1, days + 1) for h in range(24))


# ---------------------------------------------------------------- real rows

@pytest.mark.parametrize("text,area,first,demand,exports", [
    (REAL_KANSAI_2016, "06", "2016-04-01 00:00", 12918, -1625), (REAL_KANSAI_2023, "06", "2024-02-29 21:00", 18116, 178),
    (REAL_KYUSHU_2016, "09", "2016-04-01 00:00", 7449, 1300),
    (REAL_KYUSHU_2018, "09", "2018-10-01 00:00", 6665, 1686), (REAL_KYUSHU_2023, "09", "2024-01-01 00:00", 7918, 794),
    (REAL_HOKKAIDO_2023, "01", "2024-01-01 00:00", 3811, -154)])
def test_real_rows_read_and_balance(text, area, first, demand, exports):
    df = parse(text, area)
    r = df.iloc[0]
    assert (r["start"], r["demand_mw"], r["interconnector_mw"]) == (pd.Timestamp(first, tz="Asia/Tokyo"), demand, exports)
    assert (legacy.balance_residual(df).abs() <= legacy.BALANCE_MW).all()
    assert ((df["supply_total_mw"] - df["demand_mw"]).abs() <= legacy.BALANCE_MW).all()
    assert list(df.columns) == legacy.HOURLY_COLUMNS
    assert (df.attrs["unit"], df.attrs["interconnector_sign"]) == ("MWh", "import")
    assert df.attrs["total_computed"] == (area != "01")


def test_real_curtailment_and_output_columns_are_not_swapped():
    df = parse(REAL_KYUSHU_2023, "09")
    assert df["wind_mw"].tolist() == [158, 149] and df["wind_curtailed_mw"].tolist() == [0, 0]
    assert df["pumped_hydro_mw"].tolist() == [152, 137]  # 揚水等


def test_kyushus_other_names_land_in_the_same_columns():
    df = parse(REAL_KYUSHU_2018, "09")
    assert df["thermal_mw"].tolist() == [3184, 3074]  # 火力等
    assert df["pumped_hydro_mw"].tolist() == [-390, -588]  # 揚水等
    assert df["interconnector_mw"].tolist() == [1686, 1500]  # 連系線潮流, tidy: positive = export


# ------------------------------------------ known hours that don't add up (real files)

OFF = "sup_dem_results_2021_4q.csv"


def hokkaido_2021_4q() -> pd.DataFrame:
    return legacy.parse_file(ds.RAW / "01" / OFF, "01")


def test_the_known_hokkaido_hours_are_kept_as_published_with_a_warning():
    df = hokkaido_2021_4q()
    rep = legacy.validate(df)
    assert rep.ok, rep.text()
    assert any("9 known rows" in w and "max off 12 MW" in w for w in rep.warnings)
    off = df[legacy.balance_residual(df).abs() > legacy.BALANCE_MW]
    hours, _ = legacy.KNOWN_OFF_BALANCE[OFF]
    assert set(off["start"].dt.strftime("%Y-%m-%d %H:%M")) == hours  # the list is exactly what the file has
    assert (off["supply_total_mw"] == off["demand_mw"]).all()


@pytest.mark.parametrize("change", ["another hour", "a bigger gap", "another file"])
def test_any_other_mismatch_still_stops_the_file(change):
    df = hokkaido_2021_4q()
    if change == "another hour":  # 11:00 that day adds up as published, so it isn't on the list
        df.loc[df["start"] == pd.Timestamp("2022-03-31 11:00", tz="Asia/Tokyo"), "hydro_mw"] += 10
    elif change == "a bigger gap":  # 13:00 is the 12 MW one
        df.loc[df["start"] == pd.Timestamp("2022-03-31 13:00", tz="Asia/Tokyo"), "hydro_mw"] += 1
    else:
        df["source_file"] = "sup_dem_results_2020_4q.csv"
    rep = legacy.validate(df)
    assert not rep.ok and any("generation − interconnector != 合計" in e for e in rep.errors)


# ---------------------------------------------------------------- synthetic files

@pytest.mark.parametrize("text,area", [(date_time_csv(2099, 4, 3), "06"), (date_once_csv(2099, 4, 3), "01")])
def test_synthetic_files_pass_every_check(text, area):
    df = parse(text, area)
    assert legacy.validate(df).ok, legacy.validate(df).text()
    assert len(df) == 72 and df["date"].nunique() == 3
    noon = df[df["hour"] == 12].iloc[0]
    assert (noon["solar_mw"], noon["solar_curtailed_mw"], noon["interconnector_mw"]) == (600, 400, 300)


def test_the_sign_is_read_from_the_arithmetic():
    df = parse(date_time_csv(2099, 4, 1, sign=-1), "06")
    assert df.attrs["interconnector_sign"] == "export" and (df["interconnector_mw"] == 300).all()


def test_rows_that_do_not_add_up_to_demand_stop_the_file():
    broken = date_time_csv(2099, 4, 1).replace(",2000,", ",2900,").replace(",2010,", ",2910,")
    with pytest.raises(legacy.ParseError, match="either 連系線 sign"):
        parse(broken, "06")


@pytest.mark.parametrize("text,area,match", [
    (REAL_KANSAI_2016.replace("水力〔MWh〕", "謎〔MWh〕"), "06", "unknown column"),
    (REAL_KANSAI_2016.replace("水力〔MWh〕", "水力〔kWh〕"), "06", "different units"),
    (REAL_KANSAI_2016.replace("水力〔MWh〕", "水力"), "06", "doesn't state its unit"),
    (REAL_KANSAI_2016.replace("MWh", "GWh"), "06", "unknown unit"),
    (REAL_KANSAI_2016.replace("2016/4/1 1:00", "2016/4/1 1:30"), "06", "isn't YYYY/M/D H:00"),
    (REAL_KANSAI_2016.replace("10453", "nan"), "06", "not a number"),
    (REAL_KANSAI_2016.replace("DATE_TIME", "DATE"), "06", "no header row"),
    (REAL_HOKKAIDO_2023.replace(",2時,", ",3時,"), "01", "every later hour on the wrong day"),
    (REAL_HOKKAIDO_2023.replace("\n,1時", "\n2024/1/1,1時"), "01", "expected at 0時"),
    (REAL_HOKKAIDO_2023.replace("単位[MWh]", ""), "01", "unit is unknown"),
    (REAL_HOKKAIDO_2023.replace("揚水,", ""), "01", "missing required|values, header has"),
])
def test_anything_unexpected_is_an_error_not_a_guess(text, area, match):
    with pytest.raises(legacy.ParseError, match=match):
        parse(text, area)


def test_tokyo_layout_is_untouched():
    with pytest.raises(legacy.ParseError, match="no header row starting DATE,TIME"):
        parse(REAL_KANSAI_2016, "03")


# ---------------------------------------------------------------- file names

def test_file_lists_match_what_the_pages_list():
    n = {a: [x for x, _ in s.files()] for a, s in legacy.SOURCES.items()}
    assert {a: len(x) for a, x in n.items()} == {"01": 31, "03": 8, "05": 76, "06": 8, "09": 32}
    assert "sup_dem_results_2018_2q.csv" not in n["01"]  # an .xls on the page
    assert n["09"][:1] + n["09"][11:13] == ["area_jyukyu_jisseki_H28_1Q.csv", "area_jyukyu_jisseki_H30_4Q.csv",
                                           "area_jyukyu_jisseki_2019_1Q.csv"]
    for a, names in n.items():
        assert all(legacy.match(x, a) for x in names) and len(set(names)) == len(names)


def test_urls_end_in_the_file_name():
    for s in legacy.SOURCES.values():
        assert all(url.startswith("https://") and url.endswith("/" + name) for name, url in s.files())


# ---------------------------------------------------------------- fetch and store

def test_a_long_backlog_is_spread_over_several_runs(tmp_path):
    files = legacy.SOURCES["09"].files()
    body = REAL_KYUSHU_2016.encode("cp932")
    session = FakeSession({url: FakeResponse(200, body) for _, url in files})
    first = gf.fetch_legacy(session, tmp_path, "09", pause=0)
    assert gf.summarize(first) == {"new": 8, "queued": 24} and len(session.calls) == 8
    assert gf.legacy_exit_code(first) == 0  # waiting for tomorrow isn't a failure
    for _ in range(3):
        last = gf.fetch_legacy(session, tmp_path, "09", pause=0)
    assert gf.summarize(last) == {"kept": 24, "new": 8} and len(session.calls) == 32
    assert gf.summarize(gf.fetch_legacy(session, tmp_path, "09", pause=0)) == {"kept": 32}
    assert len(session.calls) == 32  # past years are never asked for again


def test_quarterly_files_fill_the_store_and_gaps_are_named(tmp_path):
    raw = tmp_path / "raw"
    (raw / "01").mkdir(parents=True)
    (raw / "01" / "sup_dem_results_2018_1q.csv").write_bytes(date_once_csv(2018, 6, 30).encode("cp932"))
    (raw / "01" / "sup_dem_results_2018_3q.csv").write_bytes(date_once_csv(2018, 10, 31).encode("cp932"))
    store = tmp_path / "store"
    ds.build(raw, store)
    assert not ds.build_hourly(raw, store).errors
    df = ds.load_hourly("01", raw=raw, store=store, refresh=False)
    assert len(df) == 61 * 24 and set(df["resolution_min"]) == {60}
    c = backfill.collect(raw, store)
    row = next(r for r in c["per_area"] if r["area"] == "01")
    assert row["missing_months"] == ["2018-07", "2018-08", "2018-09"] and (row["older_read"], row["older_files"]) == (2, 31)
    md = backfill.markdown(c)
    assert "01 Hokkaido: 2018-07, 2018-08, 2018-09" in md and "2 / 31" in md


def test_layouts_named_in_sources_exist():
    assert {s.layout for s in legacy.SOURCES.values()} <= {"date_and_time", *lf.LAYOUTS}


# ------------------------------------- docs/INCIDENTS.md 2026-12-25 (HQ motion 67)

def test_a_renamed_column_in_one_quarter_turns_the_run_red_and_says_which(tmp_path, capsys):
    """The 25-28 Dec incident, end to end on SYNTHETIC files: a quarterly Kyushu file
    whose header uses a name the reader has never seen (here 火力計, made up; on
    25 Dec it was 火力等) must fail the store refresh with exit code 1, naming the
    file and the column, while the other quarter still loads. The unit tests above
    check the reader; this checks that the nightly job can't go green around it
    and that load_hourly refuses the area unless asked not to be strict."""
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    good, bad = "area_jyukyu_jisseki_2019_2Q.csv", "area_jyukyu_jisseki_2019_3Q.csv"
    (raw / "09" / good).write_bytes(date_time_csv(2019, 7, 3).encode("cp932"))
    (raw / "09" / bad).write_bytes(date_time_csv(2019, 10, 3).replace("火力〔MWh〕", "火力計〔MWh〕").encode("cp932"))
    store = tmp_path / "store"
    assert ds.main(["--raw", str(raw), "--store", str(store)]) == 1
    out = capsys.readouterr().out
    assert "1 errors" in out and bad in out and "火力計" in out
    with pytest.raises(ds.StoreError, match="unknown column"):  # and nothing downstream reads around it
        ds.load_hourly("09", raw=raw, store=store, refresh=False)
    df = ds.load_hourly("09", raw=raw, store=store, refresh=False, strict=False)
    assert set(df["source_file"]) == {good} and len(df) == 3 * 24
