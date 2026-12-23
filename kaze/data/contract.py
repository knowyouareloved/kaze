"""The data contract (roadmap day 09): what every table `kaze.data.load()`
hands out must look like, checked on every load, failing loudly.

Day 04's `kaze.grid.parse.validate()` is a report you read; this is a gate.
`load()` runs `check()` on the rows it is about to return and raises
`ContractError` if any rule with severity "error" is broken, so a model, a
summary or the site never quietly works on a table that is wrong in shape,
type, range or arithmetic. Warnings are real quirks of the published data
(kept as published, counted, and listed in `data/CONTRACT.md`).

The rules, in five groups (`RULES` below is the list, with ids):

- schema:       exact columns in order; one type per column; area codes known;
                source_file names the same area and month as the row
- keys:         one row per (area, start); slot 0..47; start = date + 30 min × slot (JST)
- completeness: 48 slots a day (the newest provisional day of an area may
                still be filling in); no missing days inside an area's span
- ranges:       no missing values in required columns; every value finite and
                within ±100,000 MW (a kW/MW slip is ×1000); demand > 0;
                curtailment never negative; generation no lower than −50 MW;
                solar peaks around noon JST (a shifted clock moves the peak)
- totals:       generation − interconnector = supply_total within 3 MW; on
                final months supply_total = demand within 2 MW

Thresholds are choices, written down here and in `data/CONTRACT.md`: 3 MW
and 2 MW are day 04's whole-MW rounding tolerances; −50 MW and ±100,000 MW
are loose bounds well outside anything in the committed files (min solar
−2 MW, max demand 57,669 MW, both checked 2026-12-14) that still catch a
sign flip or a unit error.

A value that breaks a rule but is genuinely what the operator published is
listed in `KNOWN_EXCEPTIONS`, matched on area, slot, column **and value**,
with where it's documented. It is then a warning, not an error; if the
operator republishes a different value, it fails again.

    python -m kaze.data --check                        # check every area, exit 1 on errors
    python -m kaze.data --check --contract-report data/CONTRACT.md
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.errors import KazeError
from kaze.grid import parse as gp

SLOTS = gp.SLOTS_PER_DAY
BALANCE_MW = 3.0         # generation − interconnector vs supply_total (day 04: whole-MW rounding)
DEMAND_GAP_MW = 2.0      # supply_total vs demand on final months (day 04)
MAX_ABS_MW = 100_000.0   # no area comes near this; a kW/MW slip would (×1000)
MIN_GENERATION_MW = -50.0  # small negatives are station load, published as is
NOON_HOURS = range(10, 15)  # the hour with the most solar must start in 10:00–14:59 JST

GENERATION = ["nuclear_mw", "hydro_mw", "geothermal_mw", "biomass_mw", "solar_mw", "wind_mw"]
OPTIONAL = [c for c in gp.VALUE_COLUMNS if c not in gp.REQUIRED]  # published by some files only
_SOURCE = re.compile(r"^eria_jukyu_(\d{4})(\d{2})_(\d{2})\.csv$")


@dataclass(frozen=True)
class Rule:
    id: str
    group: str
    severity: str  # "error" or "warning"
    what: str


RULES: list[Rule] = [
    Rule("columns", "schema", "error", f"columns are exactly {len(gp.OUTPUT_COLUMNS)} in this order: "
         "start, date, slot, area, final, source_file, then the value columns"),
    Rule("types", "schema", "error", "start is a JST timestamp, date a date, slot an integer, area and "
         "source_file strings, final a boolean, every value column float64"),
    Rule("area_code", "schema", "error", "area is one of the ten codes 01–10"),
    Rule("source_file", "schema", "error", "source_file is eria_jukyu_YYYYMM_NN.csv with the row's own "
         "area and month"),
    Rule("final_per_file", "schema", "error", "a source file is either all final or all provisional"),
    Rule("unique", "keys", "error", "one row per (area, start)"),
    Rule("slot_range", "keys", "error", "slot is 0..47"),
    Rule("start_matches_slot", "keys", "error", "start = date 00:00 JST + 30 min × slot"),
    Rule("slots_per_day", "completeness", "error", "48 slots every day (inside the requested window)"),
    Rule("partial_newest_day", "completeness", "warning", "the newest day of a provisional area is "
         "still being published: slots 0..n−1 only"),
    Rule("missing_days", "completeness", "error", "no missing day between an area's first and last day"),
    Rule("required_present", "ranges", "error", "no missing values in required columns"),
    Rule("blank_allowed", "ranges", "warning", "blank geothermal / battery / other kept as NaN "
         "(Shikoku leaves them blank)"),
    Rule("finite_and_bounded", "ranges", "error", f"every value finite and within ±{MAX_ABS_MW:,.0f} MW"),
    Rule("demand_positive", "ranges", "error", "demand > 0"),
    Rule("curtailment_non_negative", "ranges", "error", "curtailment columns are never negative"),
    Rule("generation_floor", "ranges", "error", f"generation columns no lower than {MIN_GENERATION_MW:.0f} MW"),
    Rule("generation_negative", "ranges", "warning", "small negative generation (station load), kept as published"),
    Rule("solar_peaks_at_noon", "ranges", "error", "each area's hour with the most solar starts between "
         "10:00 and 14:59 JST"),
    Rule("known_exception", "ranges", "warning", "a documented value that breaks a rule, kept as published "
         "(KNOWN_EXCEPTIONS)"),
    Rule("balance", "totals", "error", f"generation − interconnector = supply_total within {BALANCE_MW:.0f} MW"),
    Rule("balance_rounding", "totals", "warning", "balance off by more than 2 MW but at most 3 MW"),
    Rule("final_demand", "totals", "error", f"on final months supply_total = demand within {DEMAND_GAP_MW:.0f} MW"),
    Rule("provisional_demand", "totals", "warning", "on provisional months supply_total and demand may differ"),
]
RULE = {r.id: r for r in RULES}


@dataclass(frozen=True)
class KnownException:
    area: str
    start: str    # slot start, JST, "YYYY-MM-DD HH:MM"
    column: str
    value: float
    note: str


KNOWN_EXCEPTIONS: list[KnownException] = [
    KnownException("06", "2026-03-01 08:00", "wind_curtailed_mw", -3.0,
                   "Kansai published −3 MW of wind curtailment; kept as published "
                   "(data/grid/FORMAT.md, 'kept as published', day 06)"),
]


@dataclass
class Finding:
    rule: str
    rows: int
    message: str
    column: str = ""  # the value column it is about, when there is one

    @property
    def severity(self) -> str:
        return RULE[self.rule].severity

    def line(self) -> str:
        mark = "✗" if self.severity == "error" else "!"
        return f"{mark} [{self.rule}] {self.message}"


@dataclass
class ContractReport:
    rows: int = 0
    findings: list[Finding] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def text(self) -> str:
        lines = [f"contract: {self.rows:,} rows, {len(self.errors)} rule(s) broken, "
                 f"{len(self.warnings)} warning(s)"]
        lines += ["  " + f.line() for f in self.errors + self.warnings]
        return "\n".join(lines)

    def raise_if_failed(self, what: str = "table") -> None:
        if self.errors:
            raise ContractError(self, what)


class ContractError(KazeError, ValueError):
    """A table broke the data contract. The message names every broken rule,
    how many rows break it, and the first offending row with its source file."""

    def __init__(self, report: ContractReport, what: str = "table"):
        self.report = report
        lines = [f"data contract failed for {what}: {len(report.errors)} rule(s) broken"]
        lines += ["  " + f.line() for f in report.errors]
        lines.append("  (rules: kaze/data/contract.py, data/CONTRACT.md)")
        super().__init__("\n".join(lines))


# ------------------------------------------------------------------ helpers

def _where(df: pd.DataFrame, mask, column: str | None = None) -> str:
    """'area 09 2099-01-01 08:00 (eria_jukyu_209901_09.csv): solar_mw = -40.0' for the first hit."""
    i = np.flatnonzero(np.asarray(mask))[0]
    r = df.iloc[i]
    when = r["start"].strftime("%Y-%m-%d %H:%M") if isinstance(r["start"], pd.Timestamp) else r["start"]
    s = f"area {r['area']} {when} ({r['source_file']})"
    if column is not None:
        v = r[column]
        s += f": {column} = {float(v):g}" if isinstance(v, (int, float, np.number)) else f": {column} = {v!r}"
    return s


def _known_mask(df: pd.DataFrame, column: str) -> np.ndarray:
    mask = np.zeros(len(df), dtype=bool)
    for k in KNOWN_EXCEPTIONS:
        if k.column != column:
            continue
        start = pd.Timestamp(k.start).tz_localize(gp.JST)
        mask |= ((df["area"] == k.area) & (df["start"] == start) & (df[column] == k.value)).to_numpy()
    return mask


def _window_ts(value):
    if value is None:
        return None
    t = pd.Timestamp(value)
    return t.tz_convert(gp.JST) if t.tzinfo else t.tz_localize(gp.JST)


# ------------------------------------------------------------------- checks

def _check_schema(df: pd.DataFrame, out: list[Finding]) -> bool:
    """Columns and types. Returns False if the rest can't be checked safely."""
    cols = list(df.columns)
    if cols != gp.OUTPUT_COLUMNS:
        missing = [c for c in gp.OUTPUT_COLUMNS if c not in cols]
        extra = [c for c in cols if c not in gp.OUTPUT_COLUMNS]
        detail = (f"missing {missing}" if missing else "") + (f" extra {extra}" if extra else "")
        out.append(Finding("columns", len(df), (detail.strip() or "columns are in the wrong order")))
        if missing:
            return False
    bad = []
    st = df["start"].dtype
    if not (isinstance(st, pd.DatetimeTZDtype) and str(st.tz) == gp.JST):
        bad.append(f"start is {st}, expected datetime64[…, {gp.JST}]")
    if len(df) and pd.api.types.infer_dtype(df["date"], skipna=False) != "date":
        bad.append(f"date holds {sorted({type(x).__name__ for x in df['date']})}, expected date")
    if not pd.api.types.is_integer_dtype(df["slot"]):
        bad.append(f"slot is {df['slot'].dtype}, expected an integer")
    if not pd.api.types.is_bool_dtype(df["final"]):
        bad.append(f"final is {df['final'].dtype}, expected bool")
    for c in ("area", "source_file"):
        if len(df) and pd.api.types.infer_dtype(df[c], skipna=False) != "string":
            bad.append(f"{c} holds non-strings")
    for c in gp.VALUE_COLUMNS:
        if df[c].dtype != np.float64:
            bad.append(f"{c} is {df[c].dtype}, expected float64")
    if bad:
        out.append(Finding("types", len(df), "; ".join(bad)))
        return False
    return True


