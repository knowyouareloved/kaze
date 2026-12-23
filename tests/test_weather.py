"""Tests for day 15, observed weather (kaze.weather). No network: a fake
session returns canned responses.

Everything built by `make_observed` is SYNTHETIC: made-up hourly weather in
the shape of an Open-Meteo archive response (compact JSON, JST times,
`hourly_units`, the grid cell's latitude/longitude/elevation). The year 2099
and the "_SYNTHETIC" key say so. The point list tests read the real
data/weather/sources.json."""
from __future__ import annotations

import calendar
import datetime as dt
import json
import math
from pathlib import Path

import pandas as pd
import pytest
from test_grid_fetch import FakeResponse, FakeSession

from kaze.weather import __main__ as cli
from kaze.weather import fetch as wf
from kaze.weather import parse as wpp
from kaze.weather import points as wp
from kaze.weather import report as wr

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "weather" / "SYNTHETIC_observed_2099-02.json"
CFG = wp.load_config()
UNITS = {"time": "iso8601", **CFG["units"]}


def synthetic_hour(hour: int, day: int = 1) -> dict[str, float]:
    """SYNTHETIC weather for one hour label (JST). Radiation is a bump that
    is zero from 19:00 to 6:00; diffuse is a third of global."""
    ghi = round(max(0.0, 600 * math.sin(math.pi * (hour - 6) / 13)), 1) if 7 <= hour <= 18 else 0.0
    return {"shortwave_radiation": ghi,
            "direct_normal_irradiance": round(ghi * 1.1, 1),
            "diffuse_radiation": round(ghi / 3, 1),
            "temperature_2m": round(5 + 4 * math.sin(math.pi * (hour - 9) / 12), 1),
            "cloud_cover": (day * 7 + hour) % 101}


def make_observed(year: int = 2099, month: int = 2, *, lat: float = 35.7, lon: float = 139.75,
                  tweak=None, units=None, offset: int = 32400, drop_hour: int | None = None,
                  generationtime: float = 1.5) -> bytes:
    """A SYNTHETIC Open-Meteo archive response for one month.
    `tweak(hourly, i)` may edit the value lists in place."""
    days = calendar.monthrange(year, month)[1]
    times, cols = [], {v: [] for v in CFG["hourly"]}
    for d in range(1, days + 1):
        for h in range(24):
            if drop_hour is not None and len(times) == drop_hour:
                drop_hour = None
                continue
            times.append(f"{year:04d}-{month:02d}-{d:02d}T{h:02d}:00")
            for k, v in synthetic_hour(h, d).items():
                cols[k].append(v)
    hourly = {"time": times, **cols}
    if tweak:
        tweak(hourly)
    raw = {"_SYNTHETIC": "test data, not real weather", "latitude": lat, "longitude": lon,
           "generationtime_ms": generationtime, "utc_offset_seconds": offset, "timezone": "Asia/Tokyo",
           "timezone_abbreviation": "GMT+9", "elevation": 40.0,
           "hourly_units": units or UNITS, "hourly": hourly}
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()


POINT = wp.Point("tokyo", "Tokyo", 35.69, 139.69, "03")
OTHER = wp.Point("chiba", "Chiba", 35.61, 140.12, "03")


# ---------------------------------------------------------------- points

def test_point_list_is_valid_and_covers_every_grid_area():
    pts = wp.load_points()
    assert len(pts) == 46
    per_area = {a: sum(p.area == a for p in pts) for a in wp.GRID_AREAS}
    assert per_area == {"01": 1, "02": 7, "03": 8, "04": 5, "05": 3, "06": 6, "07": 5, "08": 4, "09": 7}
    assert len({p.id for p in pts}) == 46
    assert wp.load_points(area="05") == [p for p in pts if p.area == "05"]


def test_sources_json_names_the_source_licence_and_credit():
    raw = json.loads(wp.SOURCES.read_text(encoding="utf-8"))
    obs = raw["observed"]
    assert obs["endpoint"] == "https://archive-api.open-meteo.com/v1/archive"
    assert "CC BY 4.0" in obs["licence"] and "Open-Meteo.com" in obs["credit"]
    assert obs["model"] == "era5"
    assert obs["hourly"] == list(wpp.COLUMNS)
    assert set(obs["units"]) == set(wpp.COLUMNS)
    assert raw["points"]["rule"] and raw["points"]["coordinates"] and raw["points"]["limits"]


