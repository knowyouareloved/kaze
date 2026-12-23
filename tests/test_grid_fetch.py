"""Tests for kaze.grid.fetch. No network: a fake session returns canned
responses. The CSV bytes below are SYNTHETIC placeholders, not real grid data."""
import argparse
import datetime as dt
import io
import json
import re
import zipfile
from dataclasses import replace

import pytest

from kaze.grid import fetch as gf

SYNTHETIC_CSV = "SYNTHETIC,not real data\n2024/3/1,0:00,1\n".encode("shift_jis")


class FakeResponse:
    def __init__(self, status_code=200, content=b""):
        self.status_code = status_code
        self.content = content


class FakeSession:
    """Maps url -> FakeResponse (or an exception to raise). Unknown urls 404."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append((url, headers))
        r = self.routes.get(url, FakeResponse(404))
        if isinstance(r, Exception):
            raise r
        return r


# ---------------------------------------------------------------- urls & months

def test_file_name_and_url():
    assert gf.file_name(2024, 3) == "eria_jukyu_202403_09.csv"
    assert gf.file_url(2025, 12) == (
        "https://www.kyuden.co.jp/td_area_jukyu/csv/eria_jukyu_202512_09.csv")


def test_file_name_rejects_unknown_area_and_bad_month():
    with pytest.raises(ValueError):
        gf.file_name(2024, 3, area="11")  # there are only ten areas
    with pytest.raises(ValueError):
        gf.file_name(2024, 13)


@pytest.mark.parametrize("text,expected", [
    ("2024-03", (2024, 3)), ("202403", (2024, 3)), ("2026/12", (2026, 12))])
def test_parse_month(text, expected):
    assert gf.parse_month(text) == expected


@pytest.mark.parametrize("bad", ["2024-13", "2024-3", "march", ""])
def test_parse_month_rejects(bad):
    with pytest.raises(ValueError):
        gf.parse_month(bad)


def test_month_range_crosses_year_and_includes_both_ends():
    assert gf.month_range((2024, 11), (2025, 2)) == [
        (2024, 11), (2024, 12), (2025, 1), (2025, 2)]
    assert gf.month_range((2024, 3), (2024, 3)) == [(2024, 3)]
    assert gf.month_range((2025, 1), (2024, 12)) == []


def test_month_range_from_first_month_counts():
    # 2024-03 .. 2026-12 is 10 + 12 + 12 months
    assert len(gf.month_range((2024, 3), (2026, 12))) == 34


def test_current_month_uses_japan_time():
    # 2026-11-30 20:00 UTC is already 2026-12-01 05:00 in Japan
    now = dt.datetime(2026, 11, 30, 20, 0, tzinfo=dt.timezone.utc)
    assert gf.current_month(now) == (2026, 12)
    with pytest.raises(ValueError):
        gf.current_month(dt.datetime(2026, 12, 1))


# ---------------------------------------------------------------- change detection

def test_write_if_changed(tmp_path):
    p = tmp_path / "sub" / "f.csv"
    assert gf.write_if_changed(p, b"a,b\n") == "new"
    mtime = p.stat().st_mtime_ns
    assert gf.write_if_changed(p, b"a,b\n") == "unchanged"
    assert p.stat().st_mtime_ns == mtime  # not rewritten
    assert gf.write_if_changed(p, b"a,c\n") == "changed"
    assert p.read_bytes() == b"a,c\n"
    assert not list(tmp_path.rglob("*.part"))


def test_write_if_changed_keeps_bytes_exactly(tmp_path):
    p = tmp_path / "f.csv"
    gf.write_if_changed(p, SYNTHETIC_CSV)
    assert p.read_bytes() == SYNTHETIC_CSV  # no decoding / newline translation


@pytest.mark.parametrize("data,ok", [
    (SYNTHETIC_CSV, True),
    (b"\xef\xbb\xbfa,b\n", True),
    (b"<!DOCTYPE html><html>not found</html>", False),
    (b"   <html><body>error</body></html>", False),
    (b"", False),
    (b"no commas here", False),
])
def test_looks_like_csv(data, ok):
    assert gf.looks_like_csv(data) is ok


# ---------------------------------------------------------------- fetching

def test_fetch_one_statuses():
    url = gf.file_url(2024, 3)
    assert gf.fetch_one(FakeSession({url: FakeResponse(200, SYNTHETIC_CSV)}), url) == SYNTHETIC_CSV
    assert gf.fetch_one(FakeSession({}), url) is None  # 404 = not published
    with pytest.raises(gf.FetchError, match="HTTP 500"):
        gf.fetch_one(FakeSession({url: FakeResponse(500)}), url)
    with pytest.raises(gf.FetchError, match="doesn't look like a CSV"):
        gf.fetch_one(FakeSession({url: FakeResponse(200, b"<html></html>")}), url)
    with pytest.raises(gf.FetchError, match="ConnectionError"):
        gf.fetch_one(FakeSession({url: ConnectionError("boom")}), url)


def test_fetch_one_sends_user_agent():
    url = gf.file_url(2024, 3)
    s = FakeSession({url: FakeResponse(200, SYNTHETIC_CSV)})
    gf.fetch_one(s, url)
    assert "kaze" in s.calls[0][1]["User-Agent"]


def test_fetch_area_only_rewrites_changed_files(tmp_path):
    u = {m: gf.file_url(2024, m) for m in (3, 4, 5)}
    routes = {u[3]: FakeResponse(200, SYNTHETIC_CSV), u[4]: FakeResponse(200, SYNTHETIC_CSV)}
    first = gf.fetch_area(FakeSession(routes), tmp_path, start=(2024, 3), end=(2024, 5), pause=0)
    assert [r.status for r in first] == ["new", "new", "missing"]

    # next day: march unchanged, april revised (provisional -> final), may published
    revised = SYNTHETIC_CSV + b"2024/4/30,23:30,2\n"
    routes = {u[3]: FakeResponse(200, SYNTHETIC_CSV), u[4]: FakeResponse(200, revised),
              u[5]: FakeResponse(200, SYNTHETIC_CSV)}
    second = gf.fetch_area(FakeSession(routes), tmp_path, start=(2024, 3), end=(2024, 5), pause=0)
    assert [r.status for r in second] == ["unchanged", "changed", "new"]
    assert (tmp_path / "eria_jukyu_202404_09.csv").read_bytes() == revised


def test_fetch_area_keeps_going_after_an_error(tmp_path):
    u3, u4 = gf.file_url(2024, 3), gf.file_url(2024, 4)
    routes = {u3: FakeResponse(503), u4: FakeResponse(200, SYNTHETIC_CSV)}
    res = gf.fetch_area(FakeSession(routes), tmp_path, start=(2024, 3), end=(2024, 4), pause=0)
    assert [r.status for r in res] == ["error", "new"]
    assert "503" in res[0].error
    assert not (tmp_path / "eria_jukyu_202403_09.csv").exists()


def test_fetch_area_stops_asking_once_refused(tmp_path):
    # SYNTHETIC: the server refuses the first month (like Tokyo and Kansai on
    # 2026-12-18), so the other months aren't requested at all in this run
    u = {m: gf.file_url(2024, m) for m in (3, 4, 5)}
    routes = {u[3]: FakeResponse(403), u[4]: FakeResponse(200, SYNTHETIC_CSV),
              u[5]: FakeResponse(200, SYNTHETIC_CSV)}
    session = FakeSession(routes)
    res = gf.fetch_area(session, tmp_path, start=(2024, 3), end=(2024, 5), pause=0)
    assert [r.status for r in res] == ["error", "error", "error"]   # still a failure, loudly
    assert "HTTP 403" in res[0].error
    assert res[1].error.startswith("not asked: eria_jukyu_202403_09.csv was refused (HTTP 403)")
    assert [url for url, _ in session.calls] == [u[3]]
    assert gf.exit_code(res, (2024, 5)) != 0


def test_fetch_area_too_many_requests_also_stops(tmp_path):
    u3 = gf.file_url(2024, 3)
    session = FakeSession({u3: FakeResponse(429)})
    gf.fetch_area(session, tmp_path, start=(2024, 3), end=(2024, 6), pause=0)
    assert len(session.calls) == 1


def test_fetch_error_keeps_the_status():
    with pytest.raises(gf.FetchError) as e:
        gf.fetch_one(FakeSession({"u": FakeResponse(403)}), "u")
    assert e.value.status == 403
    with pytest.raises(gf.FetchError) as e:
        gf.fetch_one(FakeSession({"u": OSError("down")}), "u")
    assert e.value.status is None


def test_exit_code():
    R = gf.Result
    end = (2024, 5)
    ok = [R("eria_jukyu_202404_09.csv", "u", "new"), R("eria_jukyu_202405_09.csv", "u", "missing")]
    assert gf.exit_code(ok, end) == 0  # newest month not out yet is fine
    gap = [R("eria_jukyu_202404_09.csv", "u", "missing"), R("eria_jukyu_202405_09.csv", "u", "new")]
    assert gf.exit_code(gap, end) == 1  # an older month vanishing is not
    err = [R("eria_jukyu_202405_09.csv", "u", "error", error="x")]
    assert gf.exit_code(err, end) == 1


def test_manifest_is_stable_and_merges(tmp_path):
    m = tmp_path / "manifest.json"
    r1 = [gf.Result("b.csv", "ub", "new", 3, "hb"), gf.Result("a.csv", "ua", "new", 2, "ha")]
    assert gf.update_manifest(m, r1, "09") == "new"
    # same results again -> manifest untouched (no timestamps)
    assert gf.update_manifest(m, r1, "09") == "unchanged"
    # a failed month keeps its previous entry; a changed one is updated
    r2 = [gf.Result("a.csv", "ua", "error", error="x"), gf.Result("b.csv", "ub", "changed", 4, "hb2")]
    assert gf.update_manifest(m, r2, "09") == "changed"
    files = json.loads(m.read_text())["files"]
    assert list(files) == ["a.csv", "b.csv"]
    assert files["a.csv"]["sha256"] == "ha"
    assert files["b.csv"] == {"url": "ub", "bytes": 4, "sha256": "hb2"}


def test_summarize():
    R = gf.Result
    assert gf.summarize([R("a", "u", "new"), R("b", "u", "new"), R("c", "u", "missing")]) == {
        "new": 2, "missing": 1}


def _sources():
    return json.loads((gf.Path(__file__).resolve().parent.parent
                       / "data" / "grid" / "sources.json").read_text(encoding="utf-8"))


def test_sources_json_matches_code():
    areas = _sources()["areas"]
    assert sorted(areas) == sorted(gf.AREAS) == [f"{i:02d}" for i in range(1, 11)]
    for code, a in gf.AREAS.items():
        src = areas[code]
        assert src["name"] == a.name
        assert src["status"] == a.status
        assert gf.parse_month(src["first_month"]) == a.first_month
        assert src["credit"] and src["page"], code
        if a.base_url:
            assert src["file_url"] == a.base_url + f"eria_jukyu_YYYYMM_{code}.csv"
        else:
            assert src["file_url"] is None
        assert src.get("evidence"), f"{code}: say how the url was found"


# ---------------------------------------------------------------- all ten areas

def test_every_area_with_a_url_uses_the_standard_file_name():
    for code in gf.BASE_URLS:
        url = gf.file_url(2025, 7, code)
        assert url.startswith("https://")
        assert url.endswith(f"/eria_jukyu_202507_{code}.csv")


def test_area_statuses():
    assert gf.areas_with("verified") == ["01", "02", "03", "04", "05", "06", "07", "08", "09"]
    assert gf.areas_with("unknown") == []
    assert gf.areas_with("unverified") == ["10"]
    with pytest.raises(ValueError):
        gf.areas_with("maybe")


@pytest.mark.parametrize("arg,expected", [
    ("09", ["09"]), ("1,3", ["01", "03"]), ("01, 08", ["01", "08"]),
    ("verified", ["01", "02", "03", "04", "05", "06", "07", "08", "09"]),
    ("unverified", ["10"])])
def test_resolve_areas(arg, expected):
    assert gf.resolve_areas(arg) == expected


@pytest.mark.parametrize("bad", ["", "11", "kyushu"])
def test_resolve_areas_rejects(bad):
    with pytest.raises(ValueError):
        gf.resolve_areas(bad)


def test_exit_code_allows_late_months_only_for_laggy_areas():
    R = gf.Result
    end = (2026, 12)
    names = [gf.file_name(2026, m, "02") for m in (9, 10, 11, 12)]
    late = [R(names[0], "u", "new"), R(names[1], "u", "new"),
            R(names[2], "u", "missing"), R(names[3], "u", "missing")]
    assert gf.exit_code(late, end, "02") == 0  # tohoku: lag=2, two trailing months fine
    three = [R(names[0], "u", "new")] + [R(n, "u", "missing") for n in names[1:]]
    assert gf.exit_code(three, end, "02") == 0  # newest + 2 more
    four = [R(n, "u", "missing") for n in names]
    assert gf.exit_code(four, end, "02") == 1  # four in a row is too many
    k = [gf.file_name(2026, m, "09") for m in (11, 12)]
    assert gf.exit_code([R(k[0], "u", "missing"), R(k[1], "u", "missing")], end, "09") == 1  # kyushu: no lag
    gap = [R(names[0], "u", "missing"), R(names[1], "u", "new"),
           R(names[2], "u", "missing"), R(names[3], "u", "missing")]
    assert gf.exit_code(gap, end, "02") == 1  # a hole in the middle is never fine


def test_fetch_area_for_another_area_writes_its_own_names(tmp_path):
    url = gf.file_url(2024, 4, "01")
    assert url.startswith("https://www.hepco.co.jp/")
    res = gf.fetch_area(FakeSession({url: FakeResponse(200, SYNTHETIC_CSV)}), tmp_path,
                        area="01", start=(2024, 4), end=(2024, 4), pause=0)
    assert [r.status for r in res] == ["new"]
    assert (tmp_path / "eria_jukyu_202404_01.csv").read_bytes() == SYNTHETIC_CSV


def test_probe_area_stops_at_first_file_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    nov = gf.file_url(2026, 11, "06")
    s = FakeSession({nov: FakeResponse(200, SYNTHETIC_CSV)})
    res = gf.probe_area(s, "06", end=(2026, 12))
    assert [r.status for r in res] == ["missing", "found"]
    assert len(s.calls) == 2  # stopped after the first hit
    assert not list(tmp_path.iterdir())


def test_probe_area_reports_html_and_misses():
    dec = gf.file_url(2026, 12, "10")
    s = FakeSession({dec: FakeResponse(200, b"<!DOCTYPE html><html>moved</html>")})
    res = gf.probe_area(s, "10", end=(2026, 12), months=3)
    assert [r.status for r in res] == ["error", "missing", "missing"]
    assert gf.file_name(2026, 10, "10") == res[-1].name  # walked back across months


def test_probe_area_crosses_new_year():
    s = FakeSession({})
    res = gf.probe_area(s, "05", end=(2027, 1), months=2)
    assert [r.name for r in res] == ["eria_jukyu_202701_05.csv", "eria_jukyu_202612_05.csv"]


def test_chubu_url_matches_the_links_copied_from_its_page():
    assert gf.file_url(2026, 12, "04") == (
        "https://powergrid.chuden.co.jp/denki_yoho_content_data/eria_jukyu_202612_04.csv")


def test_resolve_areas_rejects_an_area_without_url(monkeypatch):
    monkeypatch.setitem(gf.AREAS, "04", gf.Area("Chubu", None, (2024, 4), "unknown"))
    monkeypatch.delitem(gf.BASE_URLS, "04")
    with pytest.raises(ValueError, match="no known file url"):
        gf.resolve_areas("04")


def test_main_rejects_unknown_area_and_multi_area_dest(capsys):
    with pytest.raises(SystemExit):
        gf.main(["--area", "11"])
    with pytest.raises(SystemExit):
        gf.main(["--area", "01,09", "--dest", "x"])


# ---------------------------------------------------------------- chubu: rolling window + yearly zips

SYNTHETIC_ZIP = b"PK\x03\x04SYNTHETIC not a real archive"


@pytest.mark.parametrize("month,n,expected", [
    ((2026, 12), 1, (2026, 11)), ((2027, 1), 1, (2026, 12)), ((2026, 12), 0, (2026, 12)),
    ((2026, 3), 15, (2024, 12))])
def test_months_before(month, n, expected):
    assert gf.months_before(month, n) == expected


def test_looks_like_zip():
    assert gf.looks_like_zip(SYNTHETIC_ZIP)
    assert not gf.looks_like_zip(SYNTHETIC_CSV)
    assert not gf.looks_like_zip(b"<!DOCTYPE html>")


def test_archive_url_only_for_areas_with_archives():
    assert gf.archive_url(2025, "04") == (
        "https://powergrid.chuden.co.jp/denki_yoho_content_data/eria_jukyu_2025.zip")
    with pytest.raises(ValueError):
        gf.archive_name(2025, "09")


def test_chubu_monthly_fetch_only_asks_for_the_newest_two_months(tmp_path):
    nov, dec = gf.file_url(2026, 11, "04"), gf.file_url(2026, 12, "04")
    s = FakeSession({nov: FakeResponse(200, SYNTHETIC_CSV), dec: FakeResponse(200, SYNTHETIC_CSV)})
    res = gf.fetch_area(s, tmp_path, area="04", end=(2026, 12), pause=0)
    assert [r.name for r in res] == ["eria_jukyu_202611_04.csv", "eria_jukyu_202612_04.csv"]
    assert [r.status for r in res] == ["new", "new"]
    assert gf.exit_code(res, (2026, 12), "04") == 0  # the 31 older months aren't "missing" any more


def zip_with(*months: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for m in months:
            z.writestr(f"eria_jukyu_{m}_04.csv", SYNTHETIC_CSV)
    return out.getvalue()


@pytest.mark.parametrize("held,status,code", [
    (("202610", "202611"), "archived", 0),   # what happened on 20 december 2026
    (("202610",), "missing", 1)])            # in neither place: a real gap
def test_a_month_that_left_the_folder_is_fine_only_if_a_zip_has_it(tmp_path, monkeypatch, capsys, held, status, code):
    monkeypatch.setitem(gf.AREAS, "04", replace(gf.AREAS["04"], archive_first_year=2026))
    routes = {gf.file_url(2026, 12, "04"): FakeResponse(200, SYNTHETIC_CSV),
              gf.archive_url(2026, "04"): FakeResponse(200, zip_with(*held))}
    args = argparse.Namespace(probe=False, start=None, dest=str(tmp_path), pause=0)
    assert gf._run_area(FakeSession(routes), "04", args, (2026, 12)) == code
    out = capsys.readouterr().out
    assert re.search(rf"{status}\s+eria_jukyu_202611_04\.csv", out)
    assert not (tmp_path / "eria_jukyu_202611_04.csv").exists()


def test_a_damaged_zip_proves_nothing(tmp_path):
    (tmp_path / "eria_jukyu_2026.zip").write_bytes(SYNTHETIC_ZIP)
    gone = [gf.Result("eria_jukyu_202611_04.csv", "u", "missing")]
    assert gf.mark_archived(gone, tmp_path) == gone


def test_the_real_zip_holds_the_month_that_left():
    folder = gf.GRID_SOURCES.parent / "raw" / "04"
    (r,) = gf.mark_archived([gf.Result("eria_jukyu_202611_04.csv", "u", "missing")], folder)
    assert r.status == "archived"


def test_window_does_not_affect_other_areas(tmp_path):
    res = gf.fetch_area(FakeSession({}), tmp_path, area="09", start=(2026, 9), end=(2026, 12), pause=0)
    assert len(res) == 4


def test_fetch_archives_keeps_zips_as_downloaded(tmp_path):
    urls = {y: gf.archive_url(y, "04") for y in (2023, 2024, 2025, 2026)}
    routes = {u: FakeResponse(200, SYNTHETIC_ZIP + str(y).encode()) for y, u in urls.items()}
    res = gf.fetch_archives(FakeSession(routes), tmp_path, "04", end_year=2026, pause=0)
    assert [r.status for r in res] == ["new"] * 4
    assert (tmp_path / "eria_jukyu_2025.zip").read_bytes() == SYNTHETIC_ZIP + b"2025"
    again = gf.fetch_archives(FakeSession(routes), tmp_path, "04", end_year=2026, pause=0)
    assert [r.status for r in again] == ["unchanged"] * 4
    assert gf.archives_exit_code(res) == 0


def test_fetch_archives_rejects_html_and_flags_gaps(tmp_path):
    u23, u24 = gf.archive_url(2023, "04"), gf.archive_url(2024, "04")
    routes = {u23: FakeResponse(200, b"<html>moved</html>"), u24: FakeResponse(200, SYNTHETIC_ZIP)}
    res = gf.fetch_archives(FakeSession(routes), tmp_path, "04", end_year=2025, pause=0)
    assert [r.status for r in res] == ["error", "new", "missing"]
    assert "zip" in res[0].error
    assert gf.archives_exit_code(res) == 1
    assert gf.archives_exit_code(res[1:]) == 0  # only the newest year missing is fine (january)
    assert gf.fetch_archives(FakeSession({}), tmp_path, "09", end_year=2026) == []


def test_fetch_archives_stops_asking_once_refused(tmp_path):
    # SYNTHETIC: the first yearly zip is refused, the rest aren't requested
    first = gf.AREAS["04"].archive_first_year
    session = FakeSession({gf.archive_url(first, "04"): FakeResponse(403)})
    res = gf.fetch_archives(session, tmp_path, "04", end_year=first + 2, pause=0)
    assert [r.status for r in res] == ["error"] * 3
    assert len(session.calls) == 1


# ---------------------------------------------------------------- outages (HQ motion 31)

def test_tohoku_outage_is_recorded_with_the_operator_notices():
    o = _sources()["areas"]["02"]["outage"]
    assert o["status"] == "ongoing" and o["since"] == "2026-12-18"
    assert o["kind"] == "source outage, operator notice"
    assert all(u.startswith("https://nw.tohoku-epco.co.jp/information/") for u in o["notices"])
    assert (gf.Path(__file__).resolve().parents[1] / o["log"]).exists()


def test_known_outage_labels_only_ongoing_outages(tmp_path):
    line = gf.known_outage("02")
    assert line.startswith("known outage since 2026-12-18 (source outage, operator notice)")
    assert "1249426_2390" in line and "same urls asked again every run" in line
    assert gf.known_outage("09") is None
    p = tmp_path / "sources.json"
    p.write_text(json.dumps({"areas": {"02": {"outage": {"status": "over", "since": "x", "kind": "y"}}}}))
    assert gf.known_outage("02", p) is None
    assert gf.known_outage("02", tmp_path / "nope.json") is None


def test_an_outage_does_not_stop_the_retry():
    # the area stays in the daily fetch: still verified, still at the same url
    assert gf.AREAS["02"].status == "verified"
    assert gf.AREAS["02"].base_url.startswith("https://setsuden.nw.tohoku-epco.co.jp/")


# ---------------------------------------------------------------- v2: one client for every area

def test_fetch_area_defaults_to_this_month_for_an_area_with_a_window(tmp_path, monkeypatch):
    # crashed before v2: the window was applied before `end` got its default
    monkeypatch.setattr(gf, "current_month", lambda: (2026, 12))
    res = gf.fetch_area(FakeSession({}), tmp_path, area="04")
    assert [r.name for r in res] == ["eria_jukyu_202611_04.csv", "eria_jukyu_202612_04.csv"]


def test_a_hiccup_no_longer_fails_the_run(tmp_path):
    u3, u4 = gf.file_url(2024, 3), gf.file_url(2024, 4)

    class Flaky(FakeSession):
        def get(self, url, timeout=None, headers=None):
            first = url not in [u for u, _ in self.calls]
            answer = super().get(url, timeout, headers)
            return FakeResponse(503) if first and url == u4 else answer
    s = Flaky({u3: FakeResponse(200, SYNTHETIC_CSV), u4: FakeResponse(200, SYNTHETIC_CSV)})
    res = gf.fetch_area(s, tmp_path, start=(2024, 3), end=(2024, 4))
    assert [r.status for r in res] == ["new", "new"] and gf.exit_code(res, (2024, 4)) == 0
    assert [u for u, _ in s.calls] == [u3, u4, u4]


def test_a_dead_server_is_still_asked_for_every_file(tmp_path):
    # Tohoku's outage: every month is asked for on every run, and the run stays red
    months = gf.month_range((2024, 2), (2026, 12))
    s = FakeSession({gf.file_url(y, m, "02"): ConnectionError("NameResolutionError") for y, m in months})
    res = gf.fetch_area(s, tmp_path, area="02", end=(2026, 12))
    assert {u for u, _ in s.calls} == set(s.routes) and len(s.calls) <= len(months) + 4
    assert all(r.status == "error" and "NameResolutionError" in r.error for r in res)
    assert gf.exit_code(res, (2026, 12), "02") == 1


def test_killed_between_file_and_manifest_the_next_run_catches_up(tmp_path):
    # the raw file is written, then the run dies before manifest.json is: the
    # next run lists the file with its real checksum although nothing changed
    url = gf.file_url(2024, 4)
    s = FakeSession({url: FakeResponse(200, SYNTHETIC_CSV)})
    gf.fetch_area(s, tmp_path, start=(2024, 4), end=(2024, 4))          # and no update_manifest
    again = gf.fetch_area(s, tmp_path, start=(2024, 4), end=(2024, 4))
    assert [r.status for r in again] == ["unchanged"]
    assert gf.update_manifest(tmp_path / "manifest.json", again, "09") == "new"
    listed = json.loads((tmp_path / "manifest.json").read_text())["files"][gf.file_name(2024, 4)]
    assert listed["sha256"] == gf.sha256(SYNTHETIC_CSV)
