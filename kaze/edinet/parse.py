"""Parse EDINET "XBRL to CSV" files (UTF-16, tab-separated) into a standard set
of company metrics, recording which XBRL element each number came from.

Extracted from github.com/knowyouareloved/tokyo-comps (MIT, same author).
The element mapping lives in elements.yaml next to this file; pass your own
`cfg` (a dict in the same shape) to parse_facts/parse_zip to override it."""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ELEMENTS_PATH = Path(__file__).with_name("elements.yaml")

# Column names as EDINET writes them. Matched loosely (prefix) because the
# exact header text has varied slightly between releases.
COLS = {
    "element": "要素ID",
    "label": "項目名",
    "context": "コンテキストID",
    "unit": "単位",
    "value": "値",
}

UNIT_SCALE = {"円": 1, "千円": 1_000, "百万円": 1_000_000, "十億円": 1_000_000_000}


def load_elements(path: str | Path | None = None) -> dict:
    """Load an element mapping (defaults to the packaged elements.yaml)."""
    with open(path or ELEMENTS_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@dataclass
class Fact:
    element: str
    context: str
    unit: str
    raw: str
    label: str = ""

    @property
    def local(self) -> str:
        """Element name without its namespace prefix, so company extension
        elements (e.g. jpcrp030000-asr_E02144-000:SalesRevenuesIFRS) can be
        matched by name."""
        return self.element.split(":", 1)[-1]

    def number(self) -> float | None:
        text = self.raw.strip().replace(",", "")
        if text in ("", "-", "－", "―", "—"):
            return None
        neg = text.startswith(("△", "▲"))
        text = text.lstrip("△▲")
        try:
            val = float(text)
        except ValueError:
            return None
        if "_" in text or not math.isfinite(val):  # float() reads "1_000", "nan" and "inf"; a filing doesn't say that
            return None
        val *= UNIT_SCALE.get(self.unit.strip(), 1)
        return -val if neg else val


def _decode(data: bytes) -> str:
    """UTF-16 when the file starts with its byte-order mark, as EDINET's do.
    Without one, UTF-8 first: UTF-8 text of an even length also "decodes" as
    UTF-16, into nonsense, while real UTF-16 Japanese is never valid UTF-8."""
    marked = data[:2] in (b"\xff\xfe", b"\xfe\xff")
    for enc in ("utf-16",) if marked else ("utf-8-sig", "utf-16-le"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("could not decode EDINET CSV")


def read_csv_bytes(data: bytes) -> list[Fact]:
    """Decode one EDINET CSV (UTF-16 with BOM, tab-separated)."""
    text = _decode(data)
    reader = csv.reader(io.StringIO(text), delimiter="\t")
    rows = list(reader)
    if not rows:
        return []
    header = [h.strip().strip('"') for h in rows[0]]

    def col(name: str) -> int:
        want = COLS[name]
        for i, h in enumerate(header):
            if h.startswith(want):
                return i
        raise ValueError(f"column {want} missing in EDINET CSV header: {header}")

    ie, ic, iu, iv = col("element"), col("context"), col("unit"), col("value")
    il: int | None
    try:
        il = col("label")
    except ValueError:
        il = None
    facts = []
    for r in rows[1:]:
        if len(r) <= max(ie, ic, iu, iv):
            continue
        label = r[il].strip() if il is not None and len(r) > il else ""
        facts.append(Fact(r[ie].strip(), r[ic].strip(), r[iu].strip(), r[iv], label))
    return facts


def read_zip(data: bytes) -> list[Fact]:
    """Facts from the main annual-report CSV(s) inside a type=5 download.
    Audit-report CSVs (jpaud-*) are skipped."""
    facts: list[Fact] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        main = [n for n in names if Path(n).name.startswith("jpcrp")] or names
        for n in sorted(main):
            facts.extend(read_csv_bytes(zf.read(n)))
    return facts


@dataclass
class Parsed:
    accounting: str
    fiscal_year_end: str | None
    financials: dict
    provenance: dict
    flags: list = field(default_factory=list)


class FactIndex:
    def __init__(self, facts: list[Fact]):
        self.by_element: dict[str, list[Fact]] = {}
        for f in facts:
            self.by_element.setdefault(f.element, []).append(f)

    def get(self, element: str, contexts: list[str], allow_members: bool = False) -> float | None:
        """First numeric value of `element` in the given contexts, consolidated first."""
        facts = self.by_element.get(element, [])
        for ctx in contexts:  # exact consolidated context first
            for f in facts:
                if f.context == ctx and f.number() is not None:
                    return f.number()
        if allow_members:
            for ctx in contexts:
                for f in facts:
                    if f.context.startswith(ctx + "_") and "NonConsolidated" not in f.context \
                            and f.number() is not None:
                        return f.number()
            for ctx in contexts:  # last resort: parent-company-only figure
                for f in facts:
                    if f.context.startswith(ctx) and f.number() is not None:
                        return f.number()
        return None

    def find(self, candidate: str, contexts: list[str]) -> tuple[float, str] | tuple[None, None]:
        """Value and the element it came from. `candidate` is either an exact
        element ID or "re:<regex>" matched against the element's local name
        in any namespace (standard taxonomies first, then company extensions)."""
        if not candidate.startswith("re:"):
            v = self.get(candidate, contexts)
            return (v, candidate) if v is not None else (None, None)
        rx = re.compile(candidate[3:])
        names = [e for e in self.by_element if rx.search(e.split(":", 1)[-1])]
        names.sort(key=lambda e: (not e.split(":", 1)[0].endswith("_cor"), e))
        for e in names:
            v = self.get(e, contexts)
            if v is not None:
                return v, e
        return None, None

    def any_local(self, rx: str, contexts: list[str]) -> bool:
        r = re.compile(rx)
        return any(r.search(e.split(":", 1)[-1]) and self.get(e, contexts) is not None
                   for e in self.by_element)

    def text(self, element: str) -> str | None:
        for f in self.by_element.get(element, []):
            if f.raw.strip():
                return f.raw.strip()
        return None

    def has_prefix(self, prefix: str) -> bool:
        return any(e.startswith(prefix) for e in self.by_element)


def detect_accounting(idx: FactIndex, cfg: dict) -> str:
    raw = (idx.text(cfg["dei"]["accounting_standard"]) or "").lower()
    if "ifrs" in raw:
        return "IFRS"
    if "us" in raw:
        return "USGAAP"
    if "japan" in raw or "日本" in raw:
        return "JGAAP"
    if idx.has_prefix("jpigp_cor:"):
        return "IFRS"
    if any("USGAAP" in e for e in idx.by_element):
        return "USGAAP"
    return "JGAAP"


def parse_facts(facts: list[Fact], cfg: dict | None = None) -> Parsed:
    """Map raw facts to the standard metrics, with provenance and flags."""
    cfg = cfg or load_elements()
    idx = FactIndex(facts)
    fin: dict = {}
    prov: dict = {}
    flags: list[str] = []
    ctx = {"duration": cfg["duration_contexts"], "instant": cfg["instant_contexts"]}

    for metric, spec in cfg["metrics"].items():
        fin[metric] = None
        for cand in spec["candidates"]:
            v, el = idx.find(cand, ctx[spec["period"]])
            if v is not None and el is not None:
                fin[metric] = v
                prov[metric] = el
                if "SummaryOfBusinessResults" in el:
                    flags.append(f"{metric}_from_summary")
                if cand.startswith("re:"):
                    flags.append(f"{metric}_via_pattern")
                if metric == "d_and_a" and "Impairment" in el:
                    flags.append("d_and_a_includes_impairment")
                break

    # Japanese GAAP owners' equity = net assets - NCI - stock acquisition rights
    if fin["total_equity"] is None:
        je = cfg["jgaap_equity"]
        na = idx.get(je["net_assets"], ctx["instant"])
        if na is not None:
            nci = idx.get(je["non_controlling"], ctx["instant"]) or 0
            sr = idx.get(je["subscription_rights"], ctx["instant"]) or 0
            fin["total_equity"] = na - nci - sr
            prov["total_equity"] = f"{je['net_assets']} - {je['non_controlling']} - {je['subscription_rights']}"

    # Debt: sum of components, first alias per component
    total = 0.0
    parts: list[str] = []
    comps: list[str] = []
    combined = False
    for comp, aliases in cfg["debt_components"].items():
        if comp.startswith("lease") and combined:
            continue  # already inside a combined borrowings+leases line
        for cand in aliases:
            v, el = idx.find(cand, ctx["instant"])
            if v is not None and el is not None:
                total += v
                parts.append(el)
                comps.append(comp)
                if comp.startswith("combined_incl_leases"):
                    combined = True
                if cand.startswith("re:"):
                    flags.append(f"debt_{comp}_via_pattern")
                break
    fin["total_debt"] = total if parts else None
    prov["total_debt"] = " + ".join(parts) if parts else None
    if not parts:
        flags.append("debt_missing")
    elif all(c.startswith("lease") for c in comps):
        # only lease liabilities were found: borrowings/bonds are almost
        # certainly tagged under a name we don't map yet
        flags.append("debt_leases_only")

    # Shares outstanding = issued - treasury
    sh = cfg["shares"]
    issued = treasury = None
    for el in sh["issued"]:
        issued = idx.get(el, sh["contexts"], allow_members=True)
        if issued is not None:
            prov["shares_issued"] = el
            break
    for el in sh["treasury"]:
        treasury = idx.get(el, sh["contexts"], allow_members=True)
        if treasury is not None:
            prov["treasury_shares"] = el
            break
    if issued is None:
        fin["shares_outstanding"] = None
        flags.append("shares_missing")
    else:
        if treasury is None:
            flags.append("treasury_shares_missing")
        fin["shares_outstanding"] = issued - (treasury or 0)
        prov["shares_outstanding"] = "shares_issued - treasury_shares"
        if treasury is not None and not (0.5 * issued <= fin["shares_outstanding"] <= issued):
            flags.append("shares_outstanding_suspicious")

    if fin["non_controlling_interests"] is None:
        fin["non_controlling_interests"] = 0.0
        flags.append("nci_assumed_zero")

    for m in ("revenue", "operating_income", "d_and_a", "net_income", "total_equity", "cash"):
        if fin.get(m) is None:
            flags.append(f"{m}_missing")
    if fin.get("operating_income") is None and \
            not idx.any_local(r"Operating(Profit|Income)", ctx["duration"]):
        # e.g. the sogo shosha: their IFRS income statement has no operating
        # profit line at all, so EV/EBITDA is genuinely not measurable
        flags.append("operating_income_not_presented")

    if fin.get("operating_income") is not None and fin.get("d_and_a") is not None:
        fin["ebitda"] = fin["operating_income"] + fin["d_and_a"]
        prov["ebitda"] = "operating_income + d_and_a"
    else:
        fin["ebitda"] = None

    order = ["revenue", "operating_income", "d_and_a", "ebitda", "net_income", "total_equity",
             "cash", "total_debt", "non_controlling_interests", "shares_outstanding"]
    fin = {k: fin.get(k) for k in order}
    return Parsed(
        accounting=detect_accounting(idx, cfg),
        fiscal_year_end=idx.text(cfg["dei"]["fiscal_year_end"]),
        financials=fin,
        provenance=prov,
        flags=flags,
    )


def parse_zip(data: bytes, cfg: dict | None = None) -> Parsed:
    """Parse a type=5 (XBRL-to-CSV) download straight from its zip bytes."""
    return parse_facts(read_zip(data), cfg)


# -- debug dump ---------------------------------------------------------------
DUMP_KEYWORDS = re.compile(
    r"revenue|sales|売上|営業収益|operating|営業利益|depreciation|amorti[sz]ation|減価償却|"
    r"borrow|借入|bond|社債|lease|リース|commercial ?paper|コマーシャル|interest-?bearing|有利子|"
    r"cash|現金|shares|株式数|自己株式|treasury|non-?controlling|非支配|equity|資本|debt|"
    r"financing|資金調達|interestbearing|liabilit|負債", re.IGNORECASE)


def dump_elements(facts: list[Fact], cfg: dict | None = None) -> str:
    """TSV of current-year facts whose element or label looks relevant: the raw
    material for fixing elements.yaml without access to EDINET."""
    cfg = cfg or load_elements()
    bases = cfg["duration_contexts"] + cfg["instant_contexts"] + ["FilingDateInstant"]
    out = ["element_id\tlabel\tcontext\tunit\tvalue"]
    seen = set()
    for f in facts:
        if not any(f.context == b or f.context.startswith(b + "_") for b in bases):
            continue
        if not (DUMP_KEYWORDS.search(f.local) or DUMP_KEYWORDS.search(f.label)):
            continue
        row = (f.element, f.label.replace("\t", " "), f.context, f.unit, f.raw.strip().replace("\t", " "))
        if row in seen:
            continue
        seen.add(row)
        out.append("\t".join(row))
    return "\n".join(out) + "\n"


def dump_zip(data: bytes, cfg: dict | None = None) -> str:
    """dump_elements() for a type=5 zip."""
    return dump_elements(read_zip(data), cfg)
