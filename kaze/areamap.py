"""The map of Japan's grid areas behind the web page: `site/data/map.json`.

A grid area is not a group of prefectures. Shizuoka is split at the Fuji
river (the east is Tokyo's), the west of Fukui and the south of Mie are
Kansai's, Shodoshima is in Shikoku but supplied by Chugoku. So this module
starts from *municipalities*, gives each one to the operator that supplies it,
and removes every border inside an area.

**Where the shapes come from.** The municipal boundaries are the 2025 edition of
国土数値情報「行政区域データ」 (Ministry of Land, Infrastructure, Transport and
Tourism), CC BY 4.0, in the simplified copy that Kyodo News publishes as the
npm package `japan-choropleth`. The package is about 17 MB, so it is not in this
repo: `SOURCE` has its version and sha256, and `main()` refuses any other file.
The result is committed and only changes if someone runs this again; the daily
workflow doesn't touch it.

**How borders are removed.** The input is TopoJSON, where a border between two
municipalities is stored once, as an "arc", and both neighbours point to it:

    A | B      arcs: left of A, the line between A and B, right of B

If A and B are in the same area, the arc between them is used twice by that
area, so it's an inner border and goes. An arc used once is an outline and
stays. What's left is joined end to end into rings.

**How it gets small.** Arcs are first joined into long lines that stop only
where three areas (or two and the sea) meet. Each line is then simplified once
with Visvalingam's method, and both neighbours use the same simplified line,
so no gap or overlap can open between them. Visvalingam repeatedly removes the
point that makes the smallest triangle with its two neighbours, i.e. the
bend you would miss least (Visvalingam & Whyatt 1993,
https://doi.org/10.1179/000870493786962263).

**Projection:** Lambert azimuthal equal-area. The map is coloured by value, and
on a map that isn't equal-area a northern area would look bigger, and so more
important, than it is.

    npm pack japan-choropleth@0.1.0 && tar xzf japan-choropleth-0.1.0.tgz
    python -m kaze.areamap package/data/topojson/municipalities.topojson
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "site" / "data" / "map.json"

SOURCE = {
    "package": "npm japan-choropleth 0.1.0 (Kyodo News), data/topojson/municipalities.topojson",
    "sha256": "ba8e92bcb091e4afe1160bdc26868d2fb6616cc3cee138b3d973854eb7662333",
    "credit": "国土交通省 国土数値情報「行政区域データ 2025年版」を加工 (japan-choropleth, 共同通信社)",
    "url": "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2025.html",
    "licence": "CC BY 4.0",
    "licence_url": "https://creativecommons.org/licenses/by/4.0/",
}

# prefecture code -> the grid area that supplies it (or most of it)
PREFECTURES = {
    "01": ["01"],
    "02": ["02", "03", "04", "05", "06", "07", "15"],
    "03": ["08", "09", "10", "11", "12", "13", "14", "19"],
    "04": ["20", "21", "22", "23", "24"],
    "05": ["16", "17", "18"],
    "06": ["25", "26", "27", "28", "29", "30"],
    "07": ["31", "32", "33", "34", "35"],
    "08": ["36", "37", "38", "39"],
    "09": ["40", "41", "42", "43", "44", "45", "46"],
    "10": ["47"],
}

# whole municipalities supplied by a different area than the rest of their
# prefecture. sources, read 2026-12-23:
# - Shizuoka: the 20 municipalities TEPCO Power Grid lists in its own outage
#   search, https://teideninfo.tepco.co.jp/html/22000000000.html
# - Fukui, Mie: Kansai Electric's area, 福井県（三方郡美浜町以西）、三重県
#   （熊野市、南牟婁郡紀宝町、南牟婁郡御浜町）, https://kepco.jp/ryokin/area/
# - Kagawa, Ehime: 小豆郡, 直島町 and 上島町 are outside Shikoku's area,
#   a retailer's list of what each operator supplies, https://s-mrt.jp/area
EXCEPTIONS = {
    "03": ["22203", "22205", "22206", "22207", "22208", "22210", "22215", "22219", "22220", "22222",
           "22225", "22301", "22302", "22304", "22305", "22306", "22325", "22341", "22342", "22344"],
    "06": ["18204", "18442", "18481", "18483", "18501", "24212", "24561", "24562"],
    "07": ["37322", "37324", "37364", "38356"],
}

# split inside one municipality, so a map made of whole municipalities can't
# show them. each is drawn with the area named here
SPLIT = [
    "Fuji and Fujinomiya (Shizuoka) are drawn in Tokyo; the river that divides them runs through",
    "northern Hida and Itoshiro in Gujo (Gifu) are Hokuriku's, drawn in Chubu",
    "part of Sekigahara (Gifu) is Kansai's, drawn in Chubu",
    "part of Kumano (Mie) is Chubu's, drawn in Kansai",
    "Fukuura in Ako (Hyogo) is Chugoku's, drawn in Kansai",
    "the islands of Imabari (Ehime) are Chugoku's, drawn in Shikoku",
]

# the six villages of the northern islands: in the ministry's file, but no grid
# operator supplies them, so there is nothing to colour
NOT_DRAWN = {"01695", "01696", "01697", "01698", "01699", "01700"}

EARTH_KM = 6371.0
CENTRE = (137.0, 37.5)            # lon, lat: about the middle of the drawn islands
SOUTH_LIMIT = 30.0                # rings wholly south of this are dropped (Okinawa has its own box)
EAST_LIMIT = 145.85               # cape Nosappu is at 145.82. the Habomai islets beyond it are part of
                                  # Nemuro city in the file, but belong to NOT_DRAWN for the same reason
MIN_ISLAND_KM2 = 60.0             # smaller islands would be under 3 px wide on the page
TOLERANCE_KM2 = 6.0               # triangles smaller than this are removed
KM_PER_UNIT = 1.0                 # 1 unit of the svg = 1 km

Point = tuple[float, float]


def project(lon: float, lat: float) -> Point:
    """Lambert azimuthal equal-area on a sphere: km east and km *south* of
    CENTRE (y grows downwards, as in svg). Snyder 1987, eq. 24-2 to 24-4."""
    lam, phi = math.radians(lon - CENTRE[0]), math.radians(lat)
    phi0 = math.radians(CENTRE[1])
    k = math.sqrt(2 / (1 + math.sin(phi0) * math.sin(phi) + math.cos(phi0) * math.cos(phi) * math.cos(lam)))
    x = EARTH_KM * k * math.cos(phi) * math.sin(lam)
    y = EARTH_KM * k * (math.cos(phi0) * math.sin(phi) - math.sin(phi0) * math.cos(phi) * math.cos(lam))
    return x, -y


def area_of(code: str) -> str | None:
    """The grid area of one municipality code, None if it isn't drawn."""
    if code in NOT_DRAWN:
        return None
    for area, codes in EXCEPTIONS.items():
        if code in codes:
            return area
    for area, prefectures in PREFECTURES.items():
        if code[:2] in prefectures:
            return area
    raise ValueError(f"municipality {code}: no grid area for prefecture {code[:2]}")


