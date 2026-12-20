"""Tests for kaze.data (day 08): the Parquet store, its incremental rebuild,
`load()` and the ledger as one DuckDB query.

Every raw file built here is SYNTHETIC (`make_csv` from test_grid_parse: the
year 2099 says so). The last tests build a store from the real files committed
under data/grid/raw/ into a temporary folder (no network)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
from test_grid_parse import make_csv

from kaze import data
from kaze.data import sql as dsql
from kaze.data import store as ds
from kaze.grid import curtailment as gc
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "grid" / "raw"


def write_raw(raw: Path, area: str, year: int, month: int, body: bytes, manifest: bool = True) -> Path:
    """Write a raw monthly file and (like kaze.grid.fetch) list it in the area's manifest."""
    folder = raw / area
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"eria_jukyu_{year}{month:02d}_{area}.csv"
    path.write_bytes(body)
    mpath = folder / "manifest.json"
    m = json.loads(mpath.read_text()) if mpath.exists() else {"area": area, "files": {}}
    if manifest:
        m["files"][path.name] = {"url": "https://example.invalid/SYNTHETIC", "bytes": len(body),
                                 "sha256": hashlib.sha256(body).hexdigest()}
    mpath.write_text(json.dumps(m, indent=2))
    return path


@pytest.fixture
def raw(tmp_path):
    r = tmp_path / "raw"
    write_raw(r, "09", 2099, 1, make_csv(days=2, month=1))
    write_raw(r, "09", 2099, 2, make_csv(days=3, month=2, final=False))
    return r


def part(raw: Path, area: str, year: int, month: int) -> Path:
    return ds.store_for(raw) / ds.partition_key(area, year, month) / ds.PART


def stamp(p: Path) -> tuple:
    st = p.stat()
    return st.st_mtime_ns, st.st_ino, p.read_bytes()


# ---------------------------------------------------------------- layout

def test_build_writes_one_hive_partition_per_raw_month(raw):
    res = ds.build(raw)
    assert sorted(res.written) == ["area=09/year=2099/month=01", "area=09/year=2099/month=02"]
    assert res.unchanged == [] and res.errors == {}
    assert part(raw, "09", 2099, 1).exists() and part(raw, "09", 2099, 2).exists()
    state = ds.load_state(ds.store_for(raw))
    p1 = state["partitions"]["area=09/year=2099/month=01"]
    assert p1["rows"] == 96 and p1["final"] is True and p1["source_file"] == "eria_jukyu_209901_09.csv"
    assert p1["sha256"] == hashlib.sha256((raw / "09" / p1["source_file"]).read_bytes()).hexdigest()
    assert state["partitions"]["area=09/year=2099/month=02"]["final"] is False


def test_store_lives_next_to_raw(tmp_path):
    assert ds.store_for(tmp_path / "grid" / "raw") == tmp_path / "grid" / "store"


def test_partition_file_has_no_partition_columns_and_jst_wall_clock(raw):
    ds.build(raw)
    import pyarrow.parquet as pq
    # ParquetFile reads only the file: pq.read_table() may add the hive keys it
    # sees in the folder names (area=09/...) as columns, depending on the pyarrow version
    t = pq.ParquetFile(part(raw, "09", 2099, 1)).read()
    assert "area" not in t.column_names and "year" not in t.column_names
    assert str(t.schema.field("start").type) == "timestamp[us]"      # no zone: JST wall clock
    assert t.column("start")[0].as_py().isoformat() == "2099-01-01T00:00:00"


# ---------------------------------------------------------------- incremental

def test_unchanged_month_is_not_rewritten(raw):
    ds.build(raw)
    before = {m: stamp(part(raw, "09", 2099, m)) for m in (1, 2)}
    res = ds.build(raw)
    assert res.written == [] and len(res.unchanged) == 2
    assert {m: stamp(part(raw, "09", 2099, m)) for m in (1, 2)} == before