@pytest.mark.parametrize("bad,msg", [
    ([POINT, POINT], "twice"),
    ([wp.Point("x", "X", 51.5, -0.1, "03")], "not in Japan"),
    ([wp.Point("x", "X", 35.0, 135.0, "11")], "unknown area"),
    ([wp.Point("Bad Id", "X", 35.0, 135.0, "03")], "lowercase"),
])
def test_check_rejects_bad_point_lists(bad, msg):
    with pytest.raises(wp.PointError, match=msg):
        wp.check(bad, areas=["03"])


def test_check_wants_a_point_in_every_area():
    with pytest.raises(wp.PointError, match="no weather point"):
        wp.check([POINT], areas=["03", "09"])


def test_from_dict_names_the_missing_key():
    with pytest.raises(wp.PointError, match="'lat'"):
        wp.from_dict({"id": "x", "name": "X", "lon": 1, "area": "03"})


# ---------------------------------------------------------------- months & urls

@pytest.mark.parametrize("today,expected", [
    (dt.date(2026, 12, 21), (2026, 11)),
    (dt.date(2026, 12, 6), (2026, 10)),   # november isn't 6 days old yet
    (dt.date(2026, 12, 7), (2026, 11)),
    (dt.date(2027, 1, 3), (2026, 11)),
    (dt.date(2027, 1, 7), (2026, 12)),
])
def test_last_closed_month(today, expected):
    assert wf.last_closed_month(today, 6) == expected


def test_today_jst_needs_an_aware_time():
    assert wf.today_jst(dt.datetime(2026, 12, 20, 16, 0, tzinfo=dt.timezone.utc)) == dt.date(2026, 12, 21)
    with pytest.raises(ValueError):
        wf.today_jst(dt.datetime(2026, 12, 20))


def test_url_asks_for_one_month_of_era5_in_jst():
    u = wf.url(POINT, 2024, 2, CFG)
    assert u.startswith("https://archive-api.open-meteo.com/v1/archive?")
    assert "latitude=35.69&longitude=139.69" in u
    assert "start_date=2024-02-01&end_date=2024-02-29" in u  # leap year
    assert "hourly=shortwave_radiation,direct_normal_irradiance,diffuse_radiation,temperature_2m,cloud_cover" in u
    assert "models=era5" in u and "timezone=Asia%2FTokyo" in u
    assert "end_date=2026-12-31" in wf.url(POINT, 2026, 12, CFG)


# ---------------------------------------------------------------- parsing

def test_fixture_is_what_make_observed_writes():
    assert FIXTURE.read_bytes() == make_observed()


def test_parse_fixture():
    df = wpp.parse_bytes(FIXTURE.read_bytes(), "03", "tokyo", "03/tokyo/2099-02.json")
    assert list(df.columns) == wpp.OBS_COLUMNS
    assert len(df) == 28 * 24
    assert str(df["time"].dt.tz) == "Asia/Tokyo"
    assert df["time"].iloc[0] == pd.Timestamp("2099-02-01 00:00", tz="Asia/Tokyo")
    assert df["time"].iloc[-1] == pd.Timestamp("2099-02-28 23:00", tz="Asia/Tokyo")
    noon = df[df["time"] == pd.Timestamp("2099-02-01 12:00", tz="Asia/Tokyo")].iloc[0]
    assert noon["ghi_wm2"] == synthetic_hour(12)["shortwave_radiation"]
    assert noon["dhi_wm2"] == synthetic_hour(12)["diffuse_radiation"]
    assert df.attrs["grid"] == (35.7, 139.75, 40.0)
    assert (df["area"] == "03").all() and (df["point"] == "tokyo").all()


def test_parse_accepts_model_suffixed_keys():
    def suffix(h):
        for v in CFG["hourly"]:
            h[f"{v}_era5"] = h.pop(v)
    units = {**{f"{k}_era5": v for k, v in CFG["units"].items()}, "time": "iso8601"}
    a = wpp.parse_bytes(make_observed(tweak=suffix, units=units), "03", "tokyo")
    pd.testing.assert_frame_equal(a, wpp.parse_bytes(make_observed(), "03", "tokyo"))


