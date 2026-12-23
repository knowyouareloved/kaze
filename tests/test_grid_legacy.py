"""Tests for day 14, the history backfill: the older hourly reader
(kaze.grid.legacy), the hourly table and the yearly zips in the store
(kaze.data.store), the once-only history fetch (kaze.grid.fetch) and the
backfill report (kaze.data.backfill).

Everything built by `make_legacy_csv` is SYNTHETIC: made-up hourly numbers in
the layout TEPCO's past-data page describes for `area-YYYY.csv`, internally
consistent so the balance checks have something true to check. The year 2099
says so. The last tests read the real Chubu zips committed under
data/grid/raw/04 (no network)."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from test_grid_fetch import FakeResponse, FakeSession
from test_grid_parse import make_csv

from kaze import data
from kaze.data import backfill
from kaze.data import store as ds
from kaze.grid import fetch as gf
from kaze.grid import legacy
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "grid" / "SYNTHETIC_area-2099.csv"
REAL = ROOT / "data" / "grid" / "raw"

NAMES = ["東京エリア需要", "原子力", "火力", "水力", "地熱", "バイオマス", "太陽光発電実績", "太陽光出力制御量",
         "風力発電実績", "風力出力制御量", "揚水", "連系線", "合計"]


def synthetic_hour(hour: int, sign: str = "import") -> dict[str, int]:
    """SYNTHETIC values for one hour that balance exactly. Solar is a bump
    around noon with some curtailed; 1,200 MWh comes in over the interconnector."""
    solar = max(0, 9000 - 1500 * abs(hour - 12)) if 6 <= hour <= 18 else 0
    curtailed = max(0, solar - 7000)
    v = {"原子力": 0, "火力": 22000 + 100 * hour, "水力": 1500, "地熱": 0, "バイオマス": 400,
         "太陽光発電実績": solar - curtailed, "太陽光出力制御量": curtailed, "風力発電実績": 100,
         "風力出力制御量": 0, "揚水": -800 if curtailed else 300}
    gen = sum(x for k, x in v.items() if "制御量" not in k)
    v["連系線"] = 1200 if sign == "import" else -1200  # either way 1,200 comes in
    v["合計"] = gen + 1200
    v["東京エリア需要"] = v["合計"]
    return v


def make_legacy_csv(days: int = 2, *, year: int = 2099, month: int = 4, unit: str = "MWh",
                    banner: bool = True, two_row: bool = False, label: str = "start",
                    sign: str = "import", names=NAMES, tweak=None, encoding: str = "cp932") -> bytes:
    """A SYNTHETIC older hourly file. `two_row` puts 需要/供給力 group labels in a
    row above the column names; `tweak(row_dict, day, hour)` may edit a row."""
    lines = []
    if banner:
        lines.append([f"単位[{unit}]", "SYNTHETIC test data - not real"] + [""] * (len(names)))
    if two_row:
        lines.append(["", "", "需要", "供給力"] + [""] * (len(names) - 2))
    lines.append(["DATE", "TIME", *names])
    k = 10 if unit.startswith("万") else 1
    for d in range(1, days + 1):
        for h in range(24):
            v = synthetic_hour(h, sign)
            t = f"{h}:00" if label == "start" else f"{h + 1}:00"
            row = {"DATE": f"{year}/{month}/{d}", "TIME": t,
                   **{n: str(v[n] // k if n in v else v["東京エリア需要"] // k) for n in names}}
            if tweak:
                tweak(row, d, h)
            lines.append([row["DATE"], row["TIME"], *(row[n] for n in names)])
    return ("\r\n".join(",".join(r) for r in lines) + "\r\n").encode(encoding)


def parse(data: bytes, **kw) -> pd.DataFrame:
    return legacy.parse_bytes(data, area=kw.pop("area", "03"), source_file="area-2099.csv", **kw)


# ---------------------------------------------------------------- the reader

def test_fixture_is_what_make_legacy_csv_writes():
    assert FIXTURE.read_bytes() == make_legacy_csv()


def test_parse_fixture():
    df = legacy.parse_file(FIXTURE, area="03")
    assert list(df.columns) == legacy.HOURLY_COLUMNS
    assert len(df) == 48 and (df["resolution_min"] == 60).all()
    assert str(df["start"].dt.tz) == gp.JST
    assert df["start"].iloc[0] == pd.Timestamp("2099-04-01 00:00", tz=gp.JST)
    assert df["start"].iloc[-1] == pd.Timestamp("2099-04-02 23:00", tz=gp.JST)
    assert df.attrs == {"unit": "MWh", "time_label": "start", "interconnector_sign": "import"}
    # published import-positive, tidy export-positive
    assert (df["interconnector_mw"] == -1200).all()
    noon = df[df["start"] == pd.Timestamp("2099-04-01 12:00", tz=gp.JST)].iloc[0]
    assert noon["solar_mw"] == 7000 and noon["solar_curtailed_mw"] == 2000
    assert noon["pumped_hydro_mw"] == -800 and noon["thermal_mw"] == 23200
    assert pd.isna(noon["battery_mw"]) and pd.isna(noon["other_mw"])
    rep = legacy.validate(df)
    assert rep.ok, rep.text()
    assert (legacy.balance_residual(df) == 0).all()


def test_two_row_header_is_read():
    a, b = parse(make_legacy_csv()), parse(make_legacy_csv(two_row=True))
    pd.testing.assert_frame_equal(a, b)


def real_layout(data: bytes, short_date_row: bool = False) -> bytes:
    """Rewrite a SYNTHETIC file into the layout TEPCO's real area-YYYY.csv
    turned out to have (seen 2026-12-21): DATE,TIME,東京エリア需要,供給力 on the
    DATE row, the fuel names in a row *below* it with two blank cells first.
    FY2016–2018 pad the DATE row with blanks to full width, FY2019+ don't."""
    lines = data.decode("cp932").split("\r\n")
    dt_row = ["DATE", "TIME", NAMES[0], "供給力"]
    if not short_date_row:
        dt_row += [""] * (len(NAMES) - 2)
    names_row = ["", "", ""] + NAMES[1:]
    return "\r\n".join([lines[0], ",".join(dt_row), ",".join(names_row), *lines[2:]]).encode("cp932")


