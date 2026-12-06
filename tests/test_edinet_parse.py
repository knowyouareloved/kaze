"""kaze.edinet parser tests (ported from tokyo-comps). All inputs are SYNTHETIC
(tests/fixtures/edinet/); no network."""
import io
import zipfile
from pathlib import Path

import pytest

from kaze import edinet as ke
from kaze.edinet import parse as ps

FX = Path(__file__).parent / "fixtures" / "edinet"


def zip_of(*names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in names:
            zf.writestr(f"XBRL_TO_CSV/{n.replace('SYNTHETIC_', '')}", (FX / n).read_bytes())
        zf.writestr("XBRL_TO_CSV/jpaud-aar-cn-001_SYNTHETIC.csv",
                    "要素ID\tコンテキストID\t単位\t値\njppfs_cor:NetSales\tCurrentYearDuration\t円\t1\n".encode("utf-16"))
    return buf.getvalue()


@pytest.fixture(scope="module")
def jgaap():
    return ps.parse_zip(zip_of("SYNTHETIC_jgaap_jpcrp.csv"))


@pytest.fixture(scope="module")
def ifrs():
    return ps.parse_zip(zip_of("SYNTHETIC_ifrs_jpcrp.csv"))


# -- parsing -----------------------------------------------------------------
def test_jgaap_current_year_consolidated_values(jgaap):
    f = jgaap.financials
    assert jgaap.accounting == "JGAAP"
    assert jgaap.fiscal_year_end == "2026-03-31"
    assert f["revenue"] == 1_000_000_000          # not prior year, not parent-only, not the audit CSV
    assert f["operating_income"] == 100_000_000
    assert f["d_and_a"] == 50_000_000
    assert f["ebitda"] == 150_000_000
    assert f["net_income"] == 60_000_000
    assert f["cash"] == 200_000_000
    assert jgaap.provenance["revenue"] == "jppfs_cor:NetSales"


def test_jgaap_equity_is_derived(jgaap):
    assert jgaap.financials["total_equity"] == 800_000_000 - 30_000_000 - 10_000_000
    assert "NetAssets" in jgaap.provenance["total_equity"]


def test_debt_sum_takes_first_alias_and_skips_dashes(jgaap):
    # ShortTermBorrowings (40m) wins over the old ShortTermLoansPayable alias;
    # current bonds 10m + bonds 100m + long-term borrowings 50m; lease is "－"
    assert jgaap.financials["total_debt"] == 200_000_000
    assert "ShortTermLoansPayable" not in jgaap.provenance["total_debt"]


def test_shares_outstanding_uses_member_fallback(jgaap):
    assert jgaap.financials["shares_outstanding"] == 1_000_000 - 50_000
    assert jgaap.financials["non_controlling_interests"] == 30_000_000


def test_ifrs_units_negatives_and_missing(ifrs):
    f = ifrs.financials
    assert ifrs.accounting == "IFRS"
    assert f["revenue"] == 5_000_000_000           # 百万円 scaled to yen
    assert f["net_income"] == -100_000_000         # △ means negative
    assert f["total_debt"] == 1_100_000_000        # CL + NCL borrowings + lease
    assert f["d_and_a"] is None and f["ebitda"] is None
    assert "d_and_a_missing" in ifrs.flags
    assert "treasury_shares_missing" in ifrs.flags
    assert f["shares_outstanding"] == 2_000_000


def test_missing_everything_degrades():
    p = ps.parse_facts([])
    assert all(v is None for k, v in p.financials.items() if k != "non_controlling_interests")
    assert {"debt_missing", "shares_missing", "nci_assumed_zero", "revenue_missing"} <= set(p.flags)


def test_accounting_detected_from_prefix_without_dei():
    facts = [ps.Fact("jpigp_cor:RevenueIFRS", "CurrentYearDuration", "円", "1")]
    assert ps.detect_accounting(ps.FactIndex(facts), ps.load_elements()) == "IFRS"

HEADER = "要素ID\t項目名\tコンテキストID\t相対年度\t連結・個別\t期間・時点\tユニットID\t単位\t値\n"


def synthetic_zip(rows):
    """rows = [(element, label, context, unit, value)] -> a type=5-like zip."""
    body = HEADER + "".join(f"{e}\t{l}\t{c}\t当期\t連結\t期間\tJPY\t{u}\t{v}\n" for e, l, c, u, v in rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("XBRL_TO_CSV/jpcrp030000-asr-001_SYNTHETIC.csv", body.encode("utf-16"))
    return buf.getvalue()


BASE_IFRS = [
    ("jpdei_cor:AccountingStandardsDEI", "会計基準", "FilingDateInstant", "", "IFRS"),
    ("jpigp_cor:ProfitLossAttributableToOwnersOfParentIFRS", "親会社の所有者に帰属する当期利益", "CurrentYearDuration", "円", "100"),
    ("jpigp_cor:EquityAttributableToOwnersOfParentIFRS", "親会社の所有者に帰属する持分", "CurrentYearInstant", "円", "1000"),
    ("jpigp_cor:CashAndCashEquivalentsIFRS", "現金及び現金同等物", "CurrentYearInstant", "円", "50"),
]


def test_extension_revenue_and_british_da_and_pattern_debt():
    z = synthetic_zip(BASE_IFRS + [
        # company extension element, like Toyota's "Sales revenues"
        ("jpcrp030000-asr_E99999-000:SalesRevenuesIFRS", "営業収益合計", "CurrentYearDuration", "円", "3000"),
        ("jpigp_cor:OperatingProfitLossIFRS", "営業利益", "CurrentYearDuration", "円", "300"),
        ("jpigp_cor:DepreciationAndAmortisationOpeCFIFRS", "減価償却費及び償却費", "CurrentYearDuration", "円", "120"),
        ("jpigp_cor:ShortTermDebtCLIFRS", "短期有利子負債", "CurrentYearInstant", "円", "40"),
        ("jpcrp030000-asr_E99999-000:LongTermDebtNCLIFRS", "長期有利子負債", "CurrentYearInstant", "円", "60"),
        ("jpigp_cor:TradeAndOtherPayablesCLIFRS", "営業債務", "CurrentYearInstant", "円", "999"),  # not debt
        ("jpigp_cor:LeaseLiabilitiesNCLIFRS", "リース負債", "CurrentYearInstant", "円", "5"),
    ])
    p = ps.parse_zip(z)
    f = p.financials
    assert f["revenue"] == 3000 and "revenue_via_pattern" in p.flags
    assert p.provenance["revenue"].endswith(":SalesRevenuesIFRS")
    assert f["d_and_a"] == 120 and f["ebitda"] == 420
    assert f["total_debt"] == 105                   # 40 + 60 + 5, trade payables excluded
    assert "debt_leases_only" not in p.flags


def test_leases_only_and_operating_income_not_presented_flags():
    z = synthetic_zip(BASE_IFRS + [
        ("jpigp_cor:RevenueIFRS", "収益", "CurrentYearDuration", "円", "3000"),
        ("jpigp_cor:LeaseLiabilitiesCLIFRS", "リース負債", "CurrentYearInstant", "円", "5"),
        ("jpigp_cor:LeaseLiabilitiesNCLIFRS", "リース負債", "CurrentYearInstant", "円", "7"),
    ])
    p = ps.parse_zip(z)
    assert p.financials["total_debt"] == 12
    assert "debt_leases_only" in p.flags
    assert "operating_income_not_presented" in p.flags   # trading-house style P&L
    assert p.financials["ebitda"] is None


def test_impairment_inclusive_da_is_flagged():
    z = synthetic_zip(BASE_IFRS + [
        ("jpigp_cor:RevenueIFRS", "収益", "CurrentYearDuration", "円", "3000"),
        ("jpigp_cor:OperatingProfitLossIFRS", "営業利益", "CurrentYearDuration", "円", "300"),
        ("jpigp_cor:DepreciationAmortizationAndImpairmentLossOpeCFIFRS", "減価償却費、償却費及び減損損失",
         "CurrentYearDuration", "円", "150"),
    ])
    p = ps.parse_zip(z)
    assert p.financials["d_and_a"] == 150 and "d_and_a_includes_impairment" in p.flags


def test_dump_elements_keeps_relevant_current_year_rows():
    z = synthetic_zip(BASE_IFRS + [
        ("jpigp_cor:BorrowingsCLIFRS", "借入金", "CurrentYearInstant", "円", "40"),
        ("jpigp_cor:BorrowingsCLIFRS", "借入金", "Prior1YearInstant", "円", "30"),
        ("jpigp_cor:IncomeTaxExpenseIFRS", "法人所得税費用", "CurrentYearDuration", "円", "9"),
    ])
    tsv = ps.dump_zip(z)
    lines = tsv.strip().split("\n")
    assert lines[0] == "element_id\tlabel\tcontext\tunit\tvalue"
    assert "jpigp_cor:BorrowingsCLIFRS\t借入金\tCurrentYearInstant\t円\t40" in lines
    assert not any("Prior1Year" in l for l in lines)
    assert not any("IncomeTax" in l for l in lines)

def test_combined_borrowings_and_leases_not_double_counted():
    E = "jpcrp030000-asr_E99999-000:"
    def fact(el, v, ctx="CurrentYearInstant"):
        return ps.Fact(element=el, context=ctx, unit="JPY", raw=str(v))
    facts = [
        fact("jpigp_cor:RevenueIFRS", 1000, "CurrentYearDuration"),
        fact(E + "BondsBorrowingsAndLeaseLiabilitiesCLIFRS", 100),
        fact(E + "BondsBorrowingsAndLeaseLiabilitiesNCLIFRS", 200),
        fact("jpigp_cor:LeaseLiabilitiesCLIFRS", 30),
        fact("jpigp_cor:LeaseLiabilitiesNCLIFRS", 40),
    ]
    p = ps.parse_facts(facts)
    assert p.financials["total_debt"] == 300


# -- kaze additions -----------------------------------------------------------------
def test_packaged_elements_load_and_custom_cfg_is_injectable(tmp_path):
    cfg = ps.load_elements()
    assert "metrics" in cfg and "debt_components" in cfg
    custom = dict(cfg, metrics={**cfg["metrics"], "revenue": {"period": "duration",
                                                               "candidates": ["x:NothingMatches"]}})
    p = ps.parse_zip(zip_of("SYNTHETIC_jgaap_jpcrp.csv"), custom)
    assert p.financials["revenue"] is None and "revenue_missing" in p.flags


def test_split_factor_only_counts_splits_after_fy_end():
    splits = [("2025-10-01", 2.0), ("2026-10-01", 4.0)]
    assert ke.split_factor(splits, "2026-03-31") == 4.0
    assert ke.split_factor(splits, "2025-03-31") == 8.0
    assert ke.split_factor([], "2026-03-31") == 1.0
    assert ke.split_factor(splits, None) == 1.0