def _check_identity(df: pd.DataFrame, out: list[Finding]) -> None:
    area_ok = df["area"].isin(gp.AREA_NAMES_JA)
    if not area_ok.all():
        out.append(Finding("area_code", int((~area_ok).sum()),
                           f"unknown area code(s) {sorted(df.loc[~area_ok, 'area'].unique())}"))
    # parse each distinct file name once (a few hundred), then compare per row
    names = {}
    for name in df["source_file"].unique():
        m = _SOURCE.match(name)
        names[name] = (m.group(3), int(m.group(1)) * 100 + int(m.group(2))) if m else ("", -1)
    sf_area = df["source_file"].map({n: v[0] for n, v in names.items()})
    sf_month = df["source_file"].map({n: v[1] for n, v in names.items()}).to_numpy()
    dates = pd.to_datetime(df["date"])
    sf_bad = (sf_area != df["area"]).to_numpy() | (sf_month != (dates.dt.year * 100 + dates.dt.month).to_numpy())
    if sf_bad.any():
        out.append(Finding("source_file", int(sf_bad.sum()),
                           f"{int(sf_bad.sum())} row(s) whose source_file doesn't name their area and month, "
                           f"first {_where(df, sf_bad)}"))
    mixed = df.groupby("source_file")["final"].nunique()
    mixed = mixed[mixed > 1]
    if len(mixed):
        out.append(Finding("final_per_file", len(mixed),
                           f"{len(mixed)} file(s) mix final and provisional rows, e.g. {mixed.index[0]}"))


