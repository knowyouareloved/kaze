"""Tests for kaze.grid.parse.

Everything built by `make_csv` is SYNTHETIC: made-up numbers in the shape of
the real Kyushu files, internally consistent so the balance checks have
something true to check. The last test runs the parser on the real files
committed under data/grid/raw/09 (no network)."""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import pandas as pd
import pytest

from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "grid" / "SYNTHETIC_eria_jukyu_209901_09.csv"
REAL = ROOT / "data" / "grid" / "raw" / "09"

HEADER_20 = ["DATE", "TIME", "エリア需要", "原子力", "火力（ＬＮＧ）", "火力（石炭）", "火力（石油）",
             "火力（その他）", "水力", "地熱", "バイオマス", "太陽光発電実績", "太陽光出力制御量",
             "風力発電実績", "風力出力制御量", "揚水", "蓄電池", "連系線", "その他", "合計"]
HEADER_22 = ["DATE", "TIME", "エリア需要", "原子力", "火力（ＬＮＧ）", "火力（石炭）", "火力（石油）",
             "火力（その他）", "火力出力制御量", "水力", "地熱", "バイオマス", "バイオマス出力制御量",
             "太陽光発電実績", "太陽光出力制御量", "風力発電実績", "風力出力制御量", "揚水", "蓄電池",
             "連系線", "その他", "合計"]


def synthetic_slot(slot: int) -> dict[str, int]:
    """SYNTHETIC values for one slot that balance exactly. Solar is a bump
    around noon with some of it curtailed; export is 1000 MW."""
    solar = max(0, 6000 - 600 * abs(slot - 24)) if 12 <= slot <= 36 else 0
    curtailed = max(0, solar - 4000)
    v = {"原子力": 3000, "火力（ＬＮＧ）": 1500, "火力（石炭）": 2000, "火力（石油）": 80,
         "火力（その他）": 300, "火力出力制御量": 0, "水力": 300, "地熱": 150, "バイオマス": 600,
         "バイオマス出力制御量": 0, "太陽光発電実績": solar - curtailed, "太陽光出力制御量": curtailed,
         "風力発電実績": 200, "風力出力制御量": 0, "揚水": -500 if curtailed else 100, "蓄電池": 0,
         "連系線": 1000, "その他": 200}
    supply = sum(x for k, x in v.items() if "制御量" not in k and k != "連系線") - v["連系線"]
    v["合計"] = supply
    v["エリア需要"] = supply
    return v


def time_text(slot: int, last: str = "24:00:00") -> str:
    end = (slot + 1) * 30
    return last if end == 1440 else f"{end // 60}:{end % 60:02d}"


def make_csv(days: int = 2, *, year: int = 2099, month: int = 1, header=HEADER_20,
             final: bool = True, quoted: bool = False, last: str = "24:00:00",
             slashes: bool = False, slots_last_day: int = 48, tweak=None) -> bytes:
    """Build a SYNTHETIC monthly file. `tweak(row_dict, day, slot)` may edit a row."""
    banner = ["単位[MW平均]", "", "", "供給力(確報)" if final else "供給力"]
    lines = [banner, header]
    for d in range(1, days + 1):
        n = slots_last_day if d == days else 48
        for s in range(n):
            v = synthetic_slot(s)
            date = f"{year}/{month}/{d}" if slashes else f"{year}{month:02d}{d:02d}"
            row = {"DATE": date, "TIME": time_text(s, last), **{k: str(x) for k, x in v.items()}}
            if tweak:
                tweak(row, d, s)
            lines.append([row[h] for h in header])
    q = (lambda c: f'"{c}"') if quoted else (lambda c: c)
    text = "\r\n".join(",".join(q(c) for c in line) for line in lines) + "\r\n"
    return text.encode("cp932")


# ---------------------------------------------------------------- small pieces

@pytest.mark.parametrize("text,slot", [("0:30", 0), ("1:00", 1), ("12:00", 23), ("23:30", 46),
                                       ("24:00", 47), ("24:00:00", 47), (" 9:30 ", 18)])
def test_slot_from_time(text, slot):
    assert gp.slot_from_time(text) == slot


@pytest.mark.parametrize("text", ["0:00", "0:15", "24:30", "25:00", "noon", "1:00:30"])
def test_slot_from_time_rejects(text):
    with pytest.raises(gp.ParseError):
        gp.slot_from_time(text)


@pytest.mark.parametrize("text,day", [("20240301", dt.date(2024, 3, 1)),
                                      ("2025/12/1", dt.date(2025, 12, 1)),
                                      ("2025/12/31", dt.date(2025, 12, 31))])