def test_unit_w_m2_written_either_way():
    units = {**UNITS, "shortwave_radiation": "W/m2"}
    assert len(wpp.parse_bytes(make_observed(units=units), "03", "tokyo")) == 672


@pytest.mark.parametrize("kw,msg", [
    (dict(units={**UNITS, "temperature_2m": "°F"}), "temperature_2m is in"),
    (dict(offset=0), "utc_offset_seconds"),
    (dict(tweak=lambda h: h.pop("cloud_cover")), "no hourly 'cloud_cover'"),
    (dict(tweak=lambda h: h["shortwave_radiation"].pop()), "values for"),
])
def test_parse_refuses_what_kaze_didnt_ask_for(kw, msg):
    with pytest.raises(wpp.ParseError, match=msg):
        wpp.parse_bytes(make_observed(**kw), "03", "tokyo")


def test_parse_reports_open_meteo_errors_and_non_json():
    with pytest.raises(wpp.ParseError, match="Open-Meteo error: Parameter 'models' is invalid"):
        wpp.load_json(b'{"error":true,"reason":"Parameter \'models\' is invalid"}')
    with pytest.raises(wpp.ParseError, match="not JSON"):
        wpp.load_json(b"<html>busy</html>")


# ---------------------------------------------------------------- checks

def test_fixture_passes_the_checks():
    rep = wpp.check_month(FIXTURE.read_bytes(), 2099, 2, "03", "tokyo")
    assert rep.ok and not rep.warnings, rep.text()
    assert rep.rows == 672 and rep.grid == (35.7, 139.75, 40.0)


def test_check_finds_a_missing_hour_and_the_wrong_month():
    rep = wpp.check_month(make_observed(drop_hour=30), 2099, 2)
    assert not rep.ok and "1 missing (e.g. 2099-02-02 06:00:00+09:00)" in rep.errors[0]
    rep = wpp.check_month(make_observed(), 2099, 3)
    assert not rep.ok and "not the hours of 2099-03" in rep.errors[0]


def test_check_finds_nulls_and_impossible_values():
    def bad(h):
        h["temperature_2m"][5] = None
        h["shortwave_radiation"][12] = 1500.0
        h["cloud_cover"][13] = -1
    rep = wpp.check_month(make_observed(tweak=bad), 2099, 2)
    text = " | ".join(rep.errors)
    assert "1 null temp_c" in text
    assert "1 ghi_wm2 value(s) outside 0…1412" in text
    assert "1 cloud_pct value(s) outside 0…100" in text


def test_check_warns_about_sunshine_at_night_and_diffuse_above_global():
    def odd(h):
        h["shortwave_radiation"][2] = 50.0       # 2099-02-01 02:00
        h["diffuse_radiation"][12] = 9999 / 10   # above global at noon
    rep = wpp.check_month(make_observed(tweak=odd), 2099, 2)
    assert rep.ok
    assert any("sunshine between 0:00 and 3:00" in w for w in rep.warnings)
    assert any("diffuse > global" in w for w in rep.warnings)


def test_check_turns_a_parse_error_into_an_error():
    rep = wpp.check_month(b"not json", 2099, 2)
    assert not rep.ok and "not JSON" in rep.errors[0]


def test_month_paths():
    p = wpp.month_path("03", "tokyo", 2099, 2, Path("/r"))
    assert p == Path("/r/03/tokyo/2099-02.json")
    assert wpp.month_of(p) == (2099, 2)
    with pytest.raises(wpp.ParseError):
        wpp.month_of(Path("x/notes.json"))


# ---------------------------------------------------------------- planning

CFG_SMALL = {**CFG, "first_month": "2099-01", "delay_days": 6, "recheck_after_days": 100}
TODAY = dt.date(2099, 3, 20)  # closed: 2099-01, 2099-02


def write_month(raw: Path, point: wp.Point, y: int, m: int, data: bytes | None = None) -> Path:
    p = wpp.month_path(point.area, point.id, y, m, raw)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data or make_observed(y, m))
    return p