def _check_keys(df: pd.DataFrame, out: list[Finding]) -> None:
    dup = df.duplicated(["area", "start"], keep=False).to_numpy()
    if dup.any():
        out.append(Finding("unique", int(dup.sum()),
                           f"{int(dup.sum())} rows share an (area, start), first {_where(df, dup)}"))
    bad_slot = (~df["slot"].between(0, SLOTS - 1)).to_numpy()
    if bad_slot.any():
        out.append(Finding("slot_range", int(bad_slot.sum()),
                           f"{int(bad_slot.sum())} slot(s) outside 0..47, first {_where(df, bad_slot, 'slot')}"))
    want = (pd.to_datetime(df["date"]) + pd.to_timedelta(df["slot"] * 30, unit="min")).dt.tz_localize(gp.JST)
    off = (want != df["start"]).to_numpy()
    if off.any():
        out.append(Finding("start_matches_slot", int(off.sum()),
                           f"{int(off.sum())} row(s) where start != date + 30 min × slot, "
                           f"first {_where(df, off, 'slot')}"))


def _check_completeness(df: pd.DataFrame, out: list[Finding], start, end) -> None:
    lo_t, hi_t = _window_ts(start), _window_ts(end)
    g = df.groupby(["area", "date"]).agg(n=("slot", "nunique"), lo=("slot", "min"), hi=("slot", "max"),
                                         final=("final", "all")).reset_index()
    # expected slots of each day inside the window [start, end)
    day0 = pd.to_datetime(g["date"]).dt.tz_localize(gp.JST)
    exp_lo = pd.Series(0, index=g.index)
    exp_hi = pd.Series(SLOTS - 1, index=g.index)
    if lo_t is not None:
        k = np.ceil((lo_t - day0) / pd.Timedelta(minutes=30)).clip(0, SLOTS).astype(int)
        exp_lo = np.maximum(exp_lo, k)
    if hi_t is not None:
        k = np.ceil((hi_t - day0) / pd.Timedelta(minutes=30)).clip(0, SLOTS).astype(int) - 1
        exp_hi = np.minimum(exp_hi, k)
    full = (g["lo"] == exp_lo) & (g["hi"] == exp_hi) & (g["n"] == exp_hi - exp_lo + 1)
    newest = g["date"] == g.groupby("area")["date"].transform("max")
    # the newest provisional day may still be filling in: slots expected_lo..hi, contiguous
    filling = newest & ~g["final"] & (g["lo"] == exp_lo) & (g["n"] == g["hi"] - g["lo"] + 1) & ~full
    short = g[~full & ~filling]
    if len(short):
        r, i = short.iloc[0], short.index[0]
        have = set(df.loc[(df["area"] == r["area"]) & (df["date"] == r["date"]), "slot"])
        gone = [k for k in range(int(exp_lo[i]), int(exp_hi[i]) + 1) if k not in have]
        first_gone = f", first missing slot {gone[0]} ({gone[0] // 2:02d}:{gone[0] % 2 * 30:02d})" if gone else ""
        out.append(Finding("slots_per_day", len(short),
                           f"{len(short)} day(s) without every slot, first area {r['area']} {r['date']}: "
                           f"{int(r['n'])} slots ({int(r['lo'])}..{int(r['hi'])}), expected "
                           f"{int(exp_hi[i] - exp_lo[i] + 1)}{first_gone}"))
    for _, r in g[filling].iterrows():
        out.append(Finding("partial_newest_day", int(r["n"]),
                           f"area {r['area']} {r['date']}: {int(r['n'])} of {SLOTS} slots so far "
                           "(newest provisional day)"))
    for area, days in g.groupby("area")["date"]:
        have = pd.DatetimeIndex(pd.to_datetime(days))
        missing = pd.date_range(have.min(), have.max(), freq="D").difference(have)
        if len(missing):
            out.append(Finding("missing_days", len(missing),
                               f"area {area}: {len(missing)} missing day(s) between {have.min().date()} and "
                               f"{have.max().date()}, first {missing[0].date()}"))


