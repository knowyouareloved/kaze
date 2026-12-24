"""Tests for kaze/benchmarks.py and data/benchmarks/ (HQ motion 8)."""
from __future__ import annotations

import json
import unicodedata

import pytest

from kaze import benchmarks as kb

SOURCES = json.loads(kb.SOURCES.read_text(encoding="utf-8"))


def test_the_committed_outlook_loads_and_is_complete():
    df = kb.load_anre_outlook()
    assert len(df) == 20
    for case in ("base", "area_fully_online"):
        part = kb.load_anre_outlook(case=case)
        assert part["area"].tolist() == kb.AREAS  # all ten areas, once each
        assert set(part["fiscal_year"]) == {2026}


def test_a_few_figures_as_printed_on_slide_12():
    base = kb.load_anre_outlook(case="base").set_index("area")
    assert base.loc["09", "rate_pct"] == 6.9 and base.loc["09", "curtailed_100m_kwh"] == 12.2
    assert base.loc["03", "rate_pct"] == 0.03
    online = kb.load_anre_outlook(case="area_fully_online").set_index("area")
    assert online.loc["05", "rate_pct"] == 2.3 and base.loc["05", "rate_pct"] == 2.7
    # going online never raises the rate
    assert (online["rate_pct"] <= base["rate_pct"]).all()


def test_rate_definition_is_the_ledgers():
    """ANRE's 出力制御率 is what kaze's ledger calls vre_rate, and the same
    formula as in the published figures the ledger is checked against."""
    ledger = json.loads((kb.ROOT / "data" / "grid" / "curtailment.json").read_text(encoding="utf-8"))
    assert "出力制御率" in ledger["definitions"]["vre_rate"]
    published = json.loads((kb.ROOT / "data" / "grid" / "published_curtailment.json").read_text(encoding="utf-8"))
    def norm(text):  # the formula after "※n:", full-width signs and spaces ignored
        return unicodedata.normalize("NFKC", text.split(":", 1)[1]).replace(" ", "")

    assert norm(SOURCES["outlooks"]["anre_2025_12_24"]["definition"]) == \
        norm(published["sources"]["anre_2026_03_16"]["definition"])


def one(df, column, value):
    """The table with only its first row changed."""
    df = df.copy()
    df.loc[0, column] = value
    return df


@pytest.mark.parametrize("change, message", [
    (lambda d: one(d, "outlook", "anre_2099_01_01"), "no entry"),
    (lambda d: one(d, "issued", "2099-01-01"), "issued"),
    (lambda d: one(d, "case", "made_up"), "not described"),
    (lambda d: one(d, "area", "11"), "unknown area"),
    (lambda d: one(d, "rate_pct", 101.0), "0–100"),
    (lambda d: one(d, "curtailed_100m_kwh", -1.0), "negative"),
    (lambda d: d.rename(columns={"rate_pct": "rate"}), "columns"),
])
def test_check_refuses(change, message):
    df = kb.load_anre_outlook()
    with pytest.raises(kb.BenchmarkError, match=message):
        kb.check(change(df), SOURCES)


def test_duplicate_rows_refused():
    import pandas as pd
    df = kb.load_anre_outlook()
    with pytest.raises(kb.BenchmarkError, match="twice"):
        kb.check(pd.concat([df, df.iloc[[0]]]), SOURCES)
