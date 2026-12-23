"""Fetch observed hourly weather from Open-Meteo's archive, one request per
point per month, into `data/weather/raw/observed/<area>/<point>/<YYYY-MM>.json`.

The rules (the numbers live in `data/weather/sources.json`, key "observed"):

- **only closed months.** The archive runs about 5 days behind, so a month
  is due `delay_days` after it ends (JST). The newest weeks come with day 16's
  archived forecasts and later the live forecast, not from here.
- **newest first, within a budget.** 46 points × every month since 2016-04 is
  about 6,000 requests, too many for one run and more than the free API's
  daily limit. Each run asks for at most `budget` point-months, newest first,
  so the months that overlap the 30-minute grid data (2024 →) arrive in the
  first runs and the history fills in behind them.
- **one re-check.** ERA5's newest months are preliminary (ERA5T). Each month is
  asked again once, `recheck_after_days` after it ends.
- **polite.** One request at a time with a pause, a User-Agent that says who
  is asking, and the run stops at the first HTTP 403 or 429 instead of asking
  again for every other month (the grid fetch learned that on day 13).
- **raw means raw.** A response that passes `parse.check_month` is written
  byte for byte, but only when the weather in it changed: Open-Meteo puts
  `generationtime_ms` in every answer, so comparing bytes would rewrite every
  file on every re-check. A response that fails the checks is not written,
  and the run says why.

`manifest.json` (next to the area folders) records for each file when it was
fetched, the hash of its weather, the grid cell and whether it passed.

Day 16 uses the same machinery for archived forecasts (`kaze.weather.forecast`):
`plan`, `fetch_one` and `run` take the folder, the path rule and the checks as
arguments, and a config without `recheck_after_days` never re-asks a month
(a forecast that was issued doesn't change afterwards).
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from kaze import files, net
from kaze.grid.fetch import month_range, parse_month
from kaze.net import REFUSED, FetchError
from kaze.weather import parse as wpp
from kaze.weather import points as wp

JST = dt.timezone(dt.timedelta(hours=9))
MANIFEST = "manifest.json"


@dataclass(frozen=True)
class Task:
    point: wp.Point
    year: int
    month: int
    reason: str  # new | failed | recheck

    @property
    def key(self) -> str:
        return f"{self.point.area}/{self.point.id}/{wpp.month_name(self.year, self.month)}"


@dataclass
class Result:
    key: str
    url: str
    status: str  # new | changed | unchanged | error | not asked
    reason: str = ""
    error: str | None = None
    refused: bool = False  # the server answered 403 or 429


# ---------------------------------------------------------------- months

def month_end(year: int, month: int) -> dt.date:
    """The first day *after* the month (JST date)."""
    return dt.date(year + 1, 1, 1) if month == 12 else dt.date(year, month + 1, 1)


def last_closed_month(today: dt.date, delay_days: int) -> tuple[int, int]:
    """The newest month whose data the archive has had `delay_days` to fill."""
    y, m = today.year, today.month
    while True:
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        if today >= month_end(y, m) + dt.timedelta(days=delay_days):
            return y, m


def today_jst(now: dt.datetime | None = None) -> dt.date:
    now = now or dt.datetime.now(tz=JST)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(JST).date()


# ---------------------------------------------------------------- urls

def hourly_params(cfg: dict) -> list[str]:
    """The hourly variables to ask for. A config with `leads` (archived
    forecasts) asks for each variable at each lead: `<var>_previous_day<N>`."""
    leads = cfg.get("leads")
    if not leads:
        return list(cfg["hourly"])
    return [f"{v}_previous_day{int(n)}" for v in cfg["hourly"] for n in leads]


def url(point: wp.Point, year: int, month: int, cfg: dict) -> str:
    """The request for one point and one month."""
    last = month_end(year, month) - dt.timedelta(days=1)
    params = {
        "latitude": f"{point.lat:.2f}",
        "longitude": f"{point.lon:.2f}",
        "start_date": f"{year:04d}-{month:02d}-01",
        "end_date": last.isoformat(),
        "hourly": ",".join(hourly_params(cfg)),
        "models": cfg["model"],
        "timezone": "Asia/Tokyo",
    }
    return f"{cfg['endpoint']}?{urlencode(params, safe=',')}"


# ---------------------------------------------------------------- manifest

def weather_hash(raw: dict) -> str:
    """Hash of the response without the parts that change on every call."""
    keep = {k: v for k, v in raw.items() if k != "generationtime_ms"}
    return files.sha256(json.dumps(keep, sort_keys=True, ensure_ascii=False).encode())


def read_manifest(raw: Path = wpp.RAW) -> dict:
    p = Path(raw) / MANIFEST
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def write_manifest(manifest: dict, raw: Path = wpp.RAW) -> None:
    p = Path(raw) / MANIFEST
    # one line per file, so a run's diff shows exactly which months it touched
    lines = [f"{json.dumps(k)}: {json.dumps(v, sort_keys=True)}" for k, v in sorted(manifest.items())]
    files.write_atomic(p, ("{\n" + ",\n".join(lines) + "\n}\n").encode("utf-8"))


# ---------------------------------------------------------------- planning

def plan(points: list[wp.Point], cfg: dict, today: dt.date, raw: Path = wpp.RAW,
         manifest: dict | None = None, start: tuple[int, int] | None = None,
         month_path=wpp.month_path) -> list[Task]:
    """Every point-month that is due, in the order it will be fetched:
    missing or failed months newest first, then the re-checks."""
    manifest = read_manifest(raw) if manifest is None else manifest
    first = start or parse_month(cfg["first_month"])
    last = last_closed_month(today, int(cfg["delay_days"]))
    days = cfg.get("recheck_after_days")
    recheck = dt.timedelta(days=int(days)) if days is not None else None
    due, again = [], []
    for y, m in reversed(month_range(first, last)):
        for p in points:
            t_path = month_path(p.area, p.id, y, m, raw)
            key = f"{p.area}/{p.id}/{wpp.month_name(y, m)}"
            entry = manifest.get(key)
            if not t_path.exists():
                due.append(Task(p, y, m, "new"))
            elif entry is not None and not entry.get("ok", True):
                due.append(Task(p, y, m, "failed"))
            elif entry is not None and recheck is not None:
                fetched = dt.date.fromisoformat(entry["fetched_at"][:10])
                final = month_end(y, m) + recheck
                if fetched < final <= today:
                    again.append(Task(p, y, m, "recheck"))
    return due + again


# ---------------------------------------------------------------- fetching

def get(session, address: str, timeout: float = 60) -> bytes:
    resp = net.client(session, pause=0).get(address, timeout=timeout)
    if resp.status_code != 200:
        reason = ""
        try:  # Open-Meteo explains a 400 in JSON: {"error": true, "reason": ...}
            reason = json.loads(resp.content.decode("utf-8")).get("reason", "")
        except (ValueError, AttributeError):  # not JSON, or not an object: no reason to show
            reason = ""
        raise FetchError(f"HTTP {resp.status_code}" + (f": {reason}" if reason else ""), status=resp.status_code)
    return resp.content


def _same_weather(old: bytes, new: bytes) -> bool:
    """Do two responses hold the same weather (see `weather_hash`)? A file on
    disk that can't be read any more never counts as the same."""
    try:
        return weather_hash(wpp.load_json(old)) == weather_hash(wpp.load_json(new))
    except wpp.ParseError:
        return False


