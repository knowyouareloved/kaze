"""Tests for kaze.areamap: municipalities merged into grid areas. The
topologies are SYNTHETIC squares; the last tests read the committed map."""
from __future__ import annotations

import json
import re

import pytest

from kaze import areamap as am

# SYNTHETIC: three square municipalities side by side near 137E 37N
#
#   a---b---c---d      18201 (Fukui, Hokuriku), 18202 (Tsuruga, Hokuriku),
#   | 0 | 1 | 2 |      18204 (Obama: Fukui prefecture, but Kansai's area)
#   e---f---g---h
A, B, C, D = (136.0, 37.0), (136.5, 37.0), (137.0, 37.0), (137.5, 37.0)
E, F, G, H = (136.0, 36.5), (136.5, 36.5), (137.0, 36.5), (137.5, 36.5)
ARCS = [[B, F], [C, G], [F, E, A, B], [B, C], [G, F], [C, D, H, G]]


def squares() -> dict:
    return {
        "type": "Topology",
        "arcs": [[list(p) for p in arc] for arc in ARCS],
        "objects": {"municipalities": {"type": "GeometryCollection", "geometries": [
            {"type": "Polygon", "id": "18201", "arcs": [[0, 2]]},
            {"type": "MultiPolygon", "id": "18202", "arcs": [[[3, 1, 4, ~0]]]},
            {"type": "Polygon", "id": "18204", "arcs": [[5, ~1]]},
        ]}},
    }


def test_exceptions_beat_the_prefecture():
    assert am.area_of("22100") == "04"      # Shizuoka west of the Fuji river
    assert am.area_of("22203") == "03"      # Numazu, east of it
    assert am.area_of("18204") == "06"      # Obama, in Fukui
    assert am.area_of("37324") == "07"      # Shodoshima, in Kagawa
    assert am.area_of("01696") is None      # not supplied, not drawn
    with pytest.raises(ValueError, match="no grid area"):
        am.area_of("99000")


def test_every_prefecture_has_one_area():
    codes = [p for ps in am.PREFECTURES.values() for p in ps]
    assert sorted(codes) == [f"{i:02d}" for i in range(1, 48)]


def test_a_border_inside_an_area_goes_and_one_between_areas_is_shared():
    outlines = am.outline_arcs(squares())
    assert 0 not in outlines                 # between 18201 and 18202, both Hokuriku
    assert outlines[1] == {"05", "06"}       # between Hokuriku and Kansai


def test_an_arc_used_three_times_stays_so_the_outline_closes():
    t = squares()
    t["objects"]["municipalities"]["geometries"].append({"type": "Polygon", "id": "18207", "arcs": [[0]]})
    assert "05" in am.outline_arcs(t)[0]


def test_neighbours_get_the_same_border_after_simplifying():
    page = am.build(squares(), tolerance=1.0, min_island=1.0)
    assert set(page["areas"]) == {"05", "06"}

    def points(path: str) -> set[tuple[int, int]]:
        out = set()
        for start, steps in re.findall(r"M([-\d ]+)l([-\d ]+)z", path):
            x, y = map(int, re.findall(r"-?\d+", start))
            out.add((x, y))
            n = [int(v) for v in re.findall(r"-?\d+", steps)]
            for dx, dy in zip(n[::2], n[1::2], strict=True):
                x, y = x + dx, y + dy
                out.add((x, y))
        return out

    assert len(points(page["areas"]["05"]) & points(page["areas"]["06"])) == 2    # C and G


def test_projection_keeps_areas():
    """Half a degree square near the north and the south end: the true ratio of
    their areas on a sphere is the ratio of the sines."""
    import math

    def cell(lat: float) -> float:
        ring = [(140, lat), (140.5, lat), (140.5, lat + .5), (140, lat + .5), (140, lat)]
        return am.ring_km2([am.project(*p) for p in ring])

    def true(lat: float) -> float:
        return am.EARTH_KM ** 2 * math.radians(.5) * (math.sin(math.radians(lat + .5)) - math.sin(math.radians(lat)))

    for lat in (31.0, 44.5):
        assert cell(lat) == pytest.approx(true(lat), rel=2e-3)


def test_simplify_drops_the_least_visible_point_and_keeps_the_ends():
    line = [(0.0, 0.0), (1.0, 0.01), (2.0, 0.0), (3.0, 5.0), (4.0, 0.0)]
    assert am.simplify(line, 0.1) == [(0.0, 0.0), (2.0, 0.0), (3.0, 5.0), (4.0, 0.0)]
    assert am.simplify(line, 100.0) == [line[0], line[-1]]
    ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    assert len(am.simplify(ring, 100.0)) == 4       # still a shape, never a line


def test_only_the_file_it_was_made_from_is_accepted(tmp_path, capsys):
    f = tmp_path / "other.topojson"
    f.write_text("{}")
    assert am.main([str(f), "--out", str(tmp_path / "map.json")]) == 1
    assert not (tmp_path / "map.json").exists()


def test_committed_map_is_small_and_credited():
    page = json.loads(am.OUT.read_text(encoding="utf-8"))
    assert sorted(page["areas"]) == [f"{i:02d}" for i in range(1, 11)]
    assert am.OUT.stat().st_size < 20_000
    assert page["source"]["licence"] == "CC BY 4.0" and "国土数値情報" in page["source"]["credit"]
    assert am.dumps(page) == am.OUT.read_text(encoding="utf-8")
