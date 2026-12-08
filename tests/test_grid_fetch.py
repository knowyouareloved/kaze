"""Tests for kaze.grid.fetch. No network: a fake session returns canned
responses. The CSV bytes below are SYNTHETIC placeholders, not real grid data."""
import datetime as dt
import json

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
        gf.file_name(2024, 3, area="03")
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


def test_sources_json_matches_code():
    sources = json.loads((gf.Path(__file__).resolve().parent.parent
                          / "data" / "grid" / "sources.json").read_text(encoding="utf-8"))
    kyushu = sources["areas"]["09"]
    assert kyushu["file_url"].replace("eria_jukyu_YYYYMM_09.csv", "") == gf.BASE_URLS["09"]
    assert gf.parse_month(kyushu["first_month"]) == gf.FIRST_MONTH["09"]
    assert kyushu["credit"]