def test_date_from_text(text, day):
    assert gp.date_from_text(text) == day


@pytest.mark.parametrize("text", ["2024-03-01", "20240230", "2024/13/1", "x"])
def test_date_from_text_rejects(text):
    with pytest.raises(gp.ParseError):
        gp.date_from_text(text)


def test_supply_parts_exclude_curtailment_demand_and_interconnector():
    assert "solar_mw" in gp.SUPPLY_PARTS and "battery_mw" in gp.SUPPLY_PARTS
    for c in ("solar_curtailed_mw", "demand_mw", "interconnector_mw", "supply_total_mw"):
        assert c not in gp.SUPPLY_PARTS


# ---------------------------------------------------------------- parsing

def test_fixture_file_parses_to_48_slots_a_day():
    df = gp.parse_file(FIXTURE)
    assert len(df) == 96
    assert list(df.columns) == gp.OUTPUT_COLUMNS
    assert (df.groupby("date")["slot"].nunique() == 48).all()
    assert df["area"].unique().tolist() == ["09"]
    assert df["final"].all()
    assert df["source_file"].iloc[0] == FIXTURE.name
    assert gp.validate(df).ok


def test_fixture_file_matches_make_csv():
    # the committed fixture is exactly what the generator writes
    assert FIXTURE.read_bytes() == make_csv()


def test_time_is_slot_end_and_start_is_jst():
    df = gp.parse_bytes(make_csv(days=1))
    first, last = df.iloc[0], df.iloc[-1]
    assert str(first["start"]) == "2099-01-01 00:00:00+09:00"   # TIME 0:30 = 00:00-00:30
    assert str(last["start"]) == "2099-01-01 23:30:00+09:00"    # TIME 24:00:00 = 23:30-24:00
    assert last["date"] == dt.date(2099, 1, 1)                  # same day, not the next one
    assert str(df["start"].dt.tz) == "Asia/Tokyo"


def test_values_mapped_by_name_to_english_columns():
    df = gp.parse_bytes(make_csv(days=1))
    noon = df[df["slot"] == 24].iloc[0]
    v = synthetic_slot(24)
    assert noon["solar_mw"] == v["太陽光発電実績"]
    assert noon["solar_curtailed_mw"] == v["太陽光出力制御量"]
    assert noon["thermal_lng_mw"] == v["火力（ＬＮＧ）"]
    assert noon["interconnector_mw"] == 1000
    assert noon["pumped_hydro_mw"] == -500


def test_20_column_layout_has_nan_for_columns_it_lacks():
    df = gp.parse_bytes(make_csv(days=1, header=HEADER_20))
    assert df["thermal_curtailed_mw"].isna().all()
    assert df["biomass_curtailed_mw"].isna().all()
    assert gp.validate(df).ok


def test_22_column_layout_is_read_by_name_not_position():
    a = gp.parse_bytes(make_csv(days=1, header=HEADER_20))
    b = gp.parse_bytes(make_csv(days=1, header=HEADER_22))
    assert (b["thermal_curtailed_mw"] == 0).all()
    cols = [c for c in gp.VALUE_COLUMNS if c not in ("thermal_curtailed_mw", "biomass_curtailed_mw")]
    pd.testing.assert_frame_equal(a[cols], b[cols])


@pytest.mark.parametrize("kw", [dict(quoted=True), dict(last="24:00"), dict(slashes=True)])
def test_format_variants_give_the_same_table(kw):
    base = gp.parse_bytes(make_csv())
    other = gp.parse_bytes(make_csv(**kw))
    pd.testing.assert_frame_equal(base, other)


def test_provisional_banner():
    assert not gp.parse_bytes(make_csv(final=False))["final"].any()
    assert gp.parse_bytes(make_csv(final=True))["final"].all()


def test_unknown_column_fails_loudly():
    header = HEADER_20[:-1] + ["新しい列", "合計"]

    def tweak(row, d, s):
        row["新しい列"] = "0"
    with pytest.raises(gp.ParseError, match="unknown column"):
        gp.parse_bytes(make_csv(days=1, header=header, tweak=tweak))


def test_area_prefixed_demand_header_is_demand():
    # SYNTHETIC: tokyo's page names its demand column 東京エリア需要
    header = ["DATE", "TIME", "東京エリア需要", *HEADER_20[3:]]

    def tweak(row, d, s):
        row["東京エリア需要"] = row["エリア需要"]
    data = make_csv(days=1, header=header, tweak=tweak)
    df = gp.parse_bytes(data, area="03")
    ref = gp.parse_bytes(make_csv(days=1), area="03")
    assert df["demand_mw"].tolist() == ref["demand_mw"].tolist()
    assert gp.validate(df).ok