def _arc_ids(arcs) -> list[int]:
    """Every arc a TopoJSON geometry uses. ~i means "arc i backwards", which
    doesn't matter here: a border is a border from both sides."""
    if isinstance(arcs, int):
        return [arcs if arcs >= 0 else ~arcs]
    return [i for a in arcs for i in _arc_ids(a)]


def outline_arcs(topology: dict) -> dict[int, set[str]]:
    """arc id -> the one or two areas it is an outline of. Arcs between two
    municipalities of the same area are not in the result."""
    (layer,) = topology["objects"].values()
    used: dict[str, Counter] = defaultdict(Counter)
    for g in layer["geometries"]:
        area = area_of(str(g["id"]))
        if area is not None:
            used[area].update(_arc_ids(g.get("arcs", [])))
    out: dict[int, set[str]] = defaultdict(set)
    for area, counts in used.items():
        for arc, n in counts.items():
            # odd, not 1: a sliver in the source file is used three times, and
            # dropping it would leave an outline that doesn't close
            if n % 2:
                out[arc].add(area)
    return dict(out)


def _length2(p: Point, q: Point) -> float:
    return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2


def join(lines: list[tuple[list[Point], frozenset[str]]]) -> list[tuple[list[Point], frozenset[str]]]:
    """Join arcs end to end, but only through points where exactly two arcs of
    the same areas meet. Any other point is a junction and must stay put."""
    at: dict[Point, list[int]] = defaultdict(list)
    for i, (pts, _) in enumerate(lines):
        at[pts[0]].append(i)
        at[pts[-1]].append(i)

    def next_line(point: Point, i: int) -> int | None:
        """The line that continues line i at `point`, None at a junction."""
        ends = at[point]
        if len(ends) != 2 or ends[0] == ends[1]:
            return None
        j = ends[0] if ends[1] == i else ends[1]
        return j if not done[j] and lines[j][1] == lines[i][1] else None

    done = [False] * len(lines)
    out = []
    for start, (pts, owners) in enumerate(lines):
        if done[start]:
            continue
        done[start] = True
        chain = list(pts)
        for _ in range(2):              # grow the tail, flip, grow the other end, flip back
            i = start
            while chain[0] != chain[-1] and (j := next_line(chain[-1], i)) is not None:
                more = lines[j][0]
                chain += more[1:] if more[0] == chain[-1] else more[-2::-1]
                done[j] = True
                i = j
            chain.reverse()
        out.append((chain, owners))
    return out