def test_only_the_month_whose_bytes_changed_is_rewritten(raw):
    ds.build(raw)
    jan = stamp(part(raw, "09", 2099, 1))
    feb_rows = ds.load_state(ds.store_for(raw))["partitions"]["area=09/year=2099/month=02"]["rows"]
    write_raw(raw, "09", 2099, 2, make_csv(days=4, month=2, final=False))   # february grew a day
    res = ds.build(raw)
    assert res.written == ["area=09/year=2099/month=02"] and res.unchanged == ["area=09/year=2099/month=01"]
    assert stamp(part(raw, "09", 2099, 1)) == jan
    assert ds.load_state(ds.store_for(raw))["partitions"]["area=09/year=2099/month=02"]["rows"] == feb_rows + 48


def test_the_manifest_is_the_change_signal_and_verify_checks_it(raw):
    ds.build(raw)
    path = raw / "09" / "eria_jukyu_209901_09.csv"
    path.write_bytes(make_csv(days=1, month=1))           # bytes changed, manifest not updated
    assert ds.build(raw).written == []                    # trusts the fetch manifest ...
    res = ds.build(raw, verify=True)                      # ... unless asked to check it
    assert "area=09/year=2099/month=01" in res.errors and "manifest" in res.errors["area=09/year=2099/month=01"]


def test_a_file_the_manifest_does_not_list_is_hashed(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, make_csv(days=2), manifest=False)
    ds.build(raw)
    write_raw(raw, "09", 2099, 1, make_csv(days=1), manifest=False)
    assert ds.build(raw).written == ["area=09/year=2099/month=01"]


def test_parser_change_rewrites_everything(raw, monkeypatch):
    ds.build(raw)
    monkeypatch.setattr(ds, "parser_version", lambda: "a-new-parser")
    res = ds.build(raw)
    assert len(res.written) == 2 and res.unchanged == []


def test_force_rewrites_everything(raw):
    ds.build(raw)
    assert len(ds.build(raw, force=True).written) == 2


def test_missing_partition_file_is_rebuilt(raw):
    ds.build(raw)
    part(raw, "09", 2099, 1).unlink()
    assert ds.build(raw).written == ["area=09/year=2099/month=01"]


def test_raw_file_gone_removes_its_partition(raw):
    ds.build(raw)
    (raw / "09" / "eria_jukyu_209902_09.csv").unlink()
    res = ds.build(raw)
    assert res.removed == ["area=09/year=2099/month=02"]
    assert not (ds.store_for(raw) / "area=09/year=2099/month=02").exists()
    assert len(data.load("09", raw=raw)) == 96


def test_a_file_that_stops_parsing_removes_its_partition_and_is_reported(raw):
    write_raw(raw, "10", 2099, 1, make_csv(days=1))
    ds.build(raw)
    write_raw(raw, "09", 2099, 2, b"not a grid file\r\n")
    res = ds.build(raw)
    assert list(res.errors) == ["area=09/year=2099/month=02"]
    assert res.removed == ["area=09/year=2099/month=02"]
    assert not part(raw, "09", 2099, 2).exists() and part(raw, "09", 2099, 1).exists()
    assert ds.areas(raw)["09"].startswith("parse error: eria_jukyu_209902_09.csv")
    assert ds.areas(raw)["10"] is None
    with pytest.raises(ds.StoreError, match="failed to parse"):
        data.load("09", raw=raw)
    assert len(data.load("09", raw=raw, strict=False)) == 96              # only if you ask for it
    assert len(data.load("10", raw=raw)) == 48                           # other areas unaffected
    assert "error area=09/year=2099/month=02" in res.summary()
    write_raw(raw, "09", 2099, 2, make_csv(days=3, month=2))              # fixed upstream
    res = ds.build(raw)
    assert res.written == ["area=09/year=2099/month=02"] and res.errors == {}