@pytest.mark.parametrize("short_date_row", [False, True])
def test_real_layout_names_below_the_date_time_row(short_date_row):
    """day 15: the first real Tokyo files failed with 'unknown column 4 供給力',
    because the column names sit in the row under DATE,TIME."""
    got = parse(real_layout(make_legacy_csv(), short_date_row))
    pd.testing.assert_frame_equal(got, parse(make_legacy_csv()))


def test_subheader_needs_blank_first_cells_and_a_known_name():
    assert legacy._subheader(["", "", "", "原子力", "火力"], "03")
    assert not legacy._subheader(["2099/4/1", "0:00", "1", "2"], "03")
    assert not legacy._subheader(["", "", "", "", ""], "03")


@pytest.mark.parametrize("fy", range(2016, 2024))
def test_real_tokyo_hourly_files_parse(fy):
    """The real files the fetch committed on 2026-12-21 (no network)."""
    path = REAL / "03" / f"area-{fy}.csv"
    if not path.exists():
        pytest.skip(f"{path.name} not committed")
    df = legacy.parse_file(path, area="03")
    assert df.attrs["unit"] == "万kWh" and df.attrs["time_label"] == "start"
    assert df["start"].iloc[0] == pd.Timestamp(f"{fy}-04-01 00:00", tz=gp.JST)
    rep = legacy.validate(df)
    assert rep.ok, rep.text()


def test_column_names_one_row_above_the_date_time_row():
    """A header split the other way: names above, DATE,TIME row below with blanks."""
    lines = make_legacy_csv().decode("cp932").split("\r\n")
    names_row = ",".join(["", ""] + NAMES)
    dt_row = ",".join(["DATE", "TIME"] + [""] * len(NAMES))
    text = "\r\n".join([lines[0], names_row, dt_row, *lines[2:]])
    pd.testing.assert_frame_equal(parse(text.encode("cp932")), parse(make_legacy_csv()))


def test_utf8_file_reads_the_same():
    pd.testing.assert_frame_equal(parse(make_legacy_csv(encoding="utf-8")), parse(make_legacy_csv()))


def test_unit_man_kwh_is_scaled_to_mw():
    df = parse(make_legacy_csv(unit="万kWh"))
    assert df.attrs["unit"] == "万kWh"
    noon = df[df["hour"] == 12].iloc[0]
    assert noon["solar_mw"] == 7000 and noon["thermal_mw"] == 23200  # 700 万kWh -> 7,000 MWh
    assert legacy.validate(df, tol_mw=30).ok


def test_no_unit_is_an_error_not_a_guess():
    with pytest.raises(legacy.ParseError, match="unit is unknown"):
        parse(make_legacy_csv(banner=False))