def test_plan_newest_month_first_for_every_point(tmp_path):
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})
    assert [t.key for t in tasks] == ["03/tokyo/2099-02.json", "03/chiba/2099-02.json",
                                      "03/tokyo/2099-01.json", "03/chiba/2099-01.json"]
    assert {t.reason for t in tasks} == {"new"}


def test_plan_skips_files_on_disk_and_retries_failed_ones(tmp_path):
    write_month(tmp_path, POINT, 2099, 2)
    write_month(tmp_path, POINT, 2099, 1)
    manifest = {"03/tokyo/2099-01.json": {"ok": False, "checked_at": "2099-03-10T00:00:00+09:00"}}
    tasks = wf.plan([POINT], CFG_SMALL, TODAY, tmp_path, manifest=manifest)
    assert [(t.key, t.reason) for t in tasks] == [("03/tokyo/2099-01.json", "failed")]


def test_plan_rechecks_each_month_once_after_100_days(tmp_path):
    write_month(tmp_path, POINT, 2099, 1)
    write_month(tmp_path, POINT, 2099, 2)
    early = {"fetched_at": "2099-02-07T12:00:00+09:00", "ok": True}
    manifest = {"03/tokyo/2099-01.json": early, "03/tokyo/2099-02.json": {**early, "fetched_at": "2099-03-07"}}
    # 2099-01 ends 2099-02-01: due again from 2099-05-12, 2099-02 from 2099-06-09
    def rechecks(day):
        return [t.key for t in wf.plan([POINT], CFG_SMALL, day, tmp_path, manifest=manifest)
                if t.reason == "recheck"]
    assert rechecks(dt.date(2099, 5, 11)) == []
    assert rechecks(dt.date(2099, 5, 12)) == ["03/tokyo/2099-01.json"]
    manifest["03/tokyo/2099-01.json"]["fetched_at"] = "2099-05-12T13:00:00+09:00"
    assert rechecks(dt.date(2099, 5, 30)) == []
    assert rechecks(dt.date(2099, 6, 9)) == ["03/tokyo/2099-02.json"]


def test_plan_puts_rechecks_after_new_months(tmp_path):
    write_month(tmp_path, POINT, 2099, 1)
    manifest = {"03/tokyo/2099-01.json": {"fetched_at": "2099-02-07", "ok": True}}
    cfg = {**CFG_SMALL, "recheck_after_days": 10}
    tasks = wf.plan([POINT], cfg, TODAY, tmp_path, manifest=manifest)
    assert [(t.key, t.reason) for t in tasks] == [("03/tokyo/2099-02.json", "new"),
                                                  ("03/tokyo/2099-01.json", "recheck")]


# ---------------------------------------------------------------- fetching

NOW = dt.datetime(2099, 3, 20, 13, 0, tzinfo=wf.JST)


def routes_for(tasks, data_for):
    return {wf.url(t.point, t.year, t.month, CFG_SMALL): data_for(t) for t in tasks}


def test_run_writes_new_months_and_the_manifest(tmp_path):
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})
    session = FakeSession(routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month))))
    results = wf.run(session, tasks, CFG_SMALL, budget=10, raw=tmp_path, pause=0, now=NOW)
    assert wf.summarize(results) == {"new": 4} and wf.exit_code(results) == 0
    assert all(h["User-Agent"].startswith("kaze/") for _, h in session.calls)
    p = wpp.month_path("03", "chiba", 2099, 1, tmp_path)
    assert p.read_bytes() == make_observed(2099, 1)  # byte for byte
    m = wf.read_manifest(tmp_path)
    assert m["03/chiba/2099-01.json"]["ok"] is True
    assert m["03/chiba/2099-01.json"]["grid"] == [35.7, 139.75, 40.0]
    assert m["03/chiba/2099-01.json"]["fetched_at"] == "2099-03-20T13:00:00+09:00"
    # one line per file in the manifest
    assert len((tmp_path / "manifest.json").read_text().splitlines()) == 4 + 2
    assert wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path) == []