def test_files_that_are_not_monthly_csvs_are_listed_not_read(raw):
    # day 14: yearly zips are read now (tests/test_grid_legacy.py); a file no
    # reader knows is still listed, not dropped silently
    (raw / "09" / "eria_jukyu_2099.pdf").write_bytes(b"%PDF")
    (raw / "09" / "README.md").write_text("x")
    res = ds.build(raw)
    assert res.not_read == ["09/eria_jukyu_2099.pdf"] and len(res.written) == 2
    assert "not read" in res.summary()


def test_area_folder_without_monthly_files_is_skipped(raw):
    (raw / "04").mkdir()
    (raw / "04" / "notes.txt").write_bytes(b"x")
    ds.build(raw)
    assert ds.areas(raw) == {"04": "no monthly csv files", "09": None}
    # a broken yearly zip is not "nothing to read" but an error
    (raw / "04" / "eria_jukyu_2099.zip").write_bytes(b"PK")
    ds.build(raw)
    assert ds.areas(raw)["04"].startswith("parse error: eria_jukyu_2099.zip: can't read the zip")


# ---------------------------------------------------------------- load / query
# The SYNTHETIC months below are only 1–3 days long, so the day 09 data
# contract would (rightly) call the rest of each month missing. Tests about
# the store itself pass check=False; the contract has tests/test_data_contract.py.