def fetch_one(session, task: Task, cfg: dict, raw: Path, manifest: dict,
              now: dt.datetime, check_month=wpp.check_month, month_path=wpp.month_path) -> Result:
    address = url(task.point, task.year, task.month, cfg)
    try:
        data = get(session, address)
    except FetchError as exc:
        return Result(task.key, address, "error", task.reason, str(exc), refused=exc.status in REFUSED)
    rep = check_month(data, task.year, task.month, task.point.area, task.point.id, task.key, cfg)
    if not rep.ok:
        manifest.setdefault(task.key, {}).update(ok=False, checked_at=now.isoformat(timespec="seconds"))
        return Result(task.key, address, "error", task.reason, "; ".join(rep.errors))
    path = month_path(task.point.area, task.point.id, task.year, task.month, raw)
    status = files.write_if_changed(path, data, same=_same_weather)
    manifest[task.key] = {
        "fetched_at": now.isoformat(timespec="seconds"),
        "weather_sha256": weather_hash(wpp.load_json(data)),
        "grid": list(rep.grid) if rep.grid else None,
        "ok": True,
    }
    return Result(task.key, address, status, task.reason)


CHECKPOINT = 25  # write the manifest after this many answers, not only at the end


def run(session, tasks: list[Task], cfg: dict, budget: int, raw: Path = wpp.RAW,
        pause: float = 0.5, now: dt.datetime | None = None,
        check_month=wpp.check_month, month_path=wpp.month_path) -> list[Result]:
    """Fetch the first `budget` tasks. Stops asking at the first 403/429.

    The manifest is saved every CHECKPOINT answers and once more on the way
    out, also when the run is interrupted. A file without a manifest entry is
    never re-checked (`plan` has no date to count from), so a cancelled run
    must not leave hundreds of them behind."""
    now = now or dt.datetime.now(tz=JST)
    manifest = read_manifest(raw)
    client = net.client(session, pause)
    unsaved = 0

    def ask(task: Task) -> Result:
        nonlocal unsaved
        r = fetch_one(client, task, cfg, raw, manifest, now, check_month, month_path)
        if r.status != "error" or task.key in manifest:
            unsaved += 1
        if unsaved >= CHECKPOINT:
            write_manifest(manifest, raw)
            unsaved = 0
        return r

    def why_stopped(r: Result) -> str | None:
        return f"the server refused {r.key} ({r.error}) earlier in this run" if r.refused else None

    try:
        return net.ask_until_refused(
            tasks[:budget], ask,
            not_asked=lambda task, why: Result(task.key, "", "not asked", task.reason, why),
            refusal=why_stopped)
    finally:
        if unsaved:
            write_manifest(manifest, raw)


def summarize(results: list[Result]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in results:
        out[r.status] = out.get(r.status, 0) + 1
    return out


def exit_code(results: list[Result]) -> int:
    """1 if anything failed or wasn't asked, else 0."""
    return int(any(r.status in ("error", "not asked") for r in results))