def test_unknown_unit_is_an_error():
    with pytest.raises(legacy.ParseError, match="unknown unit"):
        parse(make_legacy_csv(unit="GWh"))


def test_unknown_column_is_an_error():
    names = [*NAMES[:-1], "謎の列", "合計"]
    data_ = make_legacy_csv(names=names, tweak=lambda r, d, h: r.__setitem__("謎の列", "0"))
    with pytest.raises(legacy.ParseError, match="unknown column"):
        parse(data_)


def test_other_areas_demand_column_is_unknown_for_tokyo():
    names = ["中国エリア需要", *NAMES[1:]]
    data_ = make_legacy_csv(names=names, tweak=lambda r, d, h: r.__setitem__("中国エリア需要", r["合計"]))
    with pytest.raises(legacy.ParseError, match="unknown column"):
        parse(data_)
    assert len(parse(data_, area="07", label="start")) == 48


def test_hour_end_labels():
    df = parse(make_legacy_csv(label="end"), label="end")
    assert df["hour"].tolist()[:2] == [0, 1] and df["hour"].max() == 23
    assert df.attrs["time_label"] == "end"


def test_a_file_that_contradicts_the_documented_time_label_fails():
    with pytest.raises(legacy.ParseError, match="documented as the hour start"):
        parse(make_legacy_csv(label="end"))  # Tokyo is documented as hour start


@pytest.mark.parametrize("text,label,hour", [("0:00", "start", 0), ("23:00", "start", 23),
                                             ("1:00", "end", 0), ("24:00", "end", 23), ("00:00", "start", 0)])
def test_hour_from_time(text, label, hour):
    assert legacy.hour_from_time(text, label) == hour


@pytest.mark.parametrize("text,label", [("0:30", "start"), ("24:00", "start"), ("0:00", "end")])
def test_hour_from_time_rejects(text, label):
    with pytest.raises(gp.ParseError):
        legacy.hour_from_time(text, label)


def test_export_positive_file_is_detected_and_not_flipped():
    df = parse(make_legacy_csv(sign="export"))
    assert df.attrs["interconnector_sign"] == "export"
    assert (df["interconnector_mw"] == -1200).all()  # 1,200 comes in either way


def test_file_that_balances_neither_way_fails():
    def off(r, d, h):
        r["合計"] = str(int(r["合計"]) + 500)
    with pytest.raises(legacy.ParseError, match="either 連系線 sign"):
        parse(make_legacy_csv(tweak=off))


def test_validate_catches_gaps_negatives_and_a_shifted_clock():
    df = parse(make_legacy_csv(days=3))
    broken = df.drop(index=30).copy()
    broken.loc[5, "solar_curtailed_mw"] = -10
    rep = legacy.validate(broken)
    assert any("23 hours" in e for e in rep.errors)
    assert any("negative values in solar_curtailed_mw" in e for e in rep.errors)
    shifted = df.copy()
    shifted["start"] = shifted["start"] + pd.Timedelta(hours=9)  # JST read as UTC
    assert any("shifted clock" in e for e in legacy.validate(shifted).errors)


def test_to_hourly_from_half_hours():
    half = gp.parse_bytes(make_csv(days=2), area="09", source_file="eria_jukyu_209901_09.csv")
    h = legacy.to_hourly(half)
    assert list(h.columns) == legacy.HOURLY_COLUMNS
    assert len(h) == 48 and (h["resolution_min"] == 30).all()
    one = half[half["start"].dt.hour == 12]
    row = h[h["start"].dt.hour == 12].iloc[0]
    assert row["solar_mw"] == one["solar_mw"].iloc[:2].mean()
    assert row["thermal_mw"] == (one[["thermal_lng_mw", "thermal_coal_mw", "thermal_oil_mw",
                                      "thermal_other_mw"]].iloc[:2].sum(axis=1).mean())
    # an hour with only one half isn't half-filled
    assert len(legacy.to_hourly(half.drop(index=5))) == 47


# ---------------------------------------------------------------- the store

def write_legacy(raw: Path, body: bytes, fy: int = 2099, area: str = "03") -> Path:
    folder = raw / area
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"area-{fy}.csv"
    p.write_bytes(body)
    return p


