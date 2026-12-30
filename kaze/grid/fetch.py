"""Download the monthly area supply-and-demand files (エリア需給実績) of
Japan's ten grid areas.

Since 2024 every operator publishes one CSV per month with the same name,

    <base url>/eria_jukyu_YYYYMM_NN.csv

where NN is the area code (01 Hokkaido … 09 Kyushu, 10 Okinawa). Only the
base url and the first month differ, and they live in `AREAS` below (and,
with the credit, in `data/grid/sources.json`; a test keeps the two in sync).
The files are kept exactly as downloaded under `data/grid/raw/NN/`; parsing
happens later (kaze/grid/parse.py).

Not every area is fetched every day. `AREAS[code].status` says how much we
know about its url:

- "verified": the operator's own page lists the monthly files at that url.
  The daily workflow fetches these.
- "unverified": the url pattern comes from a current-month link only or from
  a third-party page. `--probe` checks it (newest months only, writes
  nothing) before it's promoted to "verified". Never forced.
- "unknown": no file url found yet. Flagged, not fetched.

Why re-download everything every day: the current month is provisional and is
overwritten with final values about a month later, and older months can be
corrected too. So the fetch compares the downloaded bytes with what is already
on disk and only rewrites a file whose bytes changed. Unchanged files are left
alone, so git only sees (and the workflow only commits) real changes.

`manifest.json` records url, size and sha256 per file. It has no "fetched at"
time on purpose: a timestamp would change every run and create a commit a day
even when the data didn't move.

Older history (day 14): before the 30-minute monthly files, some operators
published the same data hourly in other files (`kaze.grid.legacy.SOURCES`,
e.g. Tokyo's `area-2016.csv` … `area-2023.csv`). Those are past fiscal years,
so they are downloaded **once** (when the file isn't on disk yet) instead of
every day; `--refresh-history` downloads them again. They are skipped when the
area's server refused the monthly files in the same run.

Run it (the workflow does this; the build machine's shell can't reach the operators):

    python -m kaze.grid.fetch --area 09 --start 2024-03 --dest data/grid/raw/09
    python -m kaze.grid.fetch --area verified          # every verified area
    python -m kaze.grid.fetch --area unverified --probe  # check urls, write nothing
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from kaze import net
from kaze.files import sha256, write_if_changed
from kaze.net import REFUSED, USER_AGENT, FetchError  # noqa: F401  (kept importable from here)


@dataclass(frozen=True)
class Area:
    name: str
    base_url: str | None          # folder holding eria_jukyu_YYYYMM_NN.csv; None = unknown
    first_month: tuple[int, int]  # first month in the standard monthly format
    status: str                   # verified | unverified | unknown (see module doc)
    lag: int = 0                  # extra trailing months that may legitimately be missing
    window: int | None = None     # monthly folder only keeps the newest N months (older ones 404)
    archive_first_year: int | None = None  # yearly eria_jukyu_YYYY.zip in the same folder, from this year


# Sources checked on 2026-12-10; see data/grid/sources.json for the pages and credits.
AREAS: dict[str, Area] = {
    "01": Area("Hokkaido", "https://www.hepco.co.jp/network/con_service/public_document/supply_demand_results/csv/",
               (2024, 4), "verified"),
    # Tohoku moves a month into the monthly file around the 25th of the next
    # month; until then it's only in daily zip files. So the newest two or
    # three months are routinely missing here.
    "02": Area("Tohoku", "https://setsuden.nw.tohoku-epco.co.jp/common/demand/", (2024, 2), "verified", lag=2),
    "03": Area("Tokyo", "https://www.tepco.co.jp/forecast/html/images/", (2024, 2), "verified"),
    # Chubu keeps only the newest two months as monthly csvs; everything
    # older is in yearly zips (eria_jukyu_YYYY.zip) in the same folder.
    # The zips are kept as downloaded; what's inside is for the parser.
    # "Two" isn't a promise: november 2026 was gone from the folder on
    # 20 december, with the month still running (see `mark_archived`).
    "04": Area("Chubu", "https://powergrid.chuden.co.jp/denki_yoho_content_data/", (2024, 4), "verified",
               window=2, archive_first_year=2023),
    "05": Area("Hokuriku", "https://www.rikuden.co.jp/nw/denki-yoho/csv/", (2024, 4), "verified"),
    "06": Area("Kansai", "https://www.kansai-td.co.jp/interchange/denkiyoho/area-performance/", (2024, 4),
               "verified"),
    "07": Area("Chugoku", "https://www.energia.co.jp/nw/jukyuu/sys/", (2024, 4), "verified"),
    "08": Area("Shikoku", "https://www.yonden.co.jp/nw/supply_demand/csv/", (2024, 3), "verified"),
    "09": Area("Kyushu", "https://www.kyuden.co.jp/td_area_jukyu/csv/", (2024, 3), "verified"),
    "10": Area("Okinawa", "https://www.okiden.co.jp/business-support/service/supply-and-demand/csv/", (2024, 4),
               "unverified"),
}
# kept for older callers: only areas with a known url
BASE_URLS = {code: a.base_url for code, a in AREAS.items() if a.base_url}
FIRST_MONTH = {code: a.first_month for code, a in AREAS.items()}


def areas_with(status: str) -> list[str]:
    """Area codes whose url status is `status` (verified | unverified | unknown)."""
    if status not in ("verified", "unverified", "unknown"):
        raise ValueError(f"unknown status {status!r}")
    return [code for code, a in AREAS.items() if a.status == status]


def resolve_areas(arg: str) -> list[str]:
    """'09' -> ['09']; '01,03' -> ['01', '03']; 'verified' / 'unverified' -> those areas.
    An area without a url (status 'unknown') can't be fetched and is an error."""
    if arg in ("verified", "unverified"):
        return areas_with(arg)
    codes = [c.strip().zfill(2) for c in arg.split(",") if c.strip()]
    if not codes:
        raise ValueError("no area given")
    for c in codes:
        if c not in AREAS:
            raise ValueError(f"unknown area {c!r}; known: {sorted(AREAS)}")
        if c not in BASE_URLS:
            raise ValueError(f"area {c} ({AREAS[c].name}) has no known file url yet")
    return codes