def test_load_is_exactly_what_the_parser_returns(raw):
    write_raw(raw, "10", 2099, 1, make_csv(days=2, slots_last_day=30))   # a provisional, unfinished month
    df = data.load(raw=raw, check=False)
    ref = pd.concat([gp.parse_dir(raw / "09"), gp.parse_dir(raw / "10")], ignore_index=True)
    ref = ref.sort_values(["area", "start"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(df, ref)


def test_load_keeps_missing_columns_as_nan(raw):
    df = data.load("09", raw=raw, check=False)
    assert df["thermal_curtailed_mw"].isna().all()            # the 20-column layout doesn't have it


def test_load_filters_by_area_and_time(raw):
    write_raw(raw, "10", 2099, 1, make_csv(days=2))
    assert set(data.load(["10"], raw=raw)["area"]) == {"10"}
    feb = data.load("09", "2099-02-01", "2099-02-02", raw=raw)
    assert len(feb) == 48 and feb["date"].astype(str).unique().tolist() == ["2099-02-01"]
    aware = data.load("09", pd.Timestamp("2099-01-31 15:00", tz="UTC"), raw=raw)   # = 02-01 00:00 JST
    assert aware["start"].min() == pd.Timestamp("2099-02-01 00:00", tz=gp.JST)
    assert data.load("09", "2100-01-01", raw=raw).empty


def test_load_refreshes_the_store_first(raw):
    assert len(data.load("09", raw=raw, check=False)) == 96 + 144
    write_raw(raw, "09", 2099, 3, make_csv(days=1, month=3))
    assert len(data.load("09", raw=raw, check=False)) == 96 + 144 + 48
    write_raw(raw, "09", 2099, 4, make_csv(days=1, month=4))
    assert len(data.load("09", raw=raw, refresh=False, check=False)) == 96 + 144 + 48  # stale on purpose


def test_query_sees_area_as_text_and_partitions_as_columns(raw):
    write_raw(raw, "10", 2099, 1, make_csv(days=1))
    ds.build(raw)
    q = data.query("SELECT area, year, month, count(*) AS n FROM grid GROUP BY ALL ORDER BY ALL",
                   store=ds.store_for(raw))
    assert q.to_dict("records") == [
        {"area": "09", "year": 2099, "month": 1, "n": 96},
        {"area": "09", "year": 2099, "month": 2, "n": 144},
        {"area": "10", "year": 2099, "month": 1, "n": 48},
    ]
    q = data.query("SELECT hour(start) AS h, max(solar_curtailed_mw) AS c FROM grid "
                   "WHERE area = '09' GROUP BY h ORDER BY c DESC LIMIT 1", store=ds.store_for(raw))
    assert q["h"][0] == 12                                    # JST noon (slot 24 = 12:00-12:30)


def test_empty_store_fails_loudly(tmp_path):
    with pytest.raises(ds.StoreError, match="empty"):
        data.connect(tmp_path / "store")


def test_empty_month_file_is_an_empty_partition(tmp_path):
    raw = tmp_path / "raw"
    head = make_csv(days=1).split(b"\r\n")[:2]
    write_raw(raw, "10", 2099, 1, b"\r\n".join(head) + b"\r\n")      # banner + header, no slots yet
    write_raw(raw, "10", 2099, 2, make_csv(days=1, month=2))
    res = ds.build(raw)
    assert res.errors == {} and len(res.written) == 2
    assert len(data.load("10", raw=raw)) == 48


def test_stats_per_area(raw):
    ds.build(raw)
    (a,) = ds.stats(ds.store_for(raw))
    assert a["area"] == "09" and a["partitions"] == 2 and a["rows"] == 240
    assert a["first"] == "2099-01" and a["last"] == "2099-02" and a["parquet_bytes"] > 0


def test_main_builds_and_prints(raw, capsys):
    assert ds.main(["--raw", str(raw)]) == 0
    out = capsys.readouterr().out
    assert "2 written" in out and "area 09: 2 months" in out


# ---------------------------------------------------------------- the ledger as SQL

def ledger_raw(tmp_path) -> Path:
    """SYNTHETIC: two areas, three months across a fiscal-year boundary, with
    big, tiny and no curtailment days."""
    raw = tmp_path / "raw"

    def tiny(row, day, slot):                          # day 2: 5 MW for one slot = 2.5 MWh
        if day == 2:
            row["太陽光出力制御量"] = "5" if slot == 24 else "0"

    def none(row, day, slot):
        row["太陽光出力制御量"] = "0"

    write_raw(raw, "09", 2099, 3, make_csv(days=3, month=3, tweak=tiny))
    write_raw(raw, "09", 2099, 4, make_csv(days=2, month=4))
    write_raw(raw, "10", 2099, 3, make_csv(days=2, month=3, tweak=none))
    write_raw(raw, "10", 2099, 5, make_csv(days=1, month=5, final=False))
    return raw


@pytest.mark.parametrize("grain,key,col", [("fiscal_year", "by_fiscal_year", "fiscal_year"),
                                           ("month", "by_month", "month")])
def test_ledger_sql_matches_the_pandas_ledger(tmp_path, grain, key, col):
    raw = ledger_raw(tmp_path)
    q = dsql.ledger(grain, raw=raw, store=ds.store_for(raw))
    for area in ("09", "10"):
        ref = gc.ledger(gp.parse_dir(raw / area))[key]
        got = q[q["area"] == area].to_dict("records")
        assert [str(r["period"]) for r in got] == [str(r[col]) for r in ref]
        for g, r in zip(got, ref):
            for f in ("days", "complete_days", "curtailed_days", "material_days", "curtailed_hours", "final"):
                assert g[f] == r[f], (area, g["period"], f)
            for f in ("solar_mwh", "solar_curtailed_mwh", "wind_mwh", "wind_curtailed_mwh"):
                assert abs(g[f] - r[f]) <= 0.5, (area, g["period"], f)
            for f in ("solar_rate", "wind_rate", "vre_rate"):
                if r[f] is None:
                    assert pd.isna(g[f])
                else:
                    assert abs(g[f] - r[f]) <= 5e-6, (area, g["period"], f)
            if r["max_solar_curtailed_mw"] is not None:
                assert round(g["max_solar_curtailed_mw"], 1) == r["max_solar_curtailed_mw"]
            if grain == "fiscal_year":
                assert g["months"] == r["months"]


def test_ledger_sql_material_threshold_is_a_parameter(tmp_path):
    raw = ledger_raw(tmp_path)
    store = ds.store_for(raw)
    mar = lambda q: q[(q["area"] == "09") & (q["period"] == "2099-03")].iloc[0]  # noqa: E731
    assert mar(dsql.ledger("month", raw=raw, store=store))["material_days"] == 2      # 2.5 MWh day left out
    assert mar(dsql.ledger("month", min_day_mwh=1.0, raw=raw, store=store))["material_days"] == 3
    assert mar(dsql.ledger("month", raw=raw, store=store))["curtailed_days"] == 3


def test_ledger_sql_rejects_unknown_grain():
    with pytest.raises(ValueError, match="grain"):
        dsql.ledger_sql("week; DROP TABLE grid")


# ---------------------------------------------------------------- the real files

HAS_REAL = any(RAW.glob("*/eria_jukyu_*.csv"))


@pytest.fixture(scope="module")
def real_store(tmp_path_factory):
    store = tmp_path_factory.mktemp("real") / "store"
    res = ds.build(RAW, store)
    return store, res


@pytest.mark.skipif(not HAS_REAL, reason="real files not committed")
def test_real_store_builds_without_errors_and_loads_like_the_parser(real_store):
    store, res = real_store
    assert res.errors == {} and res.written
    assert ds.build(RAW, store).written == []                   # second run: nothing to do
    pd.testing.assert_frame_equal(data.load("09", store=store, refresh=False), gp.parse_dir(RAW / "09"))


@pytest.mark.skipif(not HAS_REAL, reason="real files not committed")
def test_real_ledger_sql_reproduces_day_07s_ledger(real_store):
    """The SQL ledger vs day 07's pandas ledger, both computed now from the same
    raw files. (Not vs the committed curtailment.json: that file is rebuilt by
    the fetch workflow and lags the raw files whenever new data lands before it
    runs, which made this test fail on 2026-12-13.)"""
    store, _ = real_store
    q = dsql.ledger("fiscal_year", store=store, raw=RAW, refresh=False)
    n = 0
    for area in sorted(q["area"].unique()):
        ref = gc.ledger(gp.parse_dir(RAW / area))["by_fiscal_year"]
        got = q[q["area"] == area].to_dict("records")
        assert [r["period"] for r in got] == [j["fiscal_year"] for j in ref], area
        for r, j in zip(got, ref):
            for f in ("solar_mwh", "solar_curtailed_mwh", "wind_mwh", "wind_curtailed_mwh"):
                assert abs(r[f] - j[f]) <= 0.5, (area, j["fiscal_year"], f)
            for f in ("days", "curtailed_days", "material_days", "curtailed_hours"):
                assert r[f] == j[f], (area, j["fiscal_year"], f)
            if j["vre_rate"] is not None:
                assert abs(r["vre_rate"] - j["vre_rate"]) <= 5e-6
            n += 1
    assert n >= 20                                              # nine areas, two or three fiscal years each


# ---------------------------------------------------------------- STORE.md

def test_report_measures_on_a_temporary_store_and_writes_markdown(tmp_path):
    from kaze.data import report
    raw = ledger_raw(tmp_path)
    out = tmp_path / "STORE.md"
    msg = report.write_report(raw, ds.store_for(raw), out)
    assert "rows in 4 partitions" in msg
    text = out.read_text(encoding="utf-8")
    assert "| 09 | 2 | 2099-03 | 2099-04 |" in text and "| 10 | 2 | 2099-03 | 2099-05 |" in text
    assert "cold build" in text and "nothing changed" in text and "1 written" in text
    assert len(ds.load_state(ds.store_for(raw))["partitions"]) == 4      # the real store is ready too


def test_report_ledger_check_counts_matches(tmp_path):
    from kaze.data import report
    raw = ledger_raw(tmp_path)
    q = dsql.ledger("fiscal_year", raw=raw, store=ds.store_for(raw))
    led = {"areas": {"09": gc.ledger(gp.parse_dir(raw / "09"))}}
    path = tmp_path / "c.json"
    path.write_text(json.dumps(led, default=str), encoding="utf-8")
    c = report._check_ledger(q, path)
    assert c["compared"] == c["in_ledger"] == 2 and c["count_mismatches"] == 0 and c["max_mwh_diff"] == 0
    assert report._check_ledger(q, tmp_path / "missing.json") == {"compared": 0}