def test_hourly_store_partitions_by_month_and_is_incremental(tmp_path):
    raw = tmp_path / "raw"
    # 2099-04-29 → 2099-05-02: one yearly file spanning two months
    body = make_legacy_csv(days=2, month=4)
    lines = body.decode("cp932").split("\r\n")
    may = make_legacy_csv(days=2, month=5).decode("cp932").split("\r\n")[2:]
    days_apr = [ln.replace("2099/4/1,", "2099/4/29,").replace("2099/4/2,", "2099/4/30,") for ln in lines]
    p = write_legacy(raw, "\r\n".join(days_apr[:-1] + may).encode("cp932"))
    res = ds.build_hourly(raw)
    assert sorted(res.written) == ["area=03/year=2099/month=04", "area=03/year=2099/month=05"]
    assert res.errors == {}
    state = ds.load_state(ds.store_for(raw))["hourly"]["03/area-2099.csv"]
    assert state["rows"] == 96 and state["unit"] == "MWh" and state["interconnector_sign"] == "import"
    again = ds.build_hourly(raw)
    assert again.written == [] and len(again.unchanged) == 2
    df = data.load_hourly("03", raw=raw)
    assert len(df) == 96 and (df["resolution_min"] == 60).all()
    assert df["start"].iloc[0] == pd.Timestamp("2099-04-29 00:00", tz=gp.JST)
    assert len(data.load_hourly("03", "2099-05-01", "2099-05-02", raw=raw)) == 24
    # a broken file loses its partitions and load_hourly refuses the area
    p.write_bytes(make_legacy_csv(banner=False))
    bad = ds.build_hourly(raw)
    assert "area=03/hourly=area-2099.csv" in bad.errors and len(bad.removed) == 2
    with pytest.raises(data.StoreError, match="older hourly"):
        data.load_hourly("03", raw=raw)


def test_hourly_file_that_fails_validation_is_not_served(tmp_path):
    raw = tmp_path / "raw"
    write_legacy(raw, make_legacy_csv(tweak=lambda r, d, h: r.__setitem__("太陽光出力制御量", "-5")
                                      if h == 3 else None))
    res = ds.build_hourly(raw)
    assert "negative values in solar_curtailed_mw" in res.errors["area=03/hourly=area-2099.csv"]
    assert res.written == []


def test_load_hourly_joins_both_tables(tmp_path):
    raw = tmp_path / "raw"
    write_legacy(raw, make_legacy_csv(days=2, month=1))        # Tokyo, older hourly file
    (raw / "09").mkdir()
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=3, month=1))  # Kyushu, 30 min
    df = data.load_hourly(raw=raw)
    assert list(df.columns) == legacy.HOURLY_COLUMNS
    assert df.groupby("area")["resolution_min"].unique().map(list).to_dict() == {"03": [60], "09": [30]}
    assert (df.groupby("area").size() == pd.Series({"03": 48, "09": 72})).all()
    assert not df.duplicated(["area", "start"]).any()
    assert len(data.load_hourly("09", raw=raw)) == 72


def test_overlap_prefers_half_hours_and_is_measured(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    monkeypatch.setitem(legacy.SOURCES, "09", legacy.Source(
        "09", r"^area-(\d{4})\.csv$", "area-{fy}.csv", "https://example.invalid/{fy}", 2099, 2099, "start",
        "https://example.invalid", "SYNTHETIC"))
    names = ["九州エリア需要", *NAMES[1:]]

    def demand(r, d, h):
        r["九州エリア需要"] = r["合計"]
    write_legacy(raw, make_legacy_csv(days=2, month=1, names=names, tweak=demand, sign="export"), area="09")
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=1, month=1))
    df = data.load_hourly("09", raw=raw, check=False)
    day1 = df[df["date"] == pd.Timestamp("2099-01-01").date()]
    day2 = df[df["date"] == pd.Timestamp("2099-01-02").date()]
    assert (day1["resolution_min"] == 30).all() and (day2["resolution_min"] == 60).all()
    o = ds.hourly_overlap("09", raw)
    assert set(o["column"]) >= {"demand_mw", "solar_mw"} and (o["hours"] == 24).all()


# ---------------------------------------------------------------- yearly zips

def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, body in members.items():
            z.writestr(name, body)
    return path


