"""The weather point grid (`data/weather/sources.json`, key "points").

One point per prefecture, at the prefectural office, assigned to the grid area
that serves that city. The list is data, so it lives in the JSON file next to
its rule and its limits; this module only reads it and refuses a list that
doesn't make sense (duplicate ids, an unknown area, a point outside Japan, an
area without a point).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from kaze.errors import KazeError

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "data" / "weather" / "sources.json"

AREAS = [f"{i:02d}" for i in range(1, 11)]
# areas kaze has grid data for (Okinawa, 10, has none yet)
GRID_AREAS = AREAS[:9]
# a generous box around Japan's 47 prefectures (Okinawa's Yonaguni to Hokkaido's
# Nemuro); a point outside it is a typo, not a place
LAT_RANGE = (24.0, 45.6)
LON_RANGE = (122.9, 146.0)
_ID = re.compile(r"^[a-z][a-z0-9_]*$")


class PointError(KazeError, ValueError):
    """The point list in sources.json doesn't make sense."""


@dataclass(frozen=True)
class Point:
    id: str
    name: str
    lat: float
    lon: float
    area: str
    name_ja: str = ""
    office: str = ""


def check(points: list[Point], areas: list[str] = GRID_AREAS) -> None:
    """Raise PointError unless every id is unique and well-formed, every
    area is known, every point is inside Japan and every area has a point."""
    seen: set[str] = set()
    for p in points:
        if not _ID.match(p.id):
            raise PointError(f"point id {p.id!r}: lowercase letters, digits and _ only")
        if p.id in seen:
            raise PointError(f"point id {p.id!r} appears twice")
        seen.add(p.id)
        if p.area not in AREAS:
            raise PointError(f"point {p.id}: unknown area {p.area!r}")
        if not (LAT_RANGE[0] <= p.lat <= LAT_RANGE[1] and LON_RANGE[0] <= p.lon <= LON_RANGE[1]):
            raise PointError(f"point {p.id}: {p.lat}, {p.lon} is not in Japan")
    empty = [a for a in areas if not any(p.area == a for p in points)]
    if empty:
        raise PointError(f"no weather point for area(s) {empty}")


def from_dict(d: dict) -> Point:
    try:
        return Point(id=d["id"], name=d["name"], lat=float(d["lat"]), lon=float(d["lon"]),
                     area=str(d["area"]), name_ja=d.get("name_ja", ""), office=d.get("office", ""))
    except KeyError as e:
        raise PointError(f"point {d.get('id', d)!r} has no {e.args[0]!r}") from None


@lru_cache(maxsize=4)
def _load(path: str, mtime_ns: int) -> tuple[Point, ...]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    pts = [from_dict(d) for d in raw["points"]["list"]]
    check(pts)
    return tuple(pts)


def load_points(path: Path | None = None, area: str | None = None) -> list[Point]:
    """Every point (or one area's), in file order."""
    path = Path(path or SOURCES)
    pts = list(_load(str(path), path.stat().st_mtime_ns))
    return [p for p in pts if area is None or p.area == area]


def load_config(path: Path | None = None) -> dict:
    """The "observed" block of sources.json (endpoint, model, variables, …)."""
    path = Path(path or SOURCES)
    return json.loads(path.read_text(encoding="utf-8"))["observed"]