def _triangle(a: Point, b: Point, c: Point) -> float:
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2


def simplify(line: list[Point], tolerance: float) -> list[Point]:
    """Visvalingam: drop the point with the smallest triangle until every
    triangle left is at least `tolerance`. The two ends never move, and a closed
    line keeps at least 4 points (a triangle)."""
    n = len(line)
    closed = line[0] == line[-1]
    if n <= (4 if closed else 2):
        return line
    before, after = list(range(-1, n - 1)), list(range(1, n + 1))
    heap = [(_triangle(line[i - 1], line[i], line[i + 1]), i) for i in range(1, n - 1)]
    size = {i: a for a, i in heap}
    heapq.heapify(heap)
    left = n
    while heap and left > (4 if closed else 2):
        area, i = heapq.heappop(heap)
        if size.get(i) != area:
            continue                    # an old entry: this point's triangle has changed since
        if area >= tolerance:
            break
        p, q = before[i], after[i]
        after[p], before[q] = q, p
        del size[i]
        left -= 1
        for j in (p, q):
            if 0 < j < n - 1:
                # never smaller than the one just removed, or a whole bay could
                # vanish one tiny triangle at a time
                size[j] = max(area, _triangle(line[before[j]], line[j], line[after[j]]))
                heapq.heappush(heap, (size[j], j))
    return [line[i] for i in [0, *sorted(size), n - 1]]


def rings(lines: list[list[Point]]) -> list[list[Point]]:
    """Closed rings from lines that share their ends."""
    at: dict[Point, list[int]] = defaultdict(list)
    for i, pts in enumerate(lines):
        at[pts[0]].append(i)
        at[pts[-1]].append(i)
    done: set[int] = set()
    out = []
    for i, pts in enumerate(lines):
        if i in done:
            continue
        done.add(i)
        ring = list(pts)
        while ring[0] != ring[-1]:
            j = next((k for k in at[ring[-1]] if k not in done), None)
            if j is None:
                raise ValueError(f"an outline doesn't close at {ring[-1]}")
            done.add(j)
            ring += lines[j][1:] if lines[j][0] == ring[-1] else lines[j][-2::-1]
        out.append(ring)
    return out


def ring_km2(ring: list[Point]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:], strict=False))) / 2