def test_monthly_csvs_inside_a_yearly_zip_become_partitions(tmp_path):
    raw = tmp_path / "raw"
    jan, feb = make_csv(days=2, month=1), make_csv(days=2, month=2)
    make_zip(raw / "09" / "eria_jukyu_2098.zip", {"eria_jukyu_209901_09.csv": jan,
                                                   "eria_jukyu_209902_09.csv": feb, "readme.txt": b"x"})
    res = ds.build(raw)
    assert sorted(res.written) == ["area=09/year=2099/month=01", "area=09/year=2099/month=02"]
    assert res.not_read == ["09/eria_jukyu_2098.zip:readme.txt"]
    parts = ds.load_state(ds.store_for(raw))["partitions"]
    assert parts["area=09/year=2099/month=01"]["source_file"] == "eria_jukyu_2098.zip:eria_jukyu_209901_09.csv"
    assert parts["area=09/year=2099/month=01"]["sha256"] == hashlib.sha256(jan).hexdigest()
    df = data.load("09", raw=raw, check=False)  # SYNTHETIC months are 2 days long
    assert len(df) == 192 and set(df["source_file"]) == {"eria_jukyu_209901_09.csv", "eria_jukyu_209902_09.csv"}
    assert ds.build(raw).written == []  # unchanged zip, nothing rewritten


def test_monthly_csv_on_disk_wins_over_the_zip_copy(tmp_path):
    raw = tmp_path / "raw"
    old = make_csv(days=2, month=1, final=False)
    new = make_csv(days=3, month=1)
    make_zip(raw / "09" / "eria_jukyu_2098.zip", {"eria_jukyu_209901_09.csv": old})
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(new)
    ds.build(raw)
    assert len(data.load("09", raw=raw, check=False)) == 144
    assert ds.superseded(raw) == ["09/eria_jukyu_2098.zip:eria_jukyu_209901_09.csv"]
    assert ds.load_state(ds.store_for(raw))["partitions"]["area=09/year=2099/month=01"]["source_file"] == \
        "eria_jukyu_209901_09.csv"


def test_a_zip_that_cant_be_read_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=1, month=1))
    (raw / "09" / "eria_jukyu_2098.zip").write_bytes(b"PK\x03\x04 SYNTHETIC broken")
    res = ds.build(raw)
    assert "area=09/archive=eria_jukyu_2098.zip" in res.errors
    with pytest.raises(data.StoreError):
        data.load("09", raw=raw)


def test_zip_member_that_doesnt_parse_is_an_error_for_its_month(tmp_path):
    raw = tmp_path / "raw"
    make_zip(raw / "09" / "eria_jukyu_2098.zip", {"eria_jukyu_209901_09.csv": b"SYNTHETIC,garbage\n"})
    res = ds.build(raw)
    assert "area=09/year=2099/month=01" in res.errors


# ---------------------------------------------------------------- fetch

def test_fetch_legacy_downloads_once_then_keeps(tmp_path):
    src = legacy.SOURCES["03"]
    body = make_legacy_csv()
    routes = {src.file_url(fy): FakeResponse(200, body) for fy in range(src.first_fy, src.last_fy + 1)}
    s = FakeSession(routes)
    res = gf.fetch_legacy(s, tmp_path, "03", pause=0)
    assert [r.status for r in res] == ["new"] * 8 and len(s.calls) == 8
    assert (tmp_path / "area-2016.csv").read_bytes() == body
    s2 = FakeSession(routes)
    again = gf.fetch_legacy(s2, tmp_path, "03", pause=0)
    assert [r.status for r in again] == ["kept"] * 8 and s2.calls == []  # past years aren't asked again
    s3 = FakeSession(routes)
    assert [r.status for r in gf.fetch_legacy(s3, tmp_path, "03", refresh=True, pause=0)] == ["unchanged"] * 8
    assert gf.legacy_exit_code(res) == 0
    assert gf.fetch_legacy(FakeSession({}), tmp_path, "07") == []  # no older source known


def test_fetch_legacy_stops_after_a_refusal_and_respects_skip(tmp_path):
    src = legacy.SOURCES["03"]
    s = FakeSession({src.file_url(2016): FakeResponse(403)})
    res = gf.fetch_legacy(s, tmp_path, "03", pause=0)
    assert len(s.calls) == 1 and res[1].error.startswith("not asked")
    assert gf.legacy_exit_code(res) == 1
    s2 = FakeSession({})
    res2 = gf.fetch_legacy(s2, tmp_path, "03", pause=0, skip_reason="the monthly files were refused")
    assert s2.calls == [] and all(r.status == "error" for r in res2)


def test_fetch_legacy_rejects_html(tmp_path):
    src = legacy.SOURCES["03"]
    s = FakeSession({src.file_url(fy): FakeResponse(200, b"<html>moved</html>")
                     for fy in range(src.first_fy, src.last_fy + 1)})
    res = gf.fetch_legacy(s, tmp_path, "03", pause=0)
    assert all(r.status == "error" for r in res) and not list(tmp_path.iterdir())