def test_area_prefixed_demand_must_match_the_files_area():
    header = ["DATE", "TIME", "東京エリア需要", *HEADER_20[3:]]

    def tweak(row, d, s):
        row["東京エリア需要"] = row["エリア需要"]
    with pytest.raises(gp.ParseError, match="unknown column"):
        gp.parse_bytes(make_csv(days=1, header=header, tweak=tweak), area="09")


@pytest.mark.parametrize("header,area,expected", [
    ("エリア需要", "09", "demand_mw"), ("北海道エリア需要", "01", "demand_mw"),
    ("沖縄エリア需要", "10", "demand_mw"), ("中国エリア需要", "06", None),
    ("エリア需要", "", "demand_mw"), ("東京エリア需要", "", None), ("太陽光発電実績", "03", "solar_mw"),
    ("新しい列", "03", None)])
def test_column_name(header, area, expected):
    assert gp.column_name(header, area) == expected


def test_parse_file_takes_area_from_file_name(tmp_path):
    header = ["DATE", "TIME", "四国エリア需要", *HEADER_20[3:]]

    def tweak(row, d, s):
        row["四国エリア需要"] = row["エリア需要"]
    f = tmp_path / "eria_jukyu_209901_08.csv"
    f.write_bytes(make_csv(days=1, header=header, tweak=tweak))
    df = gp.parse_file(f)
    assert (df["area"] == "08").all() and len(df) == 48


def test_area_names_cover_all_ten_areas():
    from kaze.grid import fetch as gf
    assert sorted(gp.AREA_NAMES_JA) == sorted(gf.AREAS)


def test_missing_required_column_fails():
    header = [h for h in HEADER_20 if h != "太陽光出力制御量"]
    with pytest.raises(gp.ParseError, match="missing required"):
        gp.parse_bytes(make_csv(days=1, header=header))


@pytest.mark.parametrize("bad,match", [
    ("utf8", "Shift-JIS"),
    ("no_banner", "banner"),
    ("short_row", "fields"),
    ("text_value", "not a number"),
])
def test_broken_files_fail(bad, match):
    if bad == "utf8":
        data = "単位[MW平均]\nDATE,TIME\n".encode("utf-8")
    else:
        lines = make_csv(days=1).decode("cp932").split("\r\n")
        if bad == "no_banner":
            lines = lines[1:]
        elif bad == "short_row":
            lines[5] = ",".join(lines[5].split(",")[:-1])
        elif bad == "text_value":
            p = lines[5].split(",")
            p[3] = "abc"
            lines[5] = ",".join(p)
        data = "\r\n".join(lines).encode("cp932")
    with pytest.raises(gp.ParseError, match=match):
        gp.parse_bytes(data)


def test_parse_file_rejects_rows_outside_the_files_month(tmp_path):
    p = tmp_path / "eria_jukyu_209902_09.csv"   # name says february, rows say january
    p.write_bytes(make_csv(days=1))
    with pytest.raises(gp.ParseError, match="outside the file's month"):
        gp.parse_file(p)


def test_parse_dir_concatenates_months(tmp_path):
    (tmp_path / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=31, month=1))
    (tmp_path / "eria_jukyu_209902_09.csv").write_bytes(make_csv(days=2, month=2))
    df = gp.parse_dir(tmp_path)
    assert len(df) == 33 * 48
    assert df["start"].is_monotonic_increasing
    assert gp.validate(df).ok


def test_parse_dir_empty_folder(tmp_path):
    with pytest.raises(gp.ParseError, match="no files"):
        gp.parse_dir(tmp_path)


# ---------------------------------------------------------------- validation

def _bump(col, day, slot, by):
    def tweak(row, d, s):
        if d == day and s == slot:
            row[col] = str(int(row[col]) + by)
    return tweak


def test_balance_residual_is_zero_on_consistent_data():
    df = gp.parse_bytes(make_csv())
    assert (gp.balance_residual(df) == 0).all()


def test_interconnector_sign_positive_means_export():
    # 1000 MW leaving the area: generation is 1000 MW more than what the area used
    df = gp.parse_bytes(make_csv(days=1))
    gen = df[gp.SUPPLY_PARTS].fillna(0).sum(axis=1)
    assert ((gen - df["supply_total_mw"]) == df["interconnector_mw"]).all()
    assert (df["interconnector_mw"] > 0).all()


def test_unbalanced_row_is_an_error():
    df = gp.parse_bytes(make_csv(tweak=_bump("原子力", 1, 10, 50)))
    rep = gp.validate(df)
    assert not rep.ok
    assert any("supply_total" in e and "1 rows" in e for e in rep.errors)
    with pytest.raises(gp.ParseError, match="validation failed"):
        rep.raise_if_failed()


