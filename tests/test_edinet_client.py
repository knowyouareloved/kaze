"""kaze.edinet client tests (ported from tokyo-comps). All inputs are SYNTHETIC;
no network."""
import datetime as dt
import json
from pathlib import Path

import pytest

from kaze.edinet import client as ed

FX = Path(__file__).parent / "fixtures" / "edinet"


def test_key_required(monkeypatch):
    monkeypatch.delenv("EDINET_API_KEY", raising=False)
    with pytest.raises(ed.EdinetError, match="EDINET_API_KEY"):
        ed.Edinet()


def test_key_redacted_in_errors(tmp_path):
    class Resp:
        status_code = 500
    class Sess:
        def get(self, url, params=None, timeout=None):
            return Resp()
    c = ed.Edinet(key="TOPSECRET123", cache_dir=tmp_path, session=Sess(), retries=2, min_interval=0)
    with pytest.raises(ed.EdinetError) as e:
        c.documents(dt.date(2026, 6, 18))
    assert "TOPSECRET123" not in str(e.value)
    assert ed.redact("https://x?a=1&Subscription-Key=abc&b=2") == "https://x?a=1&Subscription-Key=***&b=2"


class ScanClient(ed.Edinet):
    def __init__(self, today, tmp):
        super().__init__(key="k", cache_dir=tmp, today=today)
        self.calls = []
        self.page = json.loads((FX / "SYNTHETIC_documents.json").read_text())["results"]

    def documents(self, date):
        self.calls.append(date)
        return self.page if date == dt.date(2026, 6, 18) else []


def test_scan_finds_annual_report_and_is_incremental(tmp_path):
    c = ScanClient(dt.date(2026, 7, 1), tmp_path)
    state = ed.scan_filings(c, ["7203", "6758"], {}, max_days=20, log=lambda *a: None)
    f = state["filings"]["7203"]
    assert f["doc_id"] == "S100SYN1" and f["doc_type"] == "120" and f["filing_date"] == "2026-06-18"
    assert "6758" not in state["filings"]
    assert len(c.calls) == 21 and state["scanned_through"] == "2026-07-01"

    c2 = ScanClient(dt.date(2026, 7, 5), tmp_path)
    ed.scan_filings(c2, ["7203"], state, max_days=20, log=lambda *a: None)
    assert c2.calls[0] == dt.date(2026, 6, 30)   # re-checks 1 day back, not the whole window
    assert len(c2.calls) == 6
    assert state["filings"]["7203"]["doc_id"] == "S100SYN1"


def _doc(doc_id, typ, submitted, period_end):
    return {"docID": doc_id, "secCode": "72610", "docTypeCode": typ, "edinetCode": "E99992",
            "filerName": "SYNTHETIC Mazda-like", "submitDateTime": submitted,
            "periodEnd": period_end, "csvFlag": "1", "withdrawalStatus": "0"}


class DaysClient(ed.Edinet):
    """SYNTHETIC filing lists keyed by date."""
    def __init__(self, today, tmp, pages):
        super().__init__(key="k", cache_dir=tmp, today=today)
        self.pages = pages

    def documents(self, date):
        return self.pages.get(date, [])


def test_amendment_never_replaces_original(tmp_path):
    # reproduces the real Mazda/Subaru bug: the original FY2026 report (120) is
    # filed in June, then a later 130 amendment for an OLD fiscal year with no
    # periodEnd arrives in December. The original must still be the one used.
    pages = {
        dt.date(2026, 6, 25): [_doc("S100ORIG", "120", "2026-06-25 15:00", "2026-03-31")],
        dt.date(2026, 12, 4): [_doc("S100AMND", "130", "2026-12-04 10:00", None)],
    }
    c = DaysClient(dt.date(2026, 12, 5), tmp_path, pages)
    state = ed.scan_filings(c, ["7261"], {}, max_days=400, log=lambda *a: None)
    assert state["filings"]["7261"]["doc_id"] == "S100ORIG"
    assert state["originals"]["7261"]["doc_id"] == "S100ORIG"
    assert state["amendments"]["7261"]["doc_id"] == "S100AMND"
    # an incremental run that sees only the amendment day must not clobber it
    state = ed.scan_filings(DaysClient(dt.date(2026, 12, 6), tmp_path, pages), ["7261"], state,
                            max_days=400, log=lambda *a: None)
    assert state["filings"]["7261"]["doc_id"] == "S100ORIG"


def test_amendment_used_only_without_original(tmp_path):
    pages = {dt.date(2026, 7, 1): [_doc("S100AMND", "130", "2026-07-01 10:00", "2026-03-31")]}
    state = ed.scan_filings(DaysClient(dt.date(2026, 7, 2), tmp_path, pages), ["7261"], {},
                            max_days=30, log=lambda *a: None)
    assert state["filings"]["7261"]["doc_id"] == "S100AMND"


def test_latest_original_wins_and_old_state_is_migrated(tmp_path):
    pages = {
        dt.date(2025, 6, 20): [_doc("S100FY25", "120", "2025-06-20 15:00", "2025-03-31")],
        dt.date(2026, 6, 20): [_doc("S100FY26", "120", "2026-06-20 15:00", "2026-03-31")],
    }
    old_state = {"filings": {"7261": {"doc_id": "S100AMND", "doc_type": "130"}},
                 "scanned_through": "2026-12-04"}       # schema 1: forces a full rescan
    state = ed.scan_filings(DaysClient(dt.date(2026, 12, 5), tmp_path, pages), ["7261"], old_state,
                            max_days=600, log=lambda *a: None)
    assert state["schema"] == 2
    assert state["filings"]["7261"]["doc_id"] == "S100FY26"