def svg_path(parts: list[list[Point]], shift: Point) -> str:
    """Whole units, each point relative to the one before: short numbers, and
    the same border rounds the same way for both of its areas."""
    out = []
    for ring in parts:
        pts = [(round((x - shift[0]) / KM_PER_UNIT), round((y - shift[1]) / KM_PER_UNIT)) for x, y in ring]
        steps = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:], strict=False)]
        body = " ".join(f"{dx} {dy}" for dx, dy in steps[:-1] if (dx, dy) != (0, 0))
        out.append(f"M{pts[0][0]} {pts[0][1]}l{body}z")
    return "".join(out).replace(" -", "-")


def build(topology: dict, tolerance: float = TOLERANCE_KM2, min_island: float = MIN_ISLAND_KM2) -> dict:
    if "transform" in topology:
        raise ValueError("quantized TopoJSON isn't supported: this package stores plain lon/lat")
    outlines = outline_arcs(topology)
    # keep the original lon/lat of the ends as the join key: same input numbers, same point
    lines = [([tuple(p[:2]) for p in topology["arcs"][i]], frozenset(owners)) for i, owners in sorted(outlines.items())]
    joined = [([project(*p) for p in pts], owners) for pts, owners in join(lines)]
    simple = [(simplify(pts, tolerance), owners) for pts, owners in joined]
    south = project(CENTRE[0], SOUTH_LIMIT)[1]
    east = project(EAST_LIMIT, 43.4)[0]

    shapes: dict[str, list] = {}
    dropped = 0
    for area in sorted(PREFECTURES):
        mine = rings([pts for pts, owners in simple if area in owners])
        big = [r for r in mine if ring_km2(r) >= min_island]
        dropped += len(mine) - len(big)
        if area == "10":                # Okinawa: its largest island only, in a box
            big = [max(big, key=ring_km2)] if big else []
        else:
            north = [r for r in big if min(y for _, y in r) < south and min(x for x, _ in r) < east]
            dropped += len(big) - len(north)
            big = north
        shapes[area] = sorted(big, key=ring_km2, reverse=True)

    main_pts = [p for a, rs in shapes.items() if a != "10" for r in rs for p in r]
    shift = (min(x for x, _ in main_pts), min(y for _, y in main_pts))
    width = math.ceil((max(x for x, _ in main_pts) - shift[0]) / KM_PER_UNIT)
    height = math.ceil((max(y for _, y in main_pts) - shift[1]) / KM_PER_UNIT)
    areas = {}
    for area, rs in shapes.items():
        if not rs:
            continue
        origin = shift if area != "10" else (min(x for x, _ in rs[0]), min(y for _, y in rs[0]))
        areas[area] = svg_path(rs, origin)
    return {
        "width": width,
        "height": height,
        "km_per_unit": KM_PER_UNIT,
        "source": {k: SOURCE[k] for k in ("package", "credit", "url", "licence", "licence_url")},
        "changes": f"municipalities merged into grid areas, simplified, {dropped} islands under "
                   f"{min_island:g} km2, south of {SOUTH_LIMIT:g}N or beyond cape Nosappu left out",
        "split_municipalities": SPLIT,
        "areas": areas,
    }


def dumps(page: dict) -> str:
    """One line per area, so a change to one shape is a one-line diff."""
    head = {k: v for k, v in page.items() if k != "areas"}
    rows = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in page["areas"].items())
    body = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    return f'{body},\n "areas": {{\n{rows}\n }}\n}}\n'


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="municipal TopoJSON -> site/data/map.json")
    ap.add_argument("topojson", type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    raw = args.topojson.read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != SOURCE["sha256"]:
        print(f"{args.topojson}: sha256 {got} isn't the file this map was made from ({SOURCE['sha256']})")
        return 1
    page = build(json.loads(raw))
    args.out.write_text(dumps(page), encoding="utf-8")
    print(f"wrote {args.out}: {len(page['areas'])} areas, {args.out.stat().st_size / 1000:.1f} kB, "
          f"{page['width']} x {page['height']} km")
    return 0


if __name__ == "__main__":
    sys.exit(main())