def _check_ranges(df: pd.DataFrame, out: list[Finding]) -> None:
    for c in gp.REQUIRED:
        na = df[c].isna().to_numpy()
        if not na.any():
            continue
        if c in gp.MAY_BE_BLANK:
            out.append(Finding("blank_allowed", int(na.sum()), f"{int(na.sum())} blank {c}, kept as NaN", c))
        else:
            out.append(Finding("required_present", int(na.sum()),
                               f"{int(na.sum())} missing {c}, first {_where(df, na)}", c))
    vals = df[gp.VALUE_COLUMNS].to_numpy()
    with np.errstate(invalid="ignore"):
        wild = (np.isinf(vals) | (np.abs(vals) > MAX_ABS_MW))
    if wild.any():
        rows = wild.any(axis=1)
        col = gp.VALUE_COLUMNS[int(np.flatnonzero(wild[np.flatnonzero(rows)[0]])[0])]
        out.append(Finding("finite_and_bounded", int(rows.sum()),
                           f"{int(rows.sum())} row(s) with a value that is infinite or beyond "
                           f"±{MAX_ABS_MW:,.0f} MW, first {_where(df, rows, col)}"))
    dem = (df["demand_mw"] <= 0).to_numpy()
    if dem.any():
        out.append(Finding("demand_positive", int(dem.sum()),
                           f"{int(dem.sum())} row(s) with demand <= 0, first {_where(df, dem, 'demand_mw')}"))
    for c in gp.CURTAILED:
        neg = (df[c] < 0).to_numpy()
        if not neg.any():
            continue
        known = neg & _known_mask(df, c)
        new = neg & ~known
        if known.any():
            out.append(Finding("known_exception", int(known.sum()),
                               f"{int(known.sum())} negative {c} listed in KNOWN_EXCEPTIONS, "
                               f"{_where(df, known, c)}", c))
        if new.any():
            out.append(Finding("curtailment_non_negative", int(new.sum()),
                               f"{int(new.sum())} negative {c}, first {_where(df, new, c)}", c))
    for c in GENERATION:
        low = (df[c] < MIN_GENERATION_MW).to_numpy()
        neg = (df[c] < 0).to_numpy() & ~low
        if low.any():
            out.append(Finding("generation_floor", int(low.sum()),
                               f"{int(low.sum())} {c} below {MIN_GENERATION_MW:.0f} MW, first {_where(df, low, c)}", c))
        if neg.any():
            out.append(Finding("generation_negative", int(neg.sum()),
                               f"{int(neg.sum())} small negative {c} (min {df.loc[neg, c].min():.0f} MW)", c))
    for area, d in df.groupby("area"):
        if d["solar_mw"].fillna(0).max() <= 0 or d["date"].nunique() < 1 or len(d) < SLOTS:
            continue  # nothing to locate (no solar, or less than a day of rows)
        by_hour = d.groupby(d["start"].dt.hour)["solar_mw"].mean()
        peak = int(by_hour.idxmax())
        if peak not in NOON_HOURS:
            out.append(Finding("solar_peaks_at_noon", len(d),
                               f"area {area}: solar is highest at {peak:02d}:00 JST "
                               f"(mean {by_hour.max():.0f} MW); expected 10:00–14:59. a shifted clock?"))