def test_run_respects_the_budget(tmp_path):
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})
    session = FakeSession(routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month))))
    results = wf.run(session, tasks, CFG_SMALL, budget=3, raw=tmp_path, pause=0, now=NOW)
    assert len(results) == 3 and len(session.calls) == 3


def test_a_new_generationtime_alone_doesnt_rewrite_the_file(tmp_path):
    t = wf.Task(POINT, 2099, 2, "recheck")
    path = write_month(tmp_path, POINT, 2099, 2, make_observed(generationtime=1.5))
    session = FakeSession(routes_for([t], lambda t: FakeResponse(200, make_observed(generationtime=9.9))))
    (r,) = wf.run(session, [t], CFG_SMALL, 1, tmp_path, pause=0, now=NOW)
    assert r.status == "unchanged"
    assert path.read_bytes() == make_observed(generationtime=1.5)


def test_changed_weather_is_written(tmp_path):
    t = wf.Task(POINT, 2099, 2, "recheck")
    write_month(tmp_path, POINT, 2099, 2)

    def warmer(h):
        h["temperature_2m"][0] += 0.1
    new = make_observed(tweak=warmer)
    (r,) = wf.run(FakeSession(routes_for([t], lambda t: FakeResponse(200, new))), [t], CFG_SMALL, 1,
                  tmp_path, pause=0, now=NOW)
    assert r.status == "changed"
    assert wpp.month_path("03", "tokyo", 2099, 2, tmp_path).read_bytes() == new


def test_a_response_that_fails_the_checks_is_not_written(tmp_path):
    t = wf.Task(POINT, 2099, 2, "new")
    session = FakeSession(routes_for([t], lambda t: FakeResponse(200, make_observed(drop_hour=5))))
    (r,) = wf.run(session, [t], CFG_SMALL, 1, tmp_path, pause=0, now=NOW)
    assert r.status == "error" and "missing" in r.error
    assert not wpp.month_path("03", "tokyo", 2099, 2, tmp_path).exists()


def test_open_meteo_400_reason_is_kept_and_the_run_goes_on(tmp_path):
    tasks = wf.plan([POINT], CFG_SMALL, TODAY, tmp_path, manifest={})
    routes = routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month)))
    routes[wf.url(POINT, 2099, 2, CFG_SMALL)] = FakeResponse(400, b'{"error":true,"reason":"bad model"}')
    results = wf.run(FakeSession(routes), tasks, CFG_SMALL, 10, tmp_path, pause=0, now=NOW)
    assert [(r.status, r.error) for r in results] == [("error", "HTTP 400: bad model"), ("new", None)]
    assert wf.exit_code(results) == 1


@pytest.mark.parametrize("status", [403, 429])
def test_a_refusal_stops_the_run(tmp_path, status):
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})
    routes = routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month)))
    routes[wf.url(OTHER, 2099, 2, CFG_SMALL)] = FakeResponse(status, b"")
    session = FakeSession(routes)
    results = wf.run(session, tasks, CFG_SMALL, 10, tmp_path, pause=0, now=NOW)
    assert [r.status for r in results] == ["new", "error", "not asked", "not asked"]
    assert len(session.calls) == 2
    assert wf.exit_code(results) == 1


def test_network_errors_are_results_not_crashes(tmp_path):
    t = wf.Task(POINT, 2099, 2, "new")
    session = FakeSession(routes_for([t], lambda t: ConnectionError("no route")))
    (r,) = wf.run(session, [t], CFG_SMALL, 1, tmp_path, pause=0, now=NOW)
    assert r.status == "error" and "ConnectionError" in r.error


def test_weather_hash_ignores_generationtime_only():
    a = wpp.load_json(make_observed(generationtime=1.0))
    b = wpp.load_json(make_observed(generationtime=2.0))
    assert wf.weather_hash(a) == wf.weather_hash(b)
    b["elevation"] = 41.0
    assert wf.weather_hash(a) != wf.weather_hash(b)


# ---------------------------------------------------------------- loading & report

