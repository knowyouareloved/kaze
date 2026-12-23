"""Minimal EDINET API v2 client: filing lists by date, and the XBRL-to-CSV zip
for one document, plus incremental discovery of each company's latest annual
report. The API key comes from the EDINET_API_KEY environment variable (or an
explicit argument) and is scrubbed from anything that could be logged.

Extracted from github.com/knowyouareloved/tokyo-comps (MIT, same author)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import cast

import requests

from kaze import files, net
from kaze.errors import KazeError

BASE = "https://api.edinet-fsa.go.jp/api/v2"
ANNUAL_REPORT = "120"       # 有価証券報告書
ANNUAL_REPORT_AMENDED = "130"  # 訂正有価証券報告書

_ANY_FAILURE = frozenset(range(300, 600))
_KEY_RE = re.compile(r"(Subscription-Key=)[^&\s'\"]+", re.IGNORECASE)


class EdinetError(KazeError, RuntimeError):
    """Any EDINET failure. Messages never contain the API key."""


def sec_code(code: str) -> str:
    """EDINET `secCode` for a TSE code: the 4-character code plus a trailing
    "0". TSE codes can be alphanumeric since 2024 (e.g. 509A -> "509A0");
    5-character input is returned as is. Case-insensitive."""
    code = str(code).strip().upper()
    if len(code) == 5:
        return code
    if len(code) != 4 or not code.isalnum():
        raise ValueError(f"not a TSE code: {code!r}")
    return code + "0"


def redact(text: str, key: str | None = None) -> str:
    """Remove the API key from a URL or message."""
    text = _KEY_RE.sub(r"\1***", str(text))
    if key:
        text = text.replace(key, "***")
    return text


class Edinet:
    def __init__(self, key: str | None = None, cache_dir: str | Path = "cache",
                 session: requests.Session | None = None, min_interval: float = 1.0,
                 retries: int = 4, today: dt.date | None = None):
        self.key = key if key is not None else os.environ.get("EDINET_API_KEY", "")
        if not self.key:
            raise EdinetError("EDINET_API_KEY is not set. Get a free key at "
                              "https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1")
        self.cache = Path(cache_dir)
        self.s = session or requests.Session()
        self.min_interval = min_interval
        self.retries = retries
        # the statuses EDINET may recover from: everything but a wrong request or key
        retry = net.Retry(attempts=retries, statuses=_ANY_FAILURE - {400, 401, 403, 404})
        self._client = net.Client(self.s, pause=min_interval, retry=retry, headers={},
                                  redact=lambda text: redact(text, self.key))
        self.today = today or dt.date.today()

    # -- HTTP ---------------------------------------------------------------
    def _get(self, url: str, params: dict) -> requests.Response:
        params = {**params, "Subscription-Key": self.key}
        try:
            r = self._client.get(url, timeout=60, params=params)
        except net.FetchError as e:
            # `from None`: the original error's text can hold the url with the key in it
            raise EdinetError(redact(f"EDINET request failed ({e}): {url}", self.key)) from None
        if r.status_code != 200:
            raise EdinetError(redact(f"EDINET request failed (HTTP {r.status_code}): {url}", self.key))
        return cast(requests.Response, r)

    def documents(self, date: dt.date) -> list[dict]:
        """All filings submitted on `date`. Days older than 2 days are cached."""
        path = self.cache / "lists" / f"{date.isoformat()}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        r = self._get(f"{BASE}/documents.json", {"date": date.isoformat(), "type": 2})
        body = r.json()
        meta = body.get("metadata", {})
        status = str(meta.get("status", body.get("StatusCode", "200")))
        if status != "200":
            raise EdinetError(redact(f"EDINET list error for {date}: {meta.get('message') or body}", self.key))
        results = body.get("results") or []
        if (self.today - date).days > 2:
            files.write_atomic(path, json.dumps(results, ensure_ascii=False).encode("utf-8"))
        return results

    def csv_zip(self, doc_id: str) -> bytes:
        """The type=5 (XBRL-to-CSV) zip for one document, cached on disk."""
        path = self.cache / "docs" / f"{doc_id}.zip"
        if path.exists():
            return path.read_bytes()
        r = self._get(f"{BASE}/documents/{doc_id}", {"type": 5})
        if "zip" not in r.headers.get("Content-Type", "zip") and r.content[:2] != b"PK":
            raise EdinetError(redact(f"EDINET returned no zip for {doc_id}: {r.text[:200]}", self.key))
        files.write_atomic(path, r.content)
        return r.content


# -- filing discovery -------------------------------------------------------
STATE_SCHEMA = 2


def _rank(rec: dict) -> tuple:
    # latest fiscal period first, then the later filing
    return (rec.get("period_end") or "", rec["filing_date"], rec["doc_id"])


def choose(original: dict | None, amendment: dict | None) -> dict | None:
    """The filing to parse for one company. An amendment (130) never replaces an
    original annual report (120): amendments are partial re-filings and are
    often for an older fiscal year. It is used only when no original exists."""
    return original or amendment


def _migrate(state: dict, log=print) -> dict:
    """Old states kept one record per company, so an amendment could clobber
    the original. Start those over (cached day lists make the rescan cheap)."""
    if state.get("schema") == STATE_SCHEMA:
        return state
    if state:
        log("  filings.json predates schema 2: rescanning the full window")
    return {"schema": STATE_SCHEMA, "originals": {}, "amendments": {}, "filings": {}}


def scan_filings(client: Edinet, codes: list[str], state: dict, max_days: int = 400,
                 log=print, doc_types: tuple[str, str] = (ANNUAL_REPORT, ANNUAL_REPORT_AMENDED)) -> dict:
    """Update `state` (contents of data/filings.json) with the latest annual
    report per TSE code (4 characters, alphanumeric allowed), scanning only
    days not scanned before. `doc_types` = (original, amendment) docTypeCodes;
    the default is the annual securities report (120/130).

    state = {"schema": 2, "scanned_through": "YYYY-MM-DD",
             "originals": {code: rec}, "amendments": {code: rec},
             "filings": {code: rec}}   # filings = the one chosen for parsing
    """
    state = _migrate(state, log)
    today = client.today
    floor = today - dt.timedelta(days=max_days)
    scanned = state.get("scanned_through")
    start = max(floor, dt.date.fromisoformat(scanned) + dt.timedelta(days=1)) if scanned else floor
    # re-check the last 2 days every run: same-day lists can still grow
    if scanned:
        start = min(start, dt.date.fromisoformat(scanned) - dt.timedelta(days=1))
        start = max(start, floor)
    wanted = {sec_code(c): str(c).strip().upper() for c in codes}
    original_type, amended_type = doc_types
    originals = state.setdefault("originals", {})
    amendments = state.setdefault("amendments", {})
    day, n = start, 0
    while day <= today:
        for doc in client.documents(day):
            sec = (doc.get("secCode") or "").strip().upper()
            if sec not in wanted or doc.get("docTypeCode") not in (original_type, amended_type):
                continue
            if str(doc.get("withdrawalStatus", "0")) != "0":
                continue
            rec = {
                "doc_id": doc["docID"],
                "doc_type": doc["docTypeCode"],
                "edinet_code": doc.get("edinetCode"),
                "filer_name": doc.get("filerName"),
                "filing_date": (doc.get("submitDateTime") or day.isoformat())[:10],
                "period_end": doc.get("periodEnd"),
                "csv": str(doc.get("csvFlag", "1")) == "1",
            }
            code = wanted[sec]
            bucket = originals if rec["doc_type"] == original_type else amendments
            old = bucket.get(code)
            if old is None or _rank(rec) > _rank(old):
                bucket[code] = rec
        day += dt.timedelta(days=1)
        n += 1
        if n % 50 == 0:
            log(f"  scanned {n} days (up to {day - dt.timedelta(days=1)})")
    state["filings"] = {c: choose(originals.get(c), amendments.get(c))
                        for c in sorted(set(originals) | set(amendments))}
    state["scanned_through"] = today.isoformat()
    state["schema"] = STATE_SCHEMA
    return state