JST = dt.timezone(dt.timedelta(hours=9))


# ---------------------------------------------------------------- months & urls

def parse_month(text: str) -> tuple[int, int]:
    """'2024-03' or '202403' -> (2024, 3)."""
    s = text.strip().replace("-", "").replace("/", "")
    if len(s) != 6 or not s.isdigit():
        raise ValueError(f"not a month: {text!r} (use YYYY-MM)")
    year, month = int(s[:4]), int(s[4:])
    if not 1 <= month <= 12:
        raise ValueError(f"not a month: {text!r}")
    return year, month


def month_range(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    """All months from start to end, both included. Empty if end < start."""
    out = []
    y, m = start
    while (y, m) <= end:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def current_month(now: dt.datetime | None = None) -> tuple[int, int]:
    """This month in Japan time (the files are named by JST month)."""
    now = now or dt.datetime.now(tz=JST)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(JST)
    return now.year, now.month


def file_name(year: int, month: int, area: str = "09") -> str:
    """eria_jukyu_YYYYMM_<area>.csv"""
    if area not in BASE_URLS:
        raise ValueError(f"unknown area {area!r}; known: {sorted(BASE_URLS)}")
    if not 1 <= month <= 12:
        raise ValueError(f"bad month {month}")
    return f"eria_jukyu_{year:04d}{month:02d}_{area}.csv"


def file_url(year: int, month: int, area: str = "09") -> str:
    return BASE_URLS[area] + file_name(year, month, area)


# ---------------------------------------------------------------- change detection

def looks_like_csv(data: bytes) -> bool:
    """Guard against an HTML error page served with status 200: a real area
    file is non-empty text with commas and doesn't start with '<'."""
    head = data[:2048].lstrip()
    if not head or head.startswith(b"<"):
        return False
    low = head.lower()
    if b"<html" in low or b"<!doctype" in low:
        return False
    return b"," in head


# ---------------------------------------------------------------- fetching

@dataclass
class Result:
    name: str
    url: str
    status: str  # new | changed | unchanged | missing | error (older files also: kept | queued)
    #              archived = gone from the monthly folder, but in a yearly zip we have
    size: int | None = None
    sha256: str | None = None
    error: str | None = None


def looks_like_zip(data: bytes) -> bool:
    """A zip archive starts with the local-file-header magic 'PK\\x03\\x04'."""
    return data[:4] == b"PK\x03\x04"


def archive_name(year: int, area: str) -> str:
    """eria_jukyu_YYYY.zip (Chubu's yearly archive; the name has no area code)."""
    if AREAS.get(area) is None or AREAS[area].archive_first_year is None:
        raise ValueError(f"area {area!r} has no yearly archives")
    return f"eria_jukyu_{year:04d}.zip"


def archive_url(year: int, area: str) -> str:
    return BASE_URLS[area] + archive_name(year, area)


def fetch_one(session, url: str, timeout: float = 60, check=None) -> bytes | None:
    """GET one file. Returns the bytes, None for 404 (not published yet),
    raises FetchError for anything else."""
    try:
        resp = net.client(session, pause=0).get(url, timeout=timeout)
    except FetchError as exc:
        raise FetchError(f"{url}: {exc}") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise FetchError(f"{url}: HTTP {resp.status_code}", status=resp.status_code)
    data = resp.content
    check = check or looks_like_csv
    if not check(data):
        kind = "a zip" if check is looks_like_zip else "a CSV"
        raise FetchError(f"{url}: response doesn't look like {kind} ({len(data)} bytes)")
    return data


def fetch_files(session, wanted: list[tuple[str, str]], dest: Path,
                check: Callable[[bytes], bool] | None = None, pause: float = 1.0) -> list[Result]:
    """Fetch each (name, url) into `dest`, bytes untouched, rewriting only files
    whose bytes changed. An error doesn't stop the rest; a refusal (403, 429)
    does: the files after it are errors that say they weren't asked for."""
    client = net.client(session, pause)
    refusals: dict[str, str] = {}

    def ask(item: tuple[str, str]) -> Result:
        name, url = item
        try:
            data = fetch_one(client, url, check=check)
        except FetchError as exc:
            if exc.status in REFUSED:
                refusals[name] = f"{name} was refused (HTTP {exc.status}) earlier in this run"
            return Result(name, url, "error", error=str(exc))
        if data is None:
            return Result(name, url, "missing")
        return Result(name, url, write_if_changed(Path(dest) / name, data), len(data), sha256(data))

    return net.ask_until_refused(
        wanted, ask,
        not_asked=lambda item, why: Result(*item, "error", error=f"not asked: {why}"),
        refusal=lambda r: refusals.get(r.name))


def fetch_area(session, dest: Path, area: str = "09",
               start: tuple[int, int] | None = None,
               end: tuple[int, int] | None = None,
               pause: float = 1.0) -> list[Result]:
    """Fetch every monthly file for `area` from start to end into `dest`,
    rewriting only files whose bytes changed. One bad month doesn't stop the rest."""
    start = start or FIRST_MONTH[area]
    end = end or current_month()
    window = AREAS[area].window if area in AREAS else None
    if window:
        start = max(start, months_before(end, window - 1))
    wanted = [(file_name(y, m, area), file_url(y, m, area)) for y, m in month_range(start, end)]
    return fetch_files(session, wanted, dest, pause=pause)


def months_before(month: tuple[int, int], n: int) -> tuple[int, int]:
    """The month `n` months before `month`. months_before((2027, 1), 1) == (2026, 12)."""
    y, m = month
    total = y * 12 + (m - 1) - n
    return total // 12, total % 12 + 1


def fetch_archives(session, dest: Path, area: str, end_year: int, pause: float = 1.0) -> list[Result]:
    """Fetch an area's yearly zips (first year → end_year) into `dest`, bytes
    untouched, rewriting only changed ones. The current year's zip grows as
    months are added, so it's re-checked every run like a provisional month."""
    first = AREAS[area].archive_first_year
    if first is None:
        return []
    wanted = [(archive_name(year, area), archive_url(year, area)) for year in range(first, end_year + 1)]
    return fetch_files(session, wanted, dest, check=looks_like_zip, pause=pause)


def mark_archived(results: list[Result], dest: Path) -> list[Result]:
    """A monthly file the server doesn't have (404) isn't a gap if a yearly zip in
    `dest` holds that month: its status becomes "archived". Found out from the zip's
    list of files, not assumed from the date, so a month that is in neither place
    still fails the run.

        202611 missing, 202612 changed, eria_jukyu_2026.zip holds 202611
        -> 202611 archived, 202612 changed: nothing is missing
    """
    held: set[str] = set()
    for path in sorted(Path(dest).glob("eria_jukyu_*.zip")):
        try:
            with zipfile.ZipFile(path) as z:
                held.update(z.namelist())
        except zipfile.BadZipFile:
            continue            # can't prove anything with it, so the month stays missing
    return [replace(r, status="archived") if r.status == "missing" and r.name in held else r for r in results]


LEGACY_BUDGET = 8  # new older files per area and run; Hokkaido and Kyushu have about 32 each, so they take 4 runs


def fetch_legacy(session, dest: Path, area: str, refresh: bool = False, pause: float = 1.0,
                 skip_reason: str | None = None, budget: int | None = None) -> list[Result]:
    """Fetch an area's older hourly files (kaze.grid.legacy.SOURCES) into `dest`.
    A file already on disk is kept without asking the server ("kept"), unless
    `refresh`. With `skip_reason` (the server refused us earlier in this run)
    nothing is asked and each file is an error saying why. At most `budget`
    files are asked for in one run (default: the source's `per_run`, else
    LEGACY_BUDGET); the rest are "queued", which isn't an error: the next run
    asks for them."""
    from kaze.grid import legacy
    src = legacy.SOURCES.get(area)
    if src is None:
        return []
    results = []
    refused = skip_reason
    asked = 0
    if budget is None:  # the source's own, else LEGACY_BUDGET
        budget = src.per_run or LEGACY_BUDGET
    for name, url in src.files():
        if (Path(dest) / name).exists() and not refresh:
            results.append(Result(name, url, "kept"))
            continue
        if refused:
            results.append(Result(name, url, "error", error=f"not asked: {refused}"))
            continue
        if asked >= budget:
            results.append(Result(name, url, "queued"))
            continue
        if asked and pause:
            time.sleep(pause)
        asked += 1
        try:
            data = fetch_one(session, url)
        except FetchError as exc:
            results.append(Result(name, url, "error", error=str(exc)))
            if exc.status in REFUSED:
                refused = f"{name} was refused (HTTP {exc.status}) earlier in this run"
            continue
        if data is None:
            results.append(Result(name, url, "missing"))
            continue
        status = write_if_changed(Path(dest) / name, data)
        results.append(Result(name, url, status, len(data), sha256(data)))
    return results


def legacy_exit_code(results: list[Result]) -> int:
    """1 if an older file errored or is missing: they are all past years, published."""
    return 1 if any(r.status in ("error", "missing") for r in results) else 0


def archives_exit_code(results: list[Result]) -> int:
    """1 if a zip errored, or one other than the newest year is missing
    (the new year's zip may not exist yet in early January)."""
    for i, r in enumerate(results):
        if r.status == "error":
            return 1
        if r.status == "missing" and i != len(results) - 1:
            return 1
    return 0


def update_manifest(path: Path, results: list[Result], area: str) -> str:
    """Merge this run into manifest.json (one entry per file: url, bytes,
    sha256). Files that errored or are missing this run keep their old entry.
    Written only if it changed; returns write_if_changed's status."""
    path = Path(path)
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    files = dict(old.get("files", {}))
    for r in results:
        if r.sha256:
            files[r.name] = {"url": r.url, "bytes": r.size, "sha256": r.sha256}
    manifest = {
        "area": area,
        "note": "raw files exactly as downloaded; see data/grid/sources.json for the source and credit",
        "files": dict(sorted(files.items())),
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return write_if_changed(path, text.encode("utf-8"))


def summarize(results: list[Result]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


def exit_code(results: list[Result], end: tuple[int, int], area: str = "09") -> int:
    """1 if anything errored, or if a month is missing that should exist.
    Only a trailing run of missing months is fine: the newest month (not out
    yet), plus `AREAS[area].lag` more for operators that publish late."""
    allowed = 1 + (AREAS[area].lag if area in AREAS else 0)
    trailing = 0
    for r in reversed(results):
        if r.status != "missing":
            break
        trailing += 1
    for i, r in enumerate(results):
        if r.status == "error":
            return 1
        if r.status == "missing" and i < len(results) - min(trailing, allowed):
            return 1
    return 0


def probe_area(session, area: str, end: tuple[int, int], months: int = 3) -> list[Result]:
    """Check an area's url pattern without writing anything: try the newest
    `months` months (newest first) and stop at the first file that looks like
    a CSV. Used to vet 'unverified' areas before fetching their history."""
    results = []
    y, m = end
    for _ in range(months):
        name, url = file_name(y, m, area), file_url(y, m, area)
        try:
            data = fetch_one(session, url)
        except FetchError as exc:
            results.append(Result(name, url, "error", error=str(exc)))
        else:
            if data is None:
                results.append(Result(name, url, "missing"))
            else:
                results.append(Result(name, url, "found", len(data), sha256(data)))
                break
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return results


GRID_SOURCES = Path(__file__).resolve().parents[2] / "data" / "grid" / "sources.json"


def known_outage(area: str, sources: Path = GRID_SOURCES) -> str | None:
    """One line about an ongoing outage the operator has announced for this
    area (`outage` in data/grid/sources.json), or None. It only labels a
    failed run; the urls are still asked for every run and the run still
    fails, so the day the server answers again is the day the gap closes."""
    try:
        o = json.loads(Path(sources).read_text(encoding="utf-8"))["areas"][area].get("outage")
    except (OSError, KeyError, ValueError):
        return None
    if not o or o.get("status") != "ongoing":
        return None
    return (f"known outage since {o['since']} ({o['kind']}): {', '.join(o.get('notices', []))}; "
            f"same urls asked again every run, log in {o.get('log', 'data/grid/sources.json')}")


def _run_area(session, area: str, args, end: tuple[int, int]) -> int:
    a = AREAS[area]
    if args.probe:
        results = probe_area(session, area, end)
        for r in results:
            extra = f" ({r.error})" if r.error else ""
            print(f"  {r.status:9} {r.url}{extra}")
        ok = any(r.status == "found" for r in results)
        print(f"probe {area} {a.name}: {'OK, url pattern works' if ok else 'NO FILE FOUND, keep it flagged'}")
        return 0 if ok else 1

    start = parse_month(args.start) if args.start else a.first_month
    dest = Path(args.dest) if args.dest else Path("data/grid/raw") / area
    results = fetch_area(session, dest, area, start, end, args.pause)
    archives = fetch_archives(session, dest, area, end[0], args.pause)
    if a.archive_first_year is not None:
        results = mark_archived(results, dest)
    refused = next((r.error for r in results + archives
                    if r.error and (r.error.startswith("not asked") or any(f"HTTP {c}" in r.error for c in REFUSED))),
                   None)
    history = fetch_legacy(session, dest, area, getattr(args, "refresh_history", False), args.pause,
                           skip_reason=f"the monthly files were refused ({refused})" if refused else None)
    everything = results + archives + history
    for r in everything:
        extra = f" ({r.error})" if r.error else ""
        print(f"  {r.status:9} {r.name}{extra}")
    manifest_path = dest / "manifest.json"
    if any(r.sha256 for r in everything) or manifest_path.exists():
        manifest_status = update_manifest(manifest_path, everything, area)
    else:
        manifest_status = "skipped (nothing downloaded)"
    code = exit_code(results, end, area) or archives_exit_code(archives) or legacy_exit_code(history)
    print(f"area {area} {a.name}:", json.dumps(summarize(everything)), "| manifest:", manifest_status,
          "| OK" if code == 0 else "| FAILED")
    outage = known_outage(area) if code else None
    if outage:
        print(f"  area {area} {a.name}: {outage}")
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--area", default="09",
                    help="area code(s) like 09 or 01,03, or 'verified' / 'unverified'")
    ap.add_argument("--start", help="first month, YYYY-MM (default: the area's first standard-format month)")
    ap.add_argument("--end", help="last month, YYYY-MM (default: this month in JST)")
    ap.add_argument("--dest", help="folder for raw files (default: data/grid/raw/<area>; one area only)")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--refresh-history", action="store_true",
                    help="download the older hourly files again even if they are on disk (day 14)")
    ap.add_argument("--probe", action="store_true",
                    help="only check the newest months exist; download nothing to disk")
    args = ap.parse_args(argv)
    try:
        areas = resolve_areas(args.area)
    except ValueError as e:
        ap.error(str(e))
    if args.dest and len(areas) != 1:
        ap.error("--dest only works with a single area")

    import requests  # only needed for real runs

    end = parse_month(args.end) if args.end else current_month()
    failed = []
    with requests.Session() as session:
        client = net.Client(session, pause=args.pause)
        for area in areas:
            if _run_area(client, area, args, end):
                failed.append(area)
    if failed:
        print("failed areas:", ", ".join(f"{c} {AREAS[c].name}" for c in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
