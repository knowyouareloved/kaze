"""Tests for kaze.data.contract (day 09): the data contract every load() runs.

Every file and table built here is SYNTHETIC (year 2099), from `make_csv` in
test_grid_parse. The broken fixture `tests/fixtures/grid/SYNTHETIC_broken_eria_
jukyu_209901_09.csv` parses fine (the parser only checks the format) but
breaks five contract rules on purpose; `make_broken_csv()` below rebuilds it
byte for byte. The last test checks the real files committed under
data/grid/raw/ (no network)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_data_store import write_raw
from test_grid_parse import FIXTURE, HEADER_22, make_csv

from kaze import data
from kaze.data import contract as dc
from kaze.data import store as ds
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "grid" / "raw"
BROKEN = ROOT / "tests" / "fixtures" / "grid" / "SYNTHETIC_broken_eria_jukyu_209901_09.csv"
BROKEN_RULES = {"slots_per_day", "curtailment_non_negative", "finite_and_bounded", "balance", "final_demand"}


def make_broken_csv() -> bytes:
    """Two final days of Kyushu-shaped SYNTHETIC data with four mistakes:

    - 2099-01-01 12:00 slot: solar curtailment written as -40 MW
    - 2099-01-01 20:00 slot: every number in kW instead of MW (×1000)
    - 2099-01-02 15:00 slot: 合計 500 MW too high (doesn't balance, != demand)
    - 2099-01-02 05:00 slot: the row is missing
    """
    def tweak(row, day, slot):
        if (day, slot) == (1, 24):
            row["太陽光出力制御量"] = "-40"
        if (day, slot) == (1, 40):
            for k in row:
                if k not in ("DATE", "TIME"):
                    row[k] = str(int(row[k]) * 1000)
        if (day, slot) == (2, 30):
            row["合計"] = str(int(row["合計"]) + 500)

    lines = make_csv(days=2, tweak=tweak).split(b"\r\n")
    return b"\r\n".join(x for x in lines if not x.startswith(b"20990102,5:30,"))


def tidy(days: int = 2, **kw) -> pd.DataFrame:
    """A SYNTHETIC tidy table straight from the parser."""
    return gp.parse_bytes(make_csv(days=days, **kw), area="09",
                          source_file=f"eria_jukyu_2099{kw.get('month', 1):02d}_09.csv",
                          month=(2099, kw.get("month", 1)))


def from_fixture(path: Path) -> pd.DataFrame:
    """Parse a fixture under the name it would have in data/grid/raw/09/."""
    return gp.parse_bytes(path.read_bytes(), area="09", source_file="eria_jukyu_209901_09.csv", month=(2099, 1))


def rules(rep: dc.ContractReport, severity: str = "error") -> set[str]:
    return {f.rule for f in rep.findings if f.severity == severity}


# ------------------------------------------------------------ the fixture

def test_broken_fixture_is_what_make_broken_csv_writes():
    assert BROKEN.read_bytes() == make_broken_csv()


def test_broken_fixture_parses_fine_so_only_the_contract_can_catch_it():
    df = from_fixture(BROKEN)
    assert len(df) == 95                                   # one slot missing, nothing else noticed


def test_broken_fixture_fails_every_planted_rule_and_nothing_else():
    rep = dc.check(from_fixture(BROKEN))
    assert not rep.ok
    assert rules(rep) == BROKEN_RULES


def test_broken_fixture_messages_name_the_row_and_the_file():
    rep = dc.check(from_fixture(BROKEN))
    msg = {f.rule: f.message for f in rep.errors}
    assert "area 09 2099-01-01 12:00 (eria_jukyu_209901_09.csv): solar_curtailed_mw = -40" in msg[
        "curtailment_non_negative"]
    assert "2099-01-01 20:00" in msg["finite_and_bounded"] and "100,000 MW" in msg["finite_and_bounded"]
    assert "2099-01-02 15:00" in msg["balance"] and "off 500 MW" in msg["balance"]
    assert "area 09 2099-01-02: 47 slots" in msg["slots_per_day"]
    assert "first missing slot 10 (05:00)" in msg["slots_per_day"]


def test_load_refuses_the_broken_fixture_loudly(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, BROKEN.read_bytes())
    with pytest.raises(dc.ContractError) as e:
        data.load("09", raw=raw)
    text = str(e.value)
    assert text.startswith("data contract failed for load(area='09'")
    assert "5 rule(s) broken" in text
    for r in BROKEN_RULES:
        assert f"[{r}]" in text
    assert e.value.report.rows == 95
    assert len(data.load("09", raw=raw, check=False)) == 95     # still inspectable on purpose


def test_contract_error_is_importable_from_kaze_data():
    assert data.ContractError is dc.ContractError and data.check is dc.check


# ------------------------------------------------------------ clean data

def test_clean_synthetic_fixture_passes():
    rep = dc.check(from_fixture(FIXTURE))
    assert rep.ok and rep.warnings == [] and rep.rows == 96


def test_clean_load_passes(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, FIXTURE.read_bytes())
    assert len(data.load("09", raw=raw)) == 96


def test_22_column_layout_passes_with_optional_columns_filled():
    assert dc.check(tidy(header=HEADER_22)).ok


def test_empty_table_passes():
    assert dc.check(tidy().iloc[0:0]).ok


# ------------------------------------------------------------ one rule at a time

@pytest.mark.parametrize("column,value,rule", [
    ("太陽光出力制御量", -1, "curtailment_non_negative"),
    ("風力出力制御量", -5, "curtailment_non_negative"),
    ("太陽光発電実績", -60, "generation_floor"),
    ("原子力", 300_000, "finite_and_bounded"),
])
def test_one_bad_value_breaks_one_rule(column, value, rule):
    def tweak(row, day, slot):
        if (day, slot) == (1, 24):
            delta = 0 if "制御量" in column else value - int(row[column])
            row[column] = str(value)
            row["合計"] = row["エリア需要"] = str(int(row["合計"]) + delta)   # keep the totals true
    rep = dc.check(tidy(tweak=tweak))
    assert rules(rep) == {rule}


def test_zero_demand_is_an_error():
    df = tidy()
    df.loc[4, "demand_mw"] = 0.0
    assert "demand_positive" in rules(dc.check(df))


def test_small_negative_generation_is_a_warning_not_an_error():
    def tweak(row, day, slot):
        if slot == 2:
            row["風力発電実績"] = "-2"
            row["合計"] = row["エリア需要"] = str(int(row["合計"]) - 202)
    rep = dc.check(tidy(tweak=tweak))
    assert rep.ok and "generation_negative" in rules(rep, "warning")


def test_balance_within_three_mw_is_rounding():
    def tweak(row, day, slot):
        if slot == 5:
            row["合計"] = row["エリア需要"] = str(int(row["合計"]) + 3)
    rep = dc.check(tidy(tweak=tweak))
    assert rep.ok and "balance_rounding" in rules(rep, "warning")


def test_provisional_supply_demand_gap_is_a_warning_final_is_an_error():
    def tweak(row, day, slot):
        if slot == 5:
            row["エリア需要"] = str(int(row["エリア需要"]) + 30)
    assert "final_demand" in rules(dc.check(tidy(tweak=tweak)))
    rep = dc.check(tidy(tweak=tweak, final=False))
    assert rep.ok and "provisional_demand" in rules(rep, "warning")


def test_solar_at_midnight_means_a_shifted_clock():
    df = tidy()
    shifted = df.copy()
    shifted["solar_mw"] = np.roll(df["solar_mw"].to_numpy(), 18)   # 9 hours later: a UTC/JST mix-up
    shifted["solar_curtailed_mw"] = np.roll(df["solar_curtailed_mw"].to_numpy(), 18)
    shifted["other_mw"] = shifted["other_mw"] + df["solar_mw"] - shifted["solar_mw"]  # keep the balance
    rep = dc.check(shifted)
    assert rules(rep) == {"solar_peaks_at_noon"}
    assert "solar is highest at 2" in rep.errors[0].message and "a shifted clock?" in rep.errors[0].message


def test_no_solar_at_all_is_not_judged():
    df = tidy()
    df["other_mw"] = df["other_mw"] + df["solar_mw"]
    df["solar_mw"] = 0.0
    df["solar_curtailed_mw"] = 0.0
    assert dc.check(df).ok


# ------------------------------------------------------------ completeness

def test_missing_slot_in_a_final_day_is_an_error():
    rep = dc.check(tidy(slots_last_day=40))
    assert "slots_per_day" in rules(rep)


def test_newest_provisional_day_may_still_be_filling_in():
    rep = dc.check(tidy(final=False, slots_last_day=30))
    assert rep.ok
    w = [f for f in rep.warnings if f.rule == "partial_newest_day"]
    assert len(w) == 1 and "30 of 48 slots" in w[0].message


def test_only_the_newest_day_may_be_partial():
    df = tidy(days=3, final=False)
    df = df[~((df["date"].astype(str) == "2099-01-02") & (df["slot"] > 30))]
    assert "slots_per_day" in rules(dc.check(df))


def test_missing_day_inside_the_span_is_an_error():
    df = tidy(days=3)
    df = df[df["date"].astype(str) != "2099-01-02"]
    rep = dc.check(df)
    assert rules(rep) == {"missing_days"}
    assert "first 2099-01-02" in rep.errors[0].message


def test_window_edges_are_not_incomplete_days():
    df = tidy(days=3)
    lo, hi = "2099-01-01 13:00", "2099-01-03 07:30"
    cut = df[(df["start"] >= pd.Timestamp(lo, tz=gp.JST)) & (df["start"] < pd.Timestamp(hi, tz=gp.JST))]
    assert dc.check(cut, lo, hi).ok
    assert "slots_per_day" in rules(dc.check(cut))           # without the window they look cut short


def test_load_with_a_window_inside_a_day_passes(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, make_csv(days=3))
    df = data.load("09", "2099-01-01 13:00", pd.Timestamp("2099-01-02 22:30", tz="UTC"), raw=raw)
    assert df["start"].min() == pd.Timestamp("2099-01-01 13:00", tz=gp.JST)
    assert df["start"].max() == pd.Timestamp("2099-01-03 07:00", tz=gp.JST)


# ------------------------------------------------------------ schema and keys

def test_missing_column_stops_the_check_early():
    rep = dc.check(tidy().drop(columns=["solar_mw"]))
    assert rules(rep) == {"columns"} and "solar_mw" in rep.errors[0].message


def test_wrong_column_order_is_an_error():
    df = tidy()
    rep = dc.check(df[[*df.columns[1:], df.columns[0]]])
    assert "columns" in rules(rep)


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d.assign(start=d["start"].dt.tz_convert("UTC")), "start is"),
    (lambda d: d.assign(start=d["start"].dt.tz_localize(None)), "start is"),
    (lambda d: d.assign(date=pd.to_datetime(d["date"])), "date holds"),
    (lambda d: d.assign(slot=d["slot"].astype(float)), "slot is"),
    (lambda d: d.assign(final=d["final"].astype(int)), "final is"),
    (lambda d: d.assign(solar_mw=d["solar_mw"].astype(object)), "solar_mw is"),
    (lambda d: d.assign(area=9), "area holds"),
])
def test_wrong_types_are_errors(mutate, needle):
    rep = dc.check(mutate(tidy()))
    assert rules(rep) == {"types"} and needle in rep.errors[0].message


def test_unknown_area_and_wrong_source_file_are_errors():
    df = tidy()
    rep = dc.check(df.assign(area="11", source_file="eria_jukyu_209901_11.csv"))
    assert "area_code" in rules(rep)
    rep = dc.check(df.assign(source_file="eria_jukyu_209902_09.csv"))
    assert rules(rep) == {"source_file"}
    rep = dc.check(df.assign(source_file="notes.txt"))
    assert rules(rep) == {"source_file"}


def test_a_file_mixing_final_and_provisional_is_an_error():
    df = tidy()
    df.loc[5, "final"] = False
    assert "final_per_file" in rules(dc.check(df))


def test_duplicate_slot_is_an_error():
    df = tidy()
    rep = dc.check(pd.concat([df, df.iloc[[3]]], ignore_index=True))
    assert "unique" in rules(rep)


def test_start_must_match_date_and_slot():
    df = tidy()
    df.loc[7, "start"] = df.loc[7, "start"] + pd.Timedelta(minutes=30)
    assert "start_matches_slot" in rules(dc.check(df))


def test_slot_out_of_range_is_an_error():
    df = tidy()
    df.loc[0, "slot"] = 48
    assert "slot_range" in rules(dc.check(df))


def test_required_missing_value_is_an_error_but_shikoku_blanks_are_warnings():
    df = tidy()
    df.loc[3, "hydro_mw"] = np.nan
    rep = dc.check(df)
    assert "required_present" in rules(rep)
    df = tidy()
    df.loc[3, "geothermal_mw"] = np.nan
    df.loc[3, "other_mw"] += 150                             # blank counts as 0 in the balance
    rep = dc.check(df)
    assert rep.ok and "blank_allowed" in rules(rep, "warning")


# ------------------------------------------------------------ known exceptions

def known_table(value: float) -> pd.DataFrame:
    df = tidy(month=3)
    df["area"] = "06"
    df["source_file"] = "eria_jukyu_209903_06.csv"
    df.loc[(df["slot"] == 16) & (df["date"].astype(str) == "2099-03-01"), "wind_curtailed_mw"] = value
    return df


def test_known_exception_is_matched_on_value(monkeypatch):
    ke = dc.KnownException("06", "2099-03-01 08:00", "wind_curtailed_mw", -3.0, "SYNTHETIC test")
    monkeypatch.setattr(dc, "KNOWN_EXCEPTIONS", [ke])
    rep = dc.check(known_table(-3.0))
    assert rep.ok and "known_exception" in rules(rep, "warning")
    rep = dc.check(known_table(-4.0))                        # republished differently: fails again
    assert "curtailment_non_negative" in rules(rep)


def test_every_known_exception_is_documented():
    for k in dc.KNOWN_EXCEPTIONS:
        assert k.column in gp.CURTAILED and k.note
        pd.Timestamp(k.start)


# ------------------------------------------------------------ report and CLI

def test_every_rule_has_a_known_severity_and_group():
    assert {r.severity for r in dc.RULES} == {"error", "warning"}
    assert len({r.id for r in dc.RULES}) == len(dc.RULES)
    md = dc.rules_markdown()
    assert all(f"`{r.id}`" in md for r in dc.RULES)


def test_report_and_cli_flag_a_failing_area(tmp_path, capsys):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, BROKEN.read_bytes())
    write_raw(raw, "10", 2099, 1, FIXTURE.read_bytes())
    out = tmp_path / "CONTRACT.md"
    assert ds.main(["--raw", str(raw), "--check", "--contract-report", str(out)]) == 1
    printed = capsys.readouterr().out
    assert "1 failing: 09" in printed
    text = out.read_text(encoding="utf-8")
    assert "**Failing:** 09" in text and "| 10 | 96 | 0 | none |" in text
    assert "## known exceptions" in text and "wind_curtailed_mw" in text


def test_cli_passes_on_clean_data(tmp_path):
    raw = tmp_path / "raw"
    write_raw(raw, "09", 2099, 1, FIXTURE.read_bytes())
    assert ds.main(["--raw", str(raw), "--check"]) == 0


# ------------------------------------------------------------ the real files

@pytest.mark.skipif(not any(RAW.glob("*/eria_jukyu_*.csv")), reason="no committed grid files")
def test_every_committed_area_passes_the_contract(tmp_path):
    store = tmp_path / "store"                               # never touches the real store
    ds.build(RAW, store)
    checked = 0
    for area, why in ds.areas(RAW, store).items():
        if why is not None:
            continue
        rep = dc.check(ds.load(area, raw=RAW, store=store, refresh=False, check=False))
        assert rep.ok, rep.text()
        checked += 1
    assert checked >= 9
