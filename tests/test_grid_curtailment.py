"""Tests for kaze.grid.curtailment (day 07).

Every table built here is SYNTHETIC: made-up numbers small enough to check by
hand. The last tests check the committed curtailment.json for shape and for
internal consistency, not for any particular number."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pandas as pd
import pytest
from test_grid_parse import make_csv

from kaze.grid import curtailment as gc
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[1]


def tidy(days: list[tuple[str, float, float]], area: str = "09", sun_slots=range(20, 28),
         solar: float = 100.0, wind: float = 10.0, final: bool = True) -> pd.DataFrame:
    """SYNTHETIC tidy table. Each day is (YYYY-MM-DD, solar curtailed MW, wind
    curtailed MW); the curtailment is applied to every sun slot (10:00-14:00),
    solar is `solar` MW after curtailment in sun slots and 0 at night, wind is
    `wind` MW in every slot."""
    rows = []
    for day, sc, wc in days:
        d = dt.date.fromisoformat(day)
        for s in range(48):
            sun = s in sun_slots
            rows.append({
                "start": pd.Timestamp(d, tz=gp.JST) + pd.Timedelta(minutes=30 * s),
                "date": d, "slot": s, "area": area, "final": final,
                "solar_mw": solar if sun else 0.0,
                "solar_curtailed_mw": sc if sun else 0.0,
                "wind_mw": wind,
                "wind_curtailed_mw": wc if sun else 0.0,
            })
    df = pd.DataFrame(rows)
    df["start"] = df["start"].astype("datetime64[s, Asia/Tokyo]")
    return df


# ---------------------------------------------------------------- small pieces

def test_rate():
    assert gc.rate(25.0, 75.0) == 0.25
    assert gc.rate(0.0, 10.0) == 0.0
    assert gc.rate(0.0, 0.0) is None
    assert gc.rate(float("nan"), 1.0) is None


def test_fiscal_year_starts_in_april():
    ts = pd.Series(pd.to_datetime(["2024-03-31 23:30", "2024-04-01 00:00", "2025-03-31 12:00"])
                   .tz_localize(gp.JST))
    assert gc.fiscal_year(ts).tolist() == [2023, 2024, 2024]


@pytest.mark.parametrize("text,kwh,precision", [
    ("7.5億kWh", 7.5e8, 1e7), ("2.0億kWh", 2.0e8, 1e7), ("269万kWh", 2.69e6, 1e4),
    ("5,099万kWh", 5.099e7, 1e4), ("70万kWh", 7e5, 1e4), ("0kWh", 0.0, 1.0), ("12.25 kWh", 12.25, 0.01)])
def test_parse_kwh(text, kwh, precision):
    v, p = gc.parse_kwh(text)
    assert v == pytest.approx(kwh) and p == pytest.approx(precision)


@pytest.mark.parametrize("text", ["7.5億", "7.5 GWh", "about 3億kWh", ""])
def test_parse_kwh_rejects(text):
    with pytest.raises(ValueError):
        gc.parse_kwh(text)


# ---------------------------------------------------------------- the ledger

def test_month_by_hand():
    # day 1: 50 MW solar + 5 MW wind curtailed in 8 sun slots; day 2: nothing
    led = gc.ledger(tidy([("2099-05-01", 50, 5), ("2099-05-02", 0, 0)]))
    m = led["by_month"][0]
    assert m["month"] == "2099-05" and m["days"] == 2 and m["complete_days"] == 2
    assert m["solar_mwh"] == 2 * 8 * 100 * 0.5            # 800 MWh delivered
    assert m["solar_curtailed_mwh"] == 8 * 50 * 0.5         # 200 MWh switched off
    assert m["solar_rate"] == round(200 / 1000, 5)          # 200 / (800 + 200)
    assert m["wind_curtailed_mwh"] == 8 * 5 * 0.5           # 20 MWh
    assert m["wind_mwh"] == 2 * 48 * 10 * 0.5               # 480 MWh
    assert m["wind_rate"] == round(20 / 500, 5)
    assert m["vre_rate"] == round(220 / (800 + 480 + 220), 5)
    assert m["curtailed_days"] == 1 and m["curtailed_hours"] == 4.0
    assert m["max_solar_curtailed_mw"] == 50.0
    assert m["max_solar_curtailed_at"] == "2099-05-01T10:00:00+09:00"


def test_rate_is_energy_weighted_not_a_mean_of_daily_rates():
    # day 1: 100 curtailed / 200 possible = 50%; day 2 (bigger sun) 0 / 900 = 0%
    a = tidy([("2099-05-01", 100, 0)], solar=100)
    b = tidy([("2099-05-02", 0, 0)], solar=900)
    m = gc.ledger(pd.concat([a, b], ignore_index=True))["by_month"][0]
    assert m["solar_rate"] == round(100 / 1100, 5)          # not (0.5 + 0) / 2


def test_material_days_need_enough_energy():
    # 8 slots x 2 MW x 0.5 h = 8 MWh: curtailed, not material at 20 MWh.
    # 8 x 5 x 0.5 = 20 MWh: exactly at the threshold, material.
    led = gc.ledger(tidy([("2099-05-01", 2, 0), ("2099-05-02", 5, 0), ("2099-05-03", 0, 0)]))
    m = led["by_month"][0]
    assert m["curtailed_days"] == 2 and m["material_days"] == 1
    assert gc.ledger(tidy([("2099-05-01", 2, 0)]), min_day_mwh=5)["by_month"][0]["material_days"] == 1


def test_wind_only_curtailment_counts_as_a_curtailed_day():
    m = gc.ledger(tidy([("2099-05-01", 0, 10)]))["by_month"][0]
    assert m["solar_curtailed_mwh"] == 0 and m["max_solar_curtailed_mw"] is None
    assert m["wind_curtailed_mwh"] == 40                     # 8 slots x 10 MW x 0.5 h
    assert m["curtailed_days"] == 1 and m["material_days"] == 1


def test_fiscal_year_rows_and_completeness():
    days = [(d.isoformat(), 10, 0) for d in pd.date_range("2098-04-01", "2099-03-31").date]
    full = tidy(days)
    fy = gc.ledger(full)["by_fiscal_year"]
    assert [r["fiscal_year"] for r in fy] == [2098]
    assert fy[0]["months"] == 12 and fy[0]["complete"] is True
    assert fy[0]["curtailed_days"] == 365
    # drop one slot: no longer complete
    short = full.drop(full.index[-1])
    assert gc.ledger(short)["by_fiscal_year"][0]["complete"] is False
    # a year that starts in march belongs to the previous fiscal year
    two = gc.ledger(tidy([("2099-03-31", 0, 0), ("2099-04-01", 0, 0)]))["by_fiscal_year"]
    assert [(r["fiscal_year"], r["complete"]) for r in two] == [(2098, False), (2099, False)]


def test_by_hour_shares_add_up_and_night_is_empty():
    led = gc.ledger(tidy([("2099-05-01", 50, 0)]))
    hours = led["by_hour"]
    assert len(hours) == 24
    assert sum(h["share_of_curtailed"] or 0 for h in hours) == pytest.approx(1.0)
    assert hours[0]["solar_rate"] is None                   # no sun, nothing could be made
    assert hours[11]["solar_rate"] == round(50 / 150, 5)
    assert hours[11]["curtailed_slots"] == 2 and hours[9]["curtailed_slots"] == 0


def test_not_final_if_any_slot_is_provisional():
    df = pd.concat([tidy([("2099-05-01", 0, 0)]), tidy([("2099-05-02", 0, 0)], final=False)],
                   ignore_index=True)
    assert gc.ledger(df)["by_month"][0]["final"] is False


def test_ledger_rejects_empty_and_mixed_areas():
    with pytest.raises(ValueError):
        gc.ledger(tidy([("2099-05-01", 0, 0)]).iloc[0:0])
    mixed = pd.concat([tidy([("2099-05-01", 0, 0)]), tidy([("2099-05-01", 0, 0)], area="08")])
    with pytest.raises(ValueError):
        gc.ledger(mixed)


def test_ledger_reads_a_parsed_file():
    # the SYNTHETIC parse fixture has solar curtailment at noon; the ledger must agree with it
    df = gp.parse_bytes(make_csv(days=2), area="09")
    m = gc.ledger(df)["by_month"][0]
    assert m["solar_curtailed_mwh"] == round(df["solar_curtailed_mw"].sum() * 0.5)
    assert m["curtailed_days"] == 2


# ---------------------------------------------------------------- checks

def _ledgers():
    return {"09": gc.ledger(tidy([(d.isoformat(), 10, 0) for d in pd.date_range("2098-04-01", "2099-03-31").date])),
            "08": gc.ledger(tidy([("2098-04-01", 10, 0)], area="08"))}


def test_compare_fiscal_year_agrees_within_rounding():
    led = _ledgers()
    r = led["09"]["by_fiscal_year"][0]
    cur = r["solar_curtailed_mwh"] + r["wind_curtailed_mwh"]                    # 14,600 MWh
    pub = {"fiscal_year": [
        {"areas": ["09"], "fiscal_year": 2098, "source": "x", "rate_pct": "5.9", "curtailed": "1,460万kWh"},
        {"areas": ["09"], "fiscal_year": 2098, "source": "x", "rate_pct": "5.9", "curtailed": "0.2億kWh"},
        {"areas": ["09"], "fiscal_year": 2098, "source": "x", "rate_pct": "9.9", "curtailed": "1,460万kWh"},
        {"areas": ["08"], "fiscal_year": 2098, "source": "x", "rate_pct": None, "curtailed": "4万kWh"},
        {"areas": ["07"], "fiscal_year": 2098, "source": "x", "rate_pct": None, "curtailed": "1万kWh"},
    ]}
    assert cur == 14600
    out = gc.compare_fiscal_year(led, pub)
    # vre rate = 14,600 / (146,000 solar + 87,600 wind + 14,600 curtailed) = 5.88%
    assert out[0]["ours_rate_pct"] == pytest.approx(100 * 14600 / 248200, abs=1e-3)
    assert out[0]["energy_agrees"] and out[0]["rate_agrees"] and out[0]["status"] == "agrees"
    assert out[1]["energy_agrees"] is False and out[1]["status"] == "differs"      # 0.2億 = 20,000 ± 5,000 MWh, off by 5,400
    assert out[2]["rate_agrees"] is False and out[2]["status"] == "differs"
    assert out[3]["status"] == "incomplete year"                                   # area 08 has one day
    assert out[4]["status"] == "no data" and "07" in out[4]["why"]


def test_compare_combined_areas_and_tolerance():
    led = _ledgers()
    a = led["09"]["by_fiscal_year"][0]
    total = a["solar_curtailed_mwh"]                                                # 14,600 MWh
    led["08"] = led["09"]                                                           # pretend 08 is identical
    pub = {"fiscal_year": [
        {"areas": ["09", "08"], "fiscal_year": 2098, "source": "x", "curtailed": "0.3億kWh"},
        {"areas": ["09", "08"], "fiscal_year": 2098, "source": "x", "curtailed": "0.3億kWh",
         "tolerance_kwh": 5e5},
    ]}
    out = gc.compare_fiscal_year(led, pub)
    assert out[0]["ours_curtailed_mwh"] == 2 * total                               # 29,200 MWh
    # 0.3億kWh = 30,000 MWh, printed to ±0.05億 = ±5,000 MWh: 29,200 agrees …
    assert out[0]["energy_agrees"] is True and out[0]["status"] == "agrees"
    # … but not with a tolerance of 500,000 kWh = 500 MWh (off by 800 MWh)
    assert out[1]["energy_agrees"] is False and out[1]["status"] == "differs"


def test_compare_days_month_by_month():
    led = {"09": gc.ledger(tidy([("2099-05-01", 2, 0), ("2099-05-02", 50, 0), ("2099-06-01", 50, 0)]))}
    pub = {"days": [{"area": "09", "fiscal_year": 2099, "source": "x",
                     "by_month": {"2099-05": 1, "2099-06": 1, "2099-07": 0}}]}
    c = gc.compare_days(led, pub)[0]
    assert [r["curtailed_days"] for r in c["months"]] == [2, 1, None]
    assert [r["material_days"] for r in c["months"]] == [1, 1, None]
    assert c["published_total"] == 2 and c["curtailed_days_total"] == 3 and c["material_days_total"] == 2
    assert c["material_matches_every_month"] is False                               # july has no data
    pub["days"][0]["by_month"].pop("2099-07")
    assert gc.compare_days(led, pub)[0]["material_matches_every_month"] is True


# ---------------------------------------------------------------- build / write

def test_build_write_and_same_bytes(tmp_path):
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    (raw / "04").mkdir()
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=2))
    pub = tmp_path / "published.json"
    pub.write_text(json.dumps({"sources": {"x": {"title": "SYNTHETIC", "url": "https://example.invalid"}},
                               "fiscal_year": [{"areas": ["09"], "fiscal_year": 2098, "source": "x",
                                                "rate_pct": None, "curtailed": "1万kWh"}]}),
                   encoding="utf-8")
    led = gc.build(raw, pub)
    assert set(led["areas"]) == {"09"} and led["skipped"] == {"04": "no monthly csv files"}
    assert led["checks"]["fiscal_year"][0]["status"] == "incomplete year"
    j, md = tmp_path / "c.json", tmp_path / "C.md"
    gc.write(led, j, md)
    first = (j.read_bytes(), md.read_bytes())
    gc.write(gc.build(raw, pub), j, md)
    assert (j.read_bytes(), md.read_bytes()) == first                               # no timestamp inside
    text = md.read_text(encoding="utf-8")
    assert "## by fiscal year" in text and "incomplete year" in text and "SYNTHETIC" in text


def test_build_without_published_file(tmp_path):
    raw = tmp_path / "raw"
    (raw / "09").mkdir(parents=True)
    (raw / "09" / "eria_jukyu_209901_09.csv").write_bytes(make_csv(days=1))
    led = gc.build(raw, tmp_path / "missing.json")
    assert led["checks"] == {"sources": {}, "fiscal_year": [], "days": []}


def test_compare_part_year_by_hand():
    # SYNTHETIC: 100 MWh in each of april and may, so 200 MWh = 20万kWh
    led = {"01": gc.ledger(tidy([("2099-04-01", 25, 0), ("2099-05-01", 25, 0)]))}
    span = {"area": "01", "from": "2099-04", "to": "2099-05", "source": "s"}
    pub = {"part_year": [{**span, "curtailed": "20万kWh"}, {**span, "curtailed": "30万kWh"},
                         {**span, "to": "2099-06", "curtailed": "20万kWh"}, {**span, "area": "02", "curtailed": "1万kWh"}]}
    rows = gc.compare_part_year(led, pub)
    assert [r["status"] for r in rows] == ["agrees", "differs", "no data", "no data"]
    assert rows[1]["ours_curtailed_mwh"] == 200 and rows[1]["diff_mwh"] == -100
    md = gc.report_md({"areas": {}, "material_day_mwh": 20, "checks": {"part_year": rows}})
    assert "| 01 | 2099-04 → 2099-05 | 0.20 | 30万kWh | -0.10 | **differs** |" in md
    assert "| 02 | 2099-04 → 2099-05 | – | 1万kWh | – | **no data** |" in md


# ---------------------------------------------------------------- committed files

LEDGER = ROOT / "data" / "grid" / "curtailment.json"
PUBLISHED = ROOT / "data" / "grid" / "published_curtailment.json"


def test_published_figures_are_well_formed():
    p = json.loads(PUBLISHED.read_text(encoding="utf-8"))
    for e in p["fiscal_year"]:
        assert e["source"] in p["sources"]
        gc.parse_kwh(e["curtailed"])                       # every energy figure parses
        assert e["rate_pct"] is None or float(e["rate_pct"]) >= 0
    for s in p["sources"].values():
        assert s["url"].startswith("https://") and s["read_on"]
    for d in p["days"]:
        assert d["source"] in p["sources"] and len(d["by_month"]) == 12
    for e in p["part_year"]:
        assert e["source"] in p["sources"] and e["from"] < e["to"]
        gc.parse_kwh(e["curtailed"])


@pytest.mark.skipif(not LEDGER.exists(), reason="curtailment.json not built yet")
def test_committed_ledger_is_consistent():
    led = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert led["areas"]
    for area, b in led["areas"].items():
        for m in b["by_month"]:
            assert m["material_days"] <= m["curtailed_days"] <= m["days"]
            assert m["solar_curtailed_mwh"] >= 0 and m["wind_curtailed_mwh"] >= 0
            assert m["curtailed_hours"] <= m["days"] * 24
        months = {m["month"]: m for m in b["by_month"]}
        for fy in b["by_fiscal_year"]:
            inside = [m for k, m in months.items()
                      if f"{fy['fiscal_year']}-04" <= k <= f"{fy['fiscal_year'] + 1}-03"]
            # a fiscal year's days add up from its months (energy can differ by rounding)
            assert sum(m["curtailed_days"] for m in inside) == fy["curtailed_days"]
            assert abs(sum(m["solar_curtailed_mwh"] for m in inside) - fy["solar_curtailed_mwh"]) <= len(inside)
        for h in b["by_hour"][:4]:                          # no sun before 02:00 JST anywhere in japan
            assert h["curtailed_slots"] == 0


def test_row_rate_is_worked_out_from_the_mwh_not_the_rounded_rate():
    # SYNTHETIC row, shaped like Kyushu FY2025: 947,278 / (15,013,514 + 947,278) = 5.935...%
    r = {"solar_mwh": 15013514, "solar_curtailed_mwh": 947278, "wind_mwh": 0, "wind_curtailed_mwh": 0,
         "solar_rate": gc.rate(947278, 15013514), "wind_rate": None, "vre_rate": gc.rate(947278, 15013514)}
    assert r["solar_rate"] == 0.05935
    assert gc._pct(r["solar_rate"]) == "5.93%"          # rounding twice loses the last digit
    assert gc._pct(gc.row_rate(r, "solar")) == "5.94%"
    assert gc.row_rate(r, "vre") == gc.row_rate(r, "solar")
    assert gc.row_rate(r, "wind") is None               # no rate stored: nothing could be made


def test_report_fiscal_year_rates_round_once():
    led = json.loads((ROOT / "data" / "grid" / "curtailment.json").read_text(encoding="utf-8"))
    md = gc.report_md(led)
    for area, b in led["areas"].items():
        for r in b["by_fiscal_year"]:
            for kind in ("solar", "wind", "vre"):
                v = gc.row_rate(r, kind)
                if v is not None:
                    assert f"{v * 100:.2f}%" in md
