"""Tests for kaze/capacity (day 17), on SYNTHETIC workbooks written here.

The header rows are the real files' (2026-11-30 release); the facilities,
operators, ids and municipality codes are made up (see
tests/fixtures/capacity/README.md).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import urllib.parse
from pathlib import Path

import openpyxl
import pytest

from kaze.capacity import __main__ as cli
from kaze.capacity import build, municipality, portal, read
from kaze.capacity.municipality import PREF_CODE, PREFECTURES, Municipality

FIX = Path(__file__).parent / "fixtures" / "capacity"
PAGE = (FIX / "SYNTHETIC_PublicInfo.html").read_text(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
RELEASE = dt.date(2099, 1, 31)


# ---------------------------------------------------------------- builders

def fac_row(fid, kind="太陽光", output=49.5, address="東京都江東区辰巳１", pv=60.0, reported="2024年5月"):
    """One 認定設備 row (columns A..S) with SYNTHETIC operator details."""
    return (None, fid, "SYNTHETIC株式会社", "SYNTHETIC 代表", "SYNTHETIC県SYNTHETIC市", "00-0000-0000",
            kind, output, address, 0, pv, 45000, "-", reported, "-", "-", "外部積立て", "-", "-")


def sheet_rows(facilities):
    return [
        (None,) * 19,
        (None, "※複数住所を持つ設備について、代表住所以外の筆数は「すべての設備所在地」シートを参照してください") + (None,) * 17,
        read.HEADER,
        (None,) * 8 + ("代表住所", "他の筆数") + (None,) * 4 + ("パワーコンディショナーの自立運転機能の有無", "給電用コンセントの有無", None, None, None),
        *facilities,
    ]


def make_workbook(path: Path, facilities, first_sheet="認定設備") -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = first_sheet
    for r in sheet_rows(facilities):
        ws.append(list(r))
    ws2 = wb.create_sheet("すべての設備所在地")
    ws2.append([None, "設備ID", "発電事業者名", "連番"])
    wb.save(path)
    return path


# made-up codes: only the first two digits (the prefecture) are real
CODE_NAMES = {
    "東京都": ["江東区", "町田市", "村山市_x", "東村山市", "武蔵村山市", "八丈町"],
    "三重県": ["四日市市", "木曽岬町", "伊勢市"],
    "長野県": ["大町市", "駒ヶ根市"],
    "奈良県": ["大和郡山市", "郡山町_x"],
    "岐阜県": ["郡上市"],
    "北海道": ["余市町", "札幌市"],
    "兵庫県": ["丹波篠山市"],
    "栃木県": ["栃木市"],
    "福岡県": ["那珂川市", "須恵町"],
    "高知県": ["梼原町"],
}


def code_list_rows():
    rows = [("団体コード", "都道府県名\n（漢字）", "市区町村名\n（漢字）", "都道府県名\n（カナ）", "市区町村名\n（カナ）")]
    for p in PREFECTURES:
        c = PREF_CODE[p]
        rows.append((f"{c}0006", p, None, "ｶﾅ", None))
        names = CODE_NAMES.get(p, [f"{p[:-1]}SYN市"])
        for i, n in enumerate(names, start=1):
            rows.append((f"{c}{i:03d}9", p, n, "ｶﾅ", "ｶﾅ"))
    return rows


def make_code_list(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "R6.1.1現在の団体"
    for r in code_list_rows():
        ws.append(list(r))
    wb.save(path)
    return path


@pytest.fixture(scope="module")
def munis():
    return municipality.from_rows(code_list_rows())


@pytest.fixture(scope="module")
def match(munis):
    return municipality.matcher(munis, municipality.load_aliases())


# ---------------------------------------------------------------- read

def test_header_is_the_real_files():
    rows = sheet_rows([])
    read.check_header(rows)  # no error


def test_header_change_is_refused():
    rows = sheet_rows([])
    bad = list(rows[2])
    bad[7], bad[10] = bad[10], bad[7]  # output and panel columns swapped
    rows[2] = tuple(bad)
    with pytest.raises(read.FormatError, match="column 8"):
        read.check_header(rows)


def test_parse_solar_operating_and_not_reported():
    f = read.parse_row(fac_row("SYN1"), "x")
    assert (f.kind, f.output_kw, f.pv_kw, f.operating, f.started) == ("solar", 49.5, 60.0, True, "2024-05")
    g = read.parse_row(fac_row("SYN2", reported="-"), "x")
    assert (g.operating, g.started) == (False, None)


def test_other_kinds_have_no_panels():
    f = read.parse_row(fac_row("SYN3", kind="陸上風力（リプレース）", output=1990, pv="-"), "x")
    assert f.kind == "wind_onshore" and f.pv_kw is None
    with pytest.raises(read.FormatError, match="panel output"):
        read.parse_row(fac_row("SYN4", kind="水力", pv=10.0), "x")


@pytest.mark.parametrize("row, msg", [
    (fac_row("SYN5", kind="潮力"), "unknown 発電設備区分"),
    (fac_row("SYN6", pv="-"), "not a number"),
    (fac_row("SYN7", output=-1), "negative"),
    (fac_row("SYN8", output="49.5"), "not a number"),
    (fac_row("SYN9", reported="2024/05"), "運転開始報告年月"),
    (fac_row("SYN10", reported="2024年13月"), "運転開始報告年月"),
    (fac_row("SYN11", address=None), "no address"),
])
def test_bad_rows_are_refused_with_the_row(row, msg):
    with pytest.raises(read.FormatError, match=msg):
        read.parse_rows(sheet_rows([row]), "SYN.xlsx")


def test_row_number_in_error():
    with pytest.raises(read.FormatError, match=r"SYN.xlsx row 6"):
        read.parse_rows(sheet_rows([fac_row("A"), fac_row("B", output=-5)]), "SYN.xlsx")


def test_duplicate_id_and_blank_rows():
    rows = sheet_rows([fac_row("SYN1"), (None,) * 19, fac_row("SYN2")])
    assert [f.id for f in read.parse_rows(rows)] == ["SYN1", "SYN2"]
    with pytest.raises(read.FormatError, match="appears twice"):
        read.parse_rows(sheet_rows([fac_row("SYN1"), fac_row("SYN1")]))


def test_read_file_roundtrip(tmp_path):
    p = make_workbook(tmp_path / "13.東京都_209901.xlsx", [fac_row("SYN1"), fac_row("SYN2", kind="バイオマス", pv="-")])
    fs = read.read_file(p)
    assert [f.kind for f in fs] == ["solar", "biomass"]
    # the operator's name, phone and address aren't in a Facility at all
    assert not any("SYNTHETIC" in str(v) for f in fs for v in vars(f).values())


def test_read_file_refuses_wrong_sheet_and_non_xlsx(tmp_path):
    p = make_workbook(tmp_path / "a.xlsx", [fac_row("SYN1")], first_sheet="Sheet1")
    with pytest.raises(read.FormatError, match="first sheet"):
        read.read_file(p)
    q = tmp_path / "b.xlsx"
    q.write_bytes(b"<html>maintenance</html>")
    with pytest.raises(read.FormatError, match="not a readable"):
        read.read_file(q)


# ---------------------------------------------------------------- municipality

def test_code_list_checks():
    rows = code_list_rows()
    assert len(municipality.from_rows(rows)) > 47
    with pytest.raises(municipality.MunicipalityError, match="header"):
        municipality.from_rows([("code", "pref", "name")] + rows[1:])
    bad = rows[:2] + [("990019", "北海道", "札幌市", "", "")] + rows[2:]
    with pytest.raises(municipality.MunicipalityError, match="doesn't go with"):
        municipality.from_rows(bad)
    dup = rows + [rows[2]]
    with pytest.raises(municipality.MunicipalityError, match="twice"):
        municipality.from_rows(dup)
    no_okinawa = [r for r in rows if r[1] != "沖縄県"]
    with pytest.raises(municipality.MunicipalityError, match="no municipalities"):
        municipality.from_rows(no_okinawa)


@pytest.mark.parametrize("pref, address, name, how", [
    ("三重県", "三重県四日市市日永１", "四日市市", "name"),        # 市 inside the name
    ("長野県", "長野県大町市大町１", "大町市", "name"),            # 町 inside the name
    ("東京都", "東京都東村山市本町１", "東村山市", "name"),        # longest name wins
    ("東京都", "東京都町田市原町田１", "町田市", "name"),
    ("奈良県", "奈良県大和郡山市北郡山町１", "大和郡山市", "name"),  # 郡 inside the name
    ("岐阜県", "岐阜県郡上市八幡町１", "郡上市", "name"),
    ("三重県", "三重県桑名郡木曽岬町大字中和泉１", "木曽岬町", "county"),
    ("北海道", "北海道余市郡余市町黒川町１", "余市町", "county"),  # 市 inside the county
    ("三重県", "三重県　伊勢市 小俣町１", "伊勢市", "name"),        # spaces ignored
    ("兵庫県", "兵庫県篠山市北新町１", "丹波篠山市", "alias"),
    ("福岡県", "福岡県筑紫郡那珂川町片縄１", "那珂川市", "alias"),
    ("栃木県", "栃木県下都賀郡岩舟町静１", "栃木市", "alias"),
    ("福岡県", "福岡県糟屋郡須惠町大字須惠１", "須恵町", "alias"),
    ("長野県", "長野県駒ケ根市赤穂１", "駒ヶ根市", "alias"),
    ("高知県", "高知県高岡郡檮原町太田戸１", "梼原町", "alias"),
    ("東京都", "東京都八丈島八丈町三根１", "八丈町", "alias"),
])
def test_match(match, pref, address, name, how):
    m, got = match.match(pref, address)
    assert (m.name if m else None, got) == (name, how)


def test_no_match_is_none(match):
    assert match.match("岐阜県", "岐阜県岐阜都市計画事業１") == (None, "none")
    with pytest.raises(municipality.MunicipalityError):
        match.match("東京", "東京江東区")


def test_alias_must_point_into_the_list(munis):
    with pytest.raises(municipality.MunicipalityError, match="isn't in the code list"):
        municipality.matcher(munis, {("兵庫県", "篠山市"): "篠山丹波市"})


def test_real_aliases_are_documented():
    raw = json.loads((ROOT / "data" / "capacity" / "sources.json").read_text(encoding="utf-8"))
    for a in raw["aliases"]["list"]:
        assert a["prefecture"] in PREF_CODE and a["why"] and a["written"] != a["is"]
    assert len(municipality.load_aliases()) == len(raw["aliases"]["list"])


def test_read_code_list_file(tmp_path):
    p = make_code_list(tmp_path / "m.xlsx")
    assert len(municipality.read_code_list(p)) == len(municipality.from_rows(code_list_rows()))


# ---------------------------------------------------------------- areas

def test_prefecture_areas_follow_the_weather_points():
    areas = build.prefecture_areas()
    assert list(areas) == list(PREFECTURES)
    assert areas["沖縄県"] == "10" and areas["新潟県"] == "02" and areas["山梨県"] == "03"
    assert areas["静岡県"] == "04" and areas["長野県"] == "04"
    points = json.loads((ROOT / "data" / "weather" / "sources.json").read_text(encoding="utf-8"))["points"]["list"]
    assert all(areas[p["name_ja"]] == p["area"] for p in points)


def test_split_prefectures_agree_with_the_rule(tmp_path):
    areas = build.prefecture_areas()
    assert build.split_prefectures(areas=areas) == {"静岡県", "岐阜県", "三重県", "福井県", "兵庫県"}
    raw = json.loads((ROOT / "data" / "capacity" / "sources.json").read_text(encoding="utf-8"))
    raw["areas"]["split_prefectures"][0]["assigned_to"] = "03"
    p = tmp_path / "s.json"
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(build.AreaError, match="静岡県"):
        build.split_prefectures(p, areas)


def test_two_points_in_one_prefecture_is_an_error(tmp_path):
    raw = json.loads((ROOT / "data" / "weather" / "sources.json").read_text(encoding="utf-8"))
    raw["points"]["list"].append(dict(raw["points"]["list"][0], id="dup"))
    p = tmp_path / "w.json"
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(build.AreaError, match="two weather points"):
        build.prefecture_areas(p)


# ---------------------------------------------------------------- aggregate

def F(fid, kind="solar", out=10.0, pv=12.0, operating=True, address="東京都江東区辰巳１"):
    return read.Facility(id=fid, kind=kind, output_kw=out, pv_kw=pv if kind == "solar" else None,
                         operating=operating, started="2020-01" if operating else None, address=address)


@pytest.fixture
def small(match):
    facs = {p: [] for p in PREFECTURES}
    facs["東京都"] = [F("a", out=10, pv=12), F("b", out=20.25, pv=30), F("c", out=5, operating=False),
                    F("d", kind="biomass", out=100), F("e", out=1, pv=1, address="東京都どこか町１２")]
    facs["静岡県"] = [F("f", out=40, pv=50, address="静岡県静岡SYN市１")]
    facs["三重県"] = [F("g", out=2, pv=9, address="三重県四日市市１")]  # panels > 3× output
    areas = build.prefecture_areas()
    return build.aggregate(RELEASE, facs, match, areas, build.split_prefectures(areas=areas))


def _get(rows, **kw):
    return [r for r in rows if all(str(r[k]) == str(v) for k, v in kw.items())]


def test_sums_by_hand(small):
    (koto,) = _get(small.municipality, prefecture="東京都", municipality="江東区", kind="solar", status="operating")
    assert (koto["facilities"], koto["output_kw"], koto["pv_kw"]) == (2, "30.2", "42.0")  # 10 + 20.25
    (nr,) = _get(small.municipality, prefecture="東京都", kind="solar", status="not_reported")
    assert nr["facilities"] == 1 and nr["output_kw"] == "5.0"
    (bio,) = _get(small.municipality, kind="biomass")
    assert bio["pv_kw"] == ""
    (tokyo,) = _get(small.area, area="03", kind="solar", status="operating")
    assert (tokyo["facilities"], tokyo["output_kw"], tokyo["output_kw_in_split_prefectures"]) == (3, "31.2", "0.0")
    (chubu,) = _get(small.area, area="04", kind="solar", status="operating")
    assert (chubu["output_kw"], chubu["output_kw_in_split_prefectures"]) == ("42.0", "42.0")  # 静岡 40 + 三重 2


def test_unmatched_stays_in_its_prefecture(small):
    (u,) = _get(small.municipality, prefecture="東京都", muni_code="")
    assert u["municipality"] == "" and u["output_kw"] == "1.0"
    assert small.unmatched == [{"prefecture": "東京都", "starts_with": "どこか町", "facilities": 1}]
    assert small.match == {"name": 6, "none": 1}


def test_levels_add_up(small):
    for kind in ("solar", "biomass"):
        for st in build.STATUSES:
            tot = [sum(float(r["output_kw"]) for r in _get(rows, kind=kind, status=st))
                   for rows in (small.municipality, small.prefecture, small.area)]
            assert tot[0] == pytest.approx(tot[1]) == pytest.approx(tot[2])


def test_flags(small):
    assert small.solar_high_ratio == 1
    assert small.largest_kw == {"solar": 40.0, "biomass": 100.0}
    (shz,) = _get(small.prefecture, prefecture="静岡県")
    assert shz["split"] == "yes" and shz["area"] == "04"


def test_missing_prefecture_is_an_error(match):
    areas = build.prefecture_areas()
    with pytest.raises(build.AreaError, match="沖縄県"):
        build.aggregate(RELEASE, {p: [] for p in PREFECTURES[:-1]}, match, areas, set())


def test_address_head_drops_numbers():
    assert build.address_head("兵庫県", "兵庫県篠山市西八上５５") == "篠山市西八上"
    assert build.address_head("千葉県", "千葉県山武郡九十九里町片貝1") == "山武郡九十九里町"[:8]


def test_written_files_have_no_addresses_and_are_stable(small, tmp_path):
    man = build.manifest(small, [], "0" * 64, "2099-02-01T00:00:00Z")
    man["files"] = []
    assert build.write(small, man, tmp_path) == ["municipality.csv", "prefecture.csv", "area.csv",
                                                 "manifest.json", "CAPACITY.md"]
    text = "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())
    assert "辰巳" not in text and "SYNTHETIC株式会社" not in text
    rows = list(csv.DictReader(io.StringIO((tmp_path / "municipality.csv").read_text(encoding="utf-8"))))
    assert rows[0].keys() == set(build.FIELDS_M) and all(r["as_of"] == "2099-01-31" for r in rows)
    assert build.write(small, man, tmp_path) == []  # same input, nothing rewritten


def test_report(small):
    man = build.manifest(small, [], "0" * 64, "2099-02-01T00:00:00Z")
    md = build.report(small, man)
    assert "as of 2099-01-31" in md
    assert "| 03 Tokyo | 3 | 0.0 |" in md  # 31.2 kW = 0.0 MW
    assert "**1 not matched**" in md and "Solar under 20 kW is not in the list" in md
    assert "fit-portal.go.jp" in md and "加工して作成" in md


# ---------------------------------------------------------------- portal

def test_page_date_and_links():
    assert portal.as_of(PAGE) == RELEASE
    ls = portal.links(PAGE)
    assert [l.prefecture for l in ls] == list(PREFECTURES)
    assert ls[12].url == "https://www.fit-portal.go.jp/servlet/servlet.FileDownload?retURL=%2Fapex%2FPublicInfo&file=SYNTHETIC13"


def test_page_problems():
    with pytest.raises(portal.PortalError, match="0 release dates"):
        portal.as_of(PAGE.replace("2099年1月31日 時点", ""))
    with pytest.raises(portal.PortalError, match="2 release dates"):
        portal.as_of(PAGE + "<p>2099年2月28日 時点</p>")
    with pytest.raises(portal.PortalError, match="missing.*沖縄県"):
        portal.links(PAGE.replace(">沖縄県<", ">沖縄<"))
    with pytest.raises(portal.PortalError, match="twice.*東京都"):
        portal.links(PAGE.replace(">神奈川県<", ">東京都<"))


def test_file_names():
    assert portal.file_name_from({"Content-Disposition": 'inline; filename="13.%E6%9D%B1%E4%BA%AC%E9%83%BD_209901.xlsx"'}) == "13.東京都_209901.xlsx"
    assert portal.file_name_from({"content-disposition": "attachment; filename*=UTF-8''47.%E6%B2%96%E7%B8%84%E7%9C%8C_209901.xlsx"}) == "47.沖縄県_209901.xlsx"
    with pytest.raises(portal.PortalError):
        portal.file_name_from({})
    portal.check_file_name("13.東京都_209901.xlsx", "東京都", RELEASE)
    for name, msg in [("14.東京都_209901.xlsx", "link gave"), ("13.東京都_209812.xlsx", "release"),
                      ("東京都.xlsx", "isn't"), ("13.神奈川県_209901.xlsx", "link gave")]:
        with pytest.raises(portal.PortalError, match=msg):
            portal.check_file_name(name, "東京都", RELEASE)


class FakeResponse:
    def __init__(self, status=200, content=b"", headers=None, text=""):
        self.status_code, self.content, self.headers, self.text = status, content, headers or {}, text
        self.encoding = "utf-8"


class FakeSession:
    """Serves the SYNTHETIC page and a tiny workbook per prefecture."""

    def __init__(self, tmp_path, page=PAGE, refuse=None, broken=None):
        self.page, self.refuse, self.broken, self.calls = page, refuse, broken, []
        self.book = {}
        for p in PREFECTURES:
            path = make_workbook(tmp_path / f"src_{PREF_CODE[p]}.xlsx",
                                 [fac_row(f"SYN{PREF_CODE[p]}1", address=f"{p}{CODE_NAMES.get(p, [p[:-1] + 'SYN市'])[0]}１")])
            self.book[p] = path.read_bytes()
        self.codes = make_code_list(tmp_path / "codes.xlsx").read_bytes()

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        assert headers and headers["User-Agent"].startswith("kaze/")
        if url == portal.PAGE:
            return FakeResponse(text=self.page)
        if url == portal.CODE_LIST_URL:
            return FakeResponse(content=self.codes)
        i = int(url.rsplit("SYNTHETIC", 1)[1])
        p = PREFECTURES[i - 1]
        if p == self.refuse:
            return FakeResponse(status=403)
        name = f"{PREF_CODE[p]}.{p}_209901.xlsx"
        cd = {"Content-Disposition": 'inline; filename="' + urllib.parse.quote(name) + '"'}
        body = b"<html>" if p == self.broken else self.book[p]
        return FakeResponse(content=body, headers=cd)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download_all(tmp_path):
    s = FakeSession(tmp_path)
    release, dls = portal.download_all(s, PAGE, tmp_path / "dl", pause=0)
    assert release == RELEASE and len(dls) == 47
    assert dls[0].file_name == "01.北海道_209901.xlsx" and (tmp_path / "dl" / dls[0].file_name).exists()
    assert dls[0].sha256 == portal.sha256(s.book["北海道"])


def test_download_refused_or_broken(tmp_path):
    with pytest.raises(portal.PortalError) as e:
        portal.download_all(FakeSession(tmp_path, refuse="大阪府"), PAGE, tmp_path / "dl", pause=0)
    assert e.value.status == 403
    with pytest.raises(portal.PortalError, match="isn't an .xlsx"):
        portal.download_all(FakeSession(tmp_path, broken="青森県"), PAGE, tmp_path / "dl2", pause=0)


def test_local_files(tmp_path):
    s = FakeSession(tmp_path)
    _, dls = portal.download_all(s, PAGE, tmp_path / "dl", pause=0)
    release, got = portal.local_files(tmp_path / "dl", RELEASE)
    assert [d.sha256 for d in got] == [d.sha256 for d in dls]
    with pytest.raises(portal.PortalError, match="release date"):
        portal.local_files(tmp_path / "dl", dt.date(2099, 2, 28))
    (tmp_path / "dl" / "47.沖縄県_209901.xlsx").rename(tmp_path / "dl" / "47.沖縄県_209902.xlsx")
    with pytest.raises(portal.PortalError, match="expected one release"):
        portal.local_files(tmp_path / "dl", RELEASE)
    (tmp_path / "dl" / "47.沖縄県_209902.xlsx").unlink()
    with pytest.raises(portal.PortalError, match="沖縄県"):
        portal.local_files(tmp_path / "dl", RELEASE)


def _out(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "sources.json").write_text((ROOT / "data" / "capacity" / "sources.json").read_text(encoding="utf-8"), encoding="utf-8")
    return out


def test_cli_fetch_then_nothing_new(tmp_path, monkeypatch, capsys):
    import requests

    s = FakeSession(tmp_path)
    monkeypatch.setattr(requests, "Session", lambda: s)
    monkeypatch.setattr(portal.time, "sleep", lambda _: None)
    out = _out(tmp_path)
    codes = out / "raw" / "municipalities.xlsx"
    args = ["--fetch", "--out", str(out), "--code-list", str(codes), "--scratch", str(tmp_path / "scratch")]
    assert cli.main(args) == 0
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert man["as_of"] == "2099-01-31" and len(man["files"]) == 47 and man["raw_committed"] is False
    assert man["address_match"]["none"] == 0
    assert codes.exists()
    area = list(csv.DictReader(io.StringIO((out / "area.csv").read_text(encoding="utf-8"))))
    assert sum(int(r["facilities"]) for r in area) == 47
    n = len(s.calls)
    assert cli.main(args) == 0  # same release: only the page is read
    assert len(s.calls) == n + 1 and "nothing to download" in capsys.readouterr().out


def test_cli_refusal_writes_nothing(tmp_path, monkeypatch):
    import requests

    monkeypatch.setattr(requests, "Session", lambda: FakeSession(tmp_path, refuse="福岡県"))
    monkeypatch.setattr(portal.time, "sleep", lambda _: None)
    out = _out(tmp_path)
    assert cli.main(["--fetch", "--out", str(out), "--code-list", str(out / "raw" / "m.xlsx"),
                     "--scratch", str(tmp_path / "scratch")]) == 1
    assert not (out / "manifest.json").exists()


def test_cli_from_folder(tmp_path):
    s = FakeSession(tmp_path)
    portal.download_all(s, PAGE, tmp_path / "dl", pause=0)
    out = _out(tmp_path)
    codes = make_code_list(tmp_path / "codes2.xlsx")
    assert cli.main(["--from", str(tmp_path / "dl"), "--as-of", "2099-01-31", "--out", str(out),
                     "--code-list", str(codes)]) == 0
    assert (out / "CAPACITY.md").read_text(encoding="utf-8").startswith("# Certified solar capacity")


def test_workflow_doesnt_commit_raw_files():
    wf = (ROOT / ".github" / "workflows" / "fetch-capacity.yml").read_text(encoding="utf-8")
    assert "git add data/capacity" in wf and "upload-artifact" in wf and "workflow_dispatch" in wf
    # the Excel files go to the runner's temp folder, never into the repo
    assert '--scratch "$RUNNER_TEMP/capacity"' in wf