def test_run_area_fetches_history_and_lists_it_in_the_manifest(tmp_path):
    src = legacy.SOURCES["03"]
    routes = {src.file_url(fy): FakeResponse(200, make_legacy_csv()) for fy in range(2016, 2024)}
    routes[gf.file_url(2026, 12, "03")] = FakeResponse(200, make_csv(days=1, month=12))

    class Args:
        probe = False
        start = "2026-12"
        dest = str(tmp_path)
        pause = 0
        refresh_history = False
    code = gf._run_area(FakeSession(routes), "03", Args, (2026, 12))
    assert code == 0
    m = json.loads((tmp_path / "manifest.json").read_text())["files"]
    assert "area-2016.csv" in m and m["area-2016.csv"]["url"] == src.file_url(2016)


def test_run_area_skips_history_when_monthly_files_are_refused(tmp_path):
    routes = {gf.file_url(2026, 12, "03"): FakeResponse(403)}

    class Args:
        probe = False
        start = "2026-12"
        dest = str(tmp_path)
        pause = 0
        refresh_history = False
    s = FakeSession(routes)
    assert gf._run_area(s, "03", Args, (2026, 12)) == 1
    assert len(s.calls) == 1  # the history wasn't asked for


def test_sources_json_history_matches_legacy_sources():
    areas = json.loads((ROOT / "data" / "grid" / "sources.json").read_text(encoding="utf-8"))["areas"]
    for code, a in areas.items():
        h = a["history"]
        assert h["status"] in ("verified", "listed", "unverified", "unknown")
        if code in legacy.SOURCES:
            src = legacy.SOURCES[code]
            assert h["status"] == "verified"
            if "file_urls" in h:  # every url as it was seen on the operator's page
                assert h["file_urls"] == [url for _, url in src.files()]
            else:
                assert h["file_url"].replace("YYYY", "2016") == src.file_url(2016)
            assert (h["first_fy"], h["last_fy"]) == (src.first_fy, src.last_fy)
            assert h["page"] == src.page
        else:
            assert h["status"] != "verified", f"area {code} is verified but has no reader"


# ---------------------------------------------------------------- report

def test_backfill_report_lists_rows_and_what_isnt_read(tmp_path):
    raw = tmp_path / "raw"
    write_legacy(raw, make_legacy_csv())
    (raw / "09").mkdir()
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=2, month=1))
    ds.build(raw)
    ds.build_hourly(raw)
    out = tmp_path / "BACKFILL.md"
    line = backfill.write(raw, None, out)
    assert "96 half-hour rows, 48 hourly rows" in line
    text = out.read_text(encoding="utf-8")
    assert "| 03 Tokyo |" in text and "48 h" in text and "| 09 Kyushu | 96 |" in text
    assert "unknown" in text and "| 10 Okinawa | none | none |" in text
    mtime = out.stat().st_mtime_ns
    backfill.write(raw, None, out)
    assert out.stat().st_mtime_ns == mtime  # unchanged report isn't rewritten


# ---------------------------------------------------------------- real files

@pytest.mark.skipif(not (REAL / "04" / "eria_jukyu_2024.zip").exists(), reason="no real Chubu zips")
def test_real_chubu_zips_fill_its_history(tmp_path):
    """Chubu's yearly zips (real, committed by fetch-grid.yml) give it every
    month from 2024-03, and the contract holds on FY2024."""
    store = tmp_path / "store"
    res = ds.build(REAL, store)
    assert not [k for k in res.errors if k.startswith("area=04")]
    parts = ds.load_state(store)["partitions"]
    chubu = sorted(k for k in parts if k.startswith("area=04/"))
    assert chubu[0] == "area=04/year=2024/month=03"
    assert parts["area=04/year=2024/month=04"]["source_file"] == "eria_jukyu_2024.zip:eria_jukyu_202404_04.csv"
    fy = data.load("04", "2024-04-01", "2025-04-01", raw=REAL, store=store, refresh=False)
    assert len(fy) == 365 * 48  # every half hour of FY2024, contract checked
    assert not fy["final"].any()  # like most areas, Chubu never marks a month 確報 (day 10)


def test_make_legacy_csv_is_balanced_for_both_signs():
    for sign in ("import", "export"):
        df = parse(make_legacy_csv(sign=sign))
        assert (legacy.balance_residual(df).abs() < 1e-9).all()