def _check_totals(df: pd.DataFrame, out: list[Finding]) -> None:
    res = gp.balance_residual(df).abs()
    bad = (res > BALANCE_MW).to_numpy()
    if bad.any():
        i = np.flatnonzero(bad)[0]
        out.append(Finding("balance", int(bad.sum()),
                           f"{int(bad.sum())} row(s) where generation − interconnector != supply_total "
                           f"(max off {res.max():.0f} MW), first {_where(df, bad)} off {res.iloc[i]:.0f} MW"))
    rounding = ((res > 2.0) & (res <= BALANCE_MW)).to_numpy()
    if rounding.any():
        out.append(Finding("balance_rounding", int(rounding.sum()),
                           f"{int(rounding.sum())} row(s) where the balance is off by 2–3 MW (rounding)"))
    gap = (df["supply_total_mw"] - df["demand_mw"]).abs()
    fin = df["final"].to_numpy()
    fbad = fin & (gap > DEMAND_GAP_MW).to_numpy()
    if fbad.any():
        i = np.flatnonzero(fbad)[0]
        out.append(Finding("final_demand", int(fbad.sum()),
                           f"{int(fbad.sum())} final row(s) where supply_total != demand, "
                           f"first {_where(df, fbad)} off {gap.iloc[i]:.0f} MW"))
    pbad = ~fin & (gap > DEMAND_GAP_MW).to_numpy()
    if pbad.any():
        out.append(Finding("provisional_demand", int(pbad.sum()),
                           f"{int(pbad.sum())} provisional row(s) where supply_total != demand "
                           f"(max {gap[~fin].max():.0f} MW)"))