def test_load_observed_reads_every_month(tmp_path):
    for p in (POINT, OTHER):
        for m in (1, 2):
            write_month(tmp_path, p, 2099, m)
    df = wpp.load_observed(raw=tmp_path, config=CFG_SMALL)
    assert len(df) == 2 * (31 + 28) * 24
    assert sorted(df["point"].unique()) == ["chiba", "tokyo"]
    one = wpp.load_observed(point="tokyo", start="2099-02-01", end="2099-02-02", raw=tmp_path)
    assert len(one) == 24 and one["time"].min() == pd.Timestamp("2099-02-01", tz="Asia/Tokyo")
    assert wpp.load_observed(area="09", raw=tmp_path).empty


def test_load_observed_strict_raises_on_a_failing_month(tmp_path):
    write_month(tmp_path, POINT, 2099, 1)
    write_month(tmp_path, POINT, 2099, 2, make_observed(drop_hour=0))
    with pytest.raises(wpp.ParseError, match="missing"):
        wpp.load_observed(raw=tmp_path)
    assert len(wpp.load_observed(raw=tmp_path, strict=False)) == 31 * 24


def test_report_counts_what_is_on_disk(tmp_path):
    write_month(tmp_path, POINT, 2099, 1)
    write_month(tmp_path, POINT, 2099, 2, make_observed(drop_hour=0))
    text = wr.build(TODAY, raw=tmp_path, points=[POINT, OTHER], cfg=CFG_SMALL, budget=400)
    assert "point-months on disk: **2 of 4** (50.0%), 1 passing" in text
    # the failing file isn't in a manifest (written by hand here), so only
    # chiba's two months are planned; a failed *fetch* is retried (see plan tests)
    assert "still to fetch: 2 point-months (about 1 more runs at 400 a run)" in text
    assert "| 03 Tokyo | 2 | 2 | 4 | 1 | 2099-01 | 2099-02 |" in text
    assert "| tokyo () | 03 | 35.69, 139.69 | 35.700, 139.750, 40 m | 2 |" in text
    assert "**1 file(s) fail**" in text and "`03/tokyo/2099-02.json`" in text
    assert "Weather data by [Open-Meteo.com]" in text


def test_report_with_no_files_yet(tmp_path):
    text = wr.build(TODAY, raw=tmp_path, points=[POINT], cfg=CFG_SMALL)
    assert "no files yet" in text and "not fetched yet" in text


def test_cli_plan_and_report_need_no_network(tmp_path, capsys):
    out = tmp_path / "WEATHER.md"
    assert cli.main(["--plan", "--area", "01", "--raw", str(tmp_path), "--report", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "point-month(s) due" in printed and "first: 01/hokkaido/" in printed
    assert out.read_text().startswith("# weather: observed")


# ---------------------------------------------------------------- v2: interrupted runs

def test_an_interrupted_run_keeps_the_manifest_of_what_it_wrote(tmp_path):
    """Before v2 the manifest was only written at the very end, so cancelling a
    run left files without an entry, and `plan` never re-checks those."""
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})
    routes = routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month)))

    class Cancelled(FakeSession):
        def get(self, url, timeout=None, headers=None):
            if len(self.calls) == 3:
                raise KeyboardInterrupt
            return super().get(url, timeout, headers)
    with pytest.raises(KeyboardInterrupt):
        wf.run(Cancelled(routes), tasks, CFG_SMALL, 10, tmp_path, pause=0, now=NOW)
    on_disk = {p.relative_to(tmp_path).as_posix() for p in wpp.files(tmp_path)}
    assert len(on_disk) == 3 and set(wf.read_manifest(tmp_path)) == on_disk
    results = wf.run(FakeSession(routes), wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path), CFG_SMALL, 10,
                     tmp_path, pause=0, now=NOW)
    assert wf.summarize(results) == {"new": 1}


def test_the_manifest_is_saved_along_the_way(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "CHECKPOINT", 2)
    saved = []
    real = wf.write_manifest
    monkeypatch.setattr(wf, "write_manifest", lambda m, raw: (saved.append(len(m)), real(m, raw)))
    tasks = wf.plan([POINT, OTHER], CFG_SMALL, TODAY, tmp_path, manifest={})[:3]
    session = FakeSession(routes_for(tasks, lambda t: FakeResponse(200, make_observed(t.year, t.month))))
    wf.run(session, tasks, CFG_SMALL, 10, tmp_path, pause=0, now=NOW)
    assert saved == [2, 3]
