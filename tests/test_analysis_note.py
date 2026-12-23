"""The research note r1 against its numbers file, and its figures. Like the tests
of week note 01 these read committed files only; `python notes/r1-numbers.py
--check` recomputes everything."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kaze import notes as kn
from kaze.analysis import figures, frame

ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "notes" / "r1-anatomy-of-curtailment.md"
TEXT = NOTE.read_text(encoding="utf-8")
NUMBERS = json.loads(kn.numbers_file(NOTE).read_text(encoding="utf-8"))


def test_every_number_is_traced():
    assert kn.check(NOTE, kn.numbers_file(NOTE)) == []


def test_every_interval_is_written_with_its_signs():
    """`kaze.notes` ignores minus signs, so estimate and interval are compared as text."""
    found = re.findall(r"−?[\d.,]+ \[[^\]]* to [^\]]*\]", TEXT)
    assert len(found) > 15
    assert set(found) <= set(NUMBERS["intervals"].values())


def test_numbers_file_is_consistent():
    assert NUMBERS["note"] == "notes/" + NOTE.name and NUMBERS["cutoff"] == frame.CUTOFF
    assert NUMBERS["claims"] and all(NUMBERS["claims"].values())
    for key, e in NUMBERS["numbers"].items():
        assert e["shown"] and e["what"] and e["how"] and e["source"], key


def test_the_note_says_who_drafted_it():
    assert "drafted by Claude for Hiro to review" in TEXT.split("\n## ")[0]


def test_every_figure_exists_is_valid_and_shown():
    shown = set(re.findall(r"\(figures/(r1-[\w-]+\.svg)\)", TEXT))
    assert shown == {p.name for p in (NOTE.parent / "figures").glob("r1-*.svg")}
    for name in shown:
        root = ET.parse(NOTE.parent / "figures" / name).getroot()
        assert root.tag.endswith("svg") and root.get("aria-label")
        assert not root.findall(".//{*}script")


def test_plot_scales_by_hand():
    p = figures.Plot("t & t", "s", (0, 10), (0, 100), size=(200, 200), left=50, right=50, top=50, bottom=50)
    assert (p.X(0), p.X(10), p.Y(0), p.Y(100)) == (50, 150, 150, 50)
    p.dot(5, 50, "#000000")
    assert 'cx="100.0" cy="100.0"' in p.svg() and "t &amp; t" in p.svg()
    ET.fromstring(p.svg())


def test_boundary_and_lorenz_draw_one_mark_per_day():
    n = 400
    m = pd.concat([pd.DataFrame({"area": a, "fy": 2025, "demand": 9000.0, "potential": 6000.0, "material": 1.0,
                                 "curtailed_mwh": np.arange(n, dtype=float)}) for a in ("02", "06", "09")])
    svg = figures.boundary(m, {"threshold_gw": 4.0, "curtailed_days": n})
    assert svg.count("<circle") == n
    ET.fromstring(figures.lorenz(m))


@pytest.mark.parametrize("name", ["r1-boundary", "r1-evenings", "r1-changes", "r1-kyushu-years", "r1-lorenz"])
def test_figures_carry_no_timestamp(name):
    assert "2026-12" not in (NOTE.parent / "figures" / f"{name}.svg").read_text(encoding="utf-8")
