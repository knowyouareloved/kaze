"""kaze.edinet — read Japanese annual reports (有価証券報告書) from EDINET.

Extracted from github.com/knowyouareloved/tokyo-comps (MIT, same author) so
every kaze layer can reuse it. Nothing here knows about a particular universe,
output path or website: callers pass codes, cache folders and state in.

Public API
----------
Client (network; key from the ``EDINET_API_KEY`` env var or ``key=``):
    Edinet(key=None, cache_dir="cache", session=None, min_interval=1.0,
           retries=4, today=None)
        .documents(date) -> list[dict]      filings submitted on one day (cached)
        .csv_zip(doc_id) -> bytes            XBRL-to-CSV zip (type=5, cached)
    scan_filings(client, codes, state, max_days=400, log=print,
                 doc_types=("120", "130")) -> state
        incremental search for each code's latest annual report; an
        amendment (130) never replaces an original (120)
    sec_code("509A") -> "509A0"              TSE code -> EDINET secCode
    redact(text, key=None) -> str            strip the key from URLs/messages
    EdinetError

Parser (offline):
    parse_zip(zip_bytes, cfg=None) -> Parsed
    parse_facts(facts, cfg=None) -> Parsed
        Parsed.financials: revenue, operating_income, d_and_a, ebitda,
            net_income, total_equity, cash, total_debt,
            non_controlling_interests, shares_outstanding (yen / shares)
        Parsed.provenance: metric -> XBRL element it came from
        Parsed.flags: anything estimated, missing or suspicious
        Parsed.accounting ("JGAAP" | "IFRS" | "USGAAP"), Parsed.fiscal_year_end
    read_zip(zip_bytes) / read_csv_bytes(csv_bytes) -> list[Fact]
    load_elements(path=None) -> dict        the element mapping (elements.yaml)
    dump_zip(zip_bytes) -> str              TSV of relevant raw facts, for
                                            fixing the mapping without EDINET

Helpers:
    split_factor(splits, since) -> float     scale FY-end shares for later splits
"""
from .client import (ANNUAL_REPORT, ANNUAL_REPORT_AMENDED, BASE, Edinet, EdinetError,
                     choose, redact, scan_filings, sec_code)
from .parse import (ELEMENTS_PATH, Fact, FactIndex, Parsed, detect_accounting, dump_elements,
                    dump_zip, load_elements, parse_facts, parse_zip, read_csv_bytes, read_zip)
from .shares import split_factor

__all__ = [
    "ANNUAL_REPORT", "ANNUAL_REPORT_AMENDED", "BASE", "Edinet", "EdinetError", "choose",
    "redact", "scan_filings", "sec_code",
    "ELEMENTS_PATH", "Fact", "FactIndex", "Parsed", "detect_accounting", "dump_elements",
    "dump_zip", "load_elements", "parse_facts", "parse_zip", "read_csv_bytes", "read_zip",
    "split_factor",
]