def test_rounding_within_tolerance_is_fine():
    df = gp.parse_bytes(make_csv(tweak=_bump("原子力", 1, 10, 2)))
    assert not any("generation" in e for e in gp.validate(df).errors)


def test_total_vs_demand_error_when_final_warning_when_provisional():
    tweak = _bump("エリア需要", 1, 30, 20)
    final = gp.validate(gp.parse_bytes(make_csv(final=True, tweak=tweak)))
    prov = gp.validate(gp.parse_bytes(make_csv(final=False, tweak=tweak)))
    assert any("supply_total != demand" in e for e in final.errors)
    assert prov.ok
    assert any("provisional rows" in w for w in prov.warnings)


def test_missing_slot_is_an_error():
    lines = make_csv(days=2).decode("cp932").split("\r\n")
    del lines[2 + 10]                                # day 1, slot 10
    df = gp.parse_bytes("\r\n".join(lines).encode("cp932"))
    rep = gp.validate(df)
    assert any("2099-01-01: 47 slots" in e for e in rep.errors)


def test_duplicate_slot_is_an_error():
    df = gp.parse_bytes(make_csv(days=1))
    rep = gp.validate(pd.concat([df, df.iloc[[5]]], ignore_index=True))
    assert any("duplicate" in e for e in rep.errors)


def test_partial_newest_day_ok_only_when_provisional():
    prov = gp.validate(gp.parse_bytes(make_csv(days=3, final=False, slots_last_day=31)))
    assert prov.ok
    assert any("partial day, 31 of 48" in w for w in prov.warnings)
    final = gp.validate(gp.parse_bytes(make_csv(days=3, final=True, slots_last_day=31)))
    assert any("31 slots" in e for e in final.errors)


def test_missing_day_is_an_error(tmp_path):
    (tmp_path / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=30, month=1))  # no jan 31
    (tmp_path / "eria_jukyu_209902_09.csv").write_bytes(make_csv(days=1, month=2))
    rep = gp.validate(gp.parse_dir(tmp_path))
    assert any("missing day" in e and "2099-01-31" in e for e in rep.errors)


def test_negative_curtailment_is_an_error_negative_solar_a_warning():
    def tweak(row, d, s):
        if d == 1 and s == 2:
            row["太陽光出力制御量"] = "-4"
            row["太陽光発電実績"] = "4"           # keeps the balance
        if d == 1 and s == 3:
            row["太陽光発電実績"] = "-2"
            row["その他"] = str(int(row["その他"]) + 2)
    rep = gp.validate(gp.parse_bytes(make_csv(tweak=tweak)))
    assert any("negative values in solar_curtailed_mw" in e for e in rep.errors)
    assert any("negative values in solar_mw" in w for w in rep.warnings)


def test_blank_required_value_is_an_error():
    def tweak(row, d, s):
        if d == 2 and s == 0:
            row["風力発電実績"] = ""
    rep = gp.validate(gp.parse_bytes(make_csv(tweak=tweak)))
    assert any("missing values in wind_mw" in e for e in rep.errors)


def test_empty_table():
    rep = gp.validate(gp.parse_bytes(make_csv(days=0)))
    assert not rep.ok


def test_cli_exit_code(tmp_path, capsys):
    (tmp_path / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=2))
    assert gp.main([str(tmp_path)]) == 0
    assert "errors: 0" in capsys.readouterr().out
    (tmp_path / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=2, tweak=_bump("原子力", 1, 1, 99)))
    assert gp.main([str(tmp_path)]) == 1


# ---------------------------------------------------------------- the real files

@pytest.mark.skipif(not any(REAL.glob("eria_jukyu_*.csv")), reason="real Kyushu files not committed")
def test_real_kyushu_files_parse_and_validate():
    df = gp.parse_dir(REAL)
    rep = gp.validate(df)
    assert rep.ok, rep.text()
    # every complete day has 48 slots; only the newest provisional day may be partial
    per_day = df.groupby("date")["slot"].nunique()
    assert (per_day.iloc[:-1] == 48).all()
    # final months balance exactly, including supply_total == demand
    fin = df[df["final"]]
    assert gp.balance_residual(fin).abs().max() <= 2
    assert (fin["supply_total_mw"] - fin["demand_mw"]).abs().max() <= 2
    # curtailment is never negative; potential solar is never below generated solar
    assert (df["solar_curtailed_mw"] >= 0).all()
    assert not math.isnan(df["solar_mw"].max())