def test_documents_cache(tmp_path):
    class Resp:
        status_code = 200
        def json(self):
            return {"metadata": {"status": "200"}, "results": [{"docID": "A"}]}
    class Sess:
        n = 0
        def get(self, url, params=None, timeout=None):
            Sess.n += 1
            assert params["Subscription-Key"] == "k"
            return Resp()
    c = ed.Edinet(key="k", cache_dir=tmp_path, session=Sess(), min_interval=0, today=dt.date(2026, 7, 1))
    c.documents(dt.date(2026, 6, 1)); c.documents(dt.date(2026, 6, 1))
    assert Sess.n == 1                      # old day served from cache
    c.documents(dt.date(2026, 7, 1)); c.documents(dt.date(2026, 7, 1))
    assert Sess.n == 3                      # today's list is never cached


# -- kaze additions -----------------------------------------------------------------
@pytest.mark.parametrize("code,want", [("7203", "72030"), ("509A", "509A0"), ("509a", "509A0"),
                                       ("72030", "72030"), (" 9282 ", "92820")])
def test_sec_code_handles_alphanumeric_tse_codes(code, want):
    assert ed.sec_code(code) == want


@pytest.mark.parametrize("bad", ["", "123", "AB-1", "1234567"])
def test_sec_code_rejects_garbage(bad):
    with pytest.raises(ValueError):
        ed.sec_code(bad)


def test_scan_matches_alphanumeric_code(tmp_path):
    # SYNTHETIC: an infrastructure fund with a 2024-style alphanumeric code
    doc = {"docID": "S100FUND", "secCode": "509A0", "docTypeCode": "120", "edinetCode": "E99993",
           "filerName": "SYNTHETIC Green Fund", "submitDateTime": "2026-09-28 15:00",
           "periodEnd": "2026-06-30", "csvFlag": "1", "withdrawalStatus": "0"}
    c = DaysClient(dt.date(2026, 10, 1), tmp_path, {dt.date(2026, 9, 28): [doc]})
    state = ed.scan_filings(c, ["509A"], {}, max_days=10, log=lambda *a: None)
    assert state["filings"]["509A"]["doc_id"] == "S100FUND"


def test_scan_doc_types_are_configurable(tmp_path):
    doc = {"docID": "S100Q", "secCode": "72030", "docTypeCode": "140", "edinetCode": "E99991",
           "filerName": "SYNTHETIC", "submitDateTime": "2026-08-10 15:00",
           "periodEnd": "2026-06-30", "csvFlag": "1", "withdrawalStatus": "0"}
    pages = {dt.date(2026, 8, 10): [doc]}
    c = DaysClient(dt.date(2026, 8, 12), tmp_path, pages)
    assert ed.scan_filings(c, ["7203"], {}, max_days=5, log=lambda *a: None)["filings"] == {}
    state = ed.scan_filings(DaysClient(dt.date(2026, 8, 12), tmp_path, pages), ["7203"], {},
                            max_days=5, log=lambda *a: None, doc_types=("140", "150"))
    assert state["filings"]["7203"]["doc_id"] == "S100Q"


def test_public_api_is_importable():
    import kaze.edinet as ke
    for name in ke.__all__:
        assert hasattr(ke, name), name


def test_key_never_reaches_a_retry_log_or_a_network_error(tmp_path, caplog):
    """requests puts the whole url, key included, into its error text."""
    class Sess:
        def get(self, url, params=None, timeout=None):
            raise ConnectionError(f"no route to {url}?date=x&Subscription-Key={params['Subscription-Key']}")
    c = ed.Edinet(key="TOPSECRET123", cache_dir=tmp_path, session=Sess(), retries=3)
    with pytest.raises(ed.EdinetError, match="Subscription-Key=\\*\\*\\*") as e:
        c.documents(dt.date(2026, 6, 18))
    assert len(caplog.records) == 2 and "trying again" in caplog.text
    assert "TOPSECRET123" not in caplog.text + str(e.value)


def test_a_throttled_list_is_asked_again_and_a_wrong_key_is_not(tmp_path):
    class Sess:
        def __init__(self, *codes):
            self.codes, self.n = list(codes), 0
        def get(self, url, params=None, timeout=None):
            code = self.codes[min(self.n, len(self.codes) - 1)]
            self.n += 1
            class Resp:
                status_code = code
                def json(self):
                    return {"metadata": {"status": "200"}, "results": []}
            return Resp()
    busy = Sess(429, 500, 200)
    c = ed.Edinet(key="k", cache_dir=tmp_path, session=busy, today=dt.date(2026, 6, 18))
    assert c.documents(dt.date(2026, 6, 18)) == [] and busy.n == 3
    wrong = Sess(401)
    with pytest.raises(ed.EdinetError, match="HTTP 401"):
        ed.Edinet(key="k", cache_dir=tmp_path, session=wrong).documents(dt.date(2026, 6, 18))
    assert wrong.n == 1