def check(df: pd.DataFrame, start=None, end=None) -> ContractReport:
    """Check a tidy grid table against the contract. `start` / `end` are the
    window it was loaded for ([start, end), naive = JST), so days cut by the
    window aren't counted as incomplete."""
    t0 = time.perf_counter()
    rep = ContractReport(rows=len(df))
    if _check_schema(df, rep.findings) and len(df):
        _check_identity(df, rep.findings)
        _check_keys(df, rep.findings)
        _check_completeness(df, rep.findings, start, end)
        _check_ranges(df, rep.findings)
        _check_totals(df, rep.findings)
    order = {r.id: i for i, r in enumerate(RULES)}
    rep.findings.sort(key=lambda f: order[f.rule])
    rep.seconds = time.perf_counter() - t0
    return rep


# ------------------------------------------------------------------- report

def rules_markdown() -> str:
    lines = ["| rule | group | severity | what |", "|---|---|---|---|"]
    lines += [f"| `{r.id}` | {r.group} | {r.severity} | {r.what} |" for r in RULES]
    return "\n".join(lines)


def write_report(raw: Path | None = None, store: Path | None = None,
                 out: Path | None = None) -> tuple[str, list[str]]:
    """Check every area in the store and write `data/CONTRACT.md` (no timings
    inside, so the file only changes when the data or the rules do). Returns
    (a text summary, the areas that fail)."""
    from kaze.data import store as ds
    raw = Path(raw) if raw is not None else ds.RAW
    t0 = time.perf_counter()
    results: list[tuple[str, ContractReport | None, str | None]] = []
    for area, why in ds.areas(raw, store).items():
        if why is not None:
            results.append((area, None, why))
            continue
        df = ds.load(area, raw=raw, store=store, refresh=False, check=False)
        results.append((area, check(df), None))
    seconds = time.perf_counter() - t0
    md = ["# the data contract", "",
          "_generated by `python -m kaze.data --check --contract-report data/CONTRACT.md`; rerun it rather than "
          "editing by hand._", "",
          "Every table `kaze.data.load()` returns is checked against these rules first; an **error** stops "
          "the load with a `ContractError` that names the rule, the row and its source file. **Warnings** "
          "are real quirks of the published files, kept as published and counted here. Thresholds and "
          "why: `kaze/data/contract.py`.", "",
          "## rules", "", rules_markdown(), "",
          "## known exceptions", "",
          "| area | slot start (JST) | column | value | why |", "|---|---|---|---:|---|"]
    md += [f"| {k.area} | {k.start} | `{k.column}` | {k.value:g} | {k.note} |" for k in KNOWN_EXCEPTIONS]
    md += ["", "## the committed files today", "",
           "| area | rows | errors | warnings |", "|---|---:|---:|---|"]
    for area, rep, why in results:
        if rep is None:
            md.append(f"| {area} | – | not loaded | {why} |")
            continue
        tag = lambda f: f"`{f.rule}`" + (f" {f.column}" if f.column else "") + f" {f.rows:,}"  # noqa: E731
        warn = "; ".join(tag(f) for f in rep.warnings) or "none"
        errs = "; ".join(tag(f) for f in rep.errors) or "0"
        md.append(f"| {area} | {rep.rows:,} | {errs} | {warn} |")
    failed = [a for a, rep, _ in results if rep is not None and not rep.ok]
    md += ["", ("Every loadable area passes." if not failed
                else f"**Failing:** {', '.join(failed)}. `load()` refuses these until fixed."), ""]
    text = "\n".join(md)
    if out is not None:
        Path(out).write_text(text, encoding="utf-8")
    summary = [f"contract: {len(results)} areas checked in {seconds:.2f} s, "
               f"{len(failed)} failing{': ' + ', '.join(failed) if failed else ''}"]
    for area, rep, why in results:
        if rep is None:
            summary.append(f"  area {area}: not loaded ({why})")
        else:
            summary.append(f"  area {area}: " + rep.text().replace("\n", "\n  "))
    return "\n".join(summary), failed


def run(raw: Path | None = None, store: Path | None = None, report: Path | None = None) -> int:
    """`python -m kaze.data --check`: print every area's result, 1 if any fails."""
    text, failed = write_report(raw, store, report)
    print(text)
    return 1 if failed else 0
