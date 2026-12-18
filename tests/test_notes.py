"""Tests for kaze.notes (day 13) and the first week note.

The short texts here are SYNTHETIC, written to hit one rule each. The last
tests check the real note against its committed numbers file; they don't read
the grid data (that's `python notes/01-numbers.py --check`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kaze import notes as kn

ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "notes" / "01-when-japan-throws-away-sunshine.md"


def test_numbers_in_finds_digits_as_written():
    assert kn.numbers_in("it switched off 1,498 GWh, 1.91% of it, on 23 days.") == ["1,498", "1.91%", "23"]


@pytest.mark.parametrize("text", [
    "on 17 may 2026 it rained",
    "on 2026-05-17 it rained",
    "from 2024-03 on",
    "in may 2026 and in fiscal 2024 and FY2025",
    "the half hour from 10:30 to 11:00",
    "history back to 2016",
    "next is day 14, after days 01–12 and days 3-4",
    "_week note 01 · data up to november 2026_",
    "run `python -m kaze 3 4`",
    "```\n1 2 3\n```",
    "see [the files](data/x_09.csv) and <https://github.com/a/b/runs/50202071101>",
])
def test_numbers_in_ignores_dates_times_years_and_markup(text):
    assert kn.numbers_in(text) == []


def test_numbers_in_keeps_numbers_next_to_ignored_ones():
    assert kn.numbers_in("on 5 may 2026 at 10:30 it was 6,243 MW") == ["6,243"]
    assert kn.numbers_in("in 2026 it was 9.52%.") == ["9.52%"]


def test_normalise():
    assert kn.normalise("1,498") == "1498"
    assert kn.normalise("4.8%") == "4.8"
    assert kn.normalise("23.") == "23"


def test_body_stops_at_the_footer_rule():
    text = "# t\n\nsome 12 words\n\n---\n\nfooter 99\n"
    assert "99" not in kn.body(text)
    assert kn.numbers_in(kn.body(text)) == ["12"]
    assert kn.body("no footer 7") == "no footer 7"


def test_words_counts_the_body_without_link_targets():
    assert kn.words("# a title\n\none two [three](https://x.y/z) four\n\n---\n\nnot counted") == 6


def write_pair(tmp_path: Path, note: str, shown: list[str]) -> Path:
    p = tmp_path / "07-a-note.md"
    p.write_text(note, encoding="utf-8")
    nums = {f"n{i}": {"shown": s, "what": "SYNTHETIC", "source": "nowhere"} for i, s in enumerate(shown)}
    (tmp_path / "07-numbers.json").write_text(json.dumps({"numbers": nums}), encoding="utf-8")
    return p


def test_check_reports_untraced_numbers(tmp_path):
    p = write_pair(tmp_path, "it was 1,498 GWh and 4.8% and 77 MW.\n", ["1,498", "4.8%"])
    assert kn.numbers_file(p) == tmp_path / "07-numbers.json"
    assert kn.check(p, kn.numbers_file(p)) == ["77"]


def test_check_matches_with_or_without_commas_and_percent(tmp_path):
    p = write_pair(tmp_path, "1498 GWh, 4.8 percent\n", ["1,498", "4.8%"])
    assert kn.check(p, kn.numbers_file(p)) == []


def test_main_exit_code(tmp_path, capsys):
    good = write_pair(tmp_path, "it was 12 MW\n", ["12"])
    assert kn.main([str(good)]) == 0
    assert "all 1 numbers traced" in capsys.readouterr().out
    bad = write_pair(tmp_path, "it was 12 MW and 13 MW\n", ["12"])
    assert kn.main([str(bad)]) == 1
    assert "13" in capsys.readouterr().out


# --- the real note ---

def test_week_note_01_length_is_within_the_roadmap():
    assert 500 <= kn.words(NOTE.read_text(encoding="utf-8")) <= 800


def test_week_note_01_every_number_is_traced():
    assert kn.check(NOTE, kn.numbers_file(NOTE)) == []


def test_week_note_01_numbers_file_is_consistent():
    d = json.loads(kn.numbers_file(NOTE).read_text(encoding="utf-8"))
    assert d["note"] == "notes/" + NOTE.name
    assert d["claims"] and all(d["claims"].values())
    for key, e in d["numbers"].items():
        assert e["shown"] and e["what"] and e["source"], key
        if e["source"].endswith("(quoted)"):
            path = ROOT / e["source"].removesuffix(" (quoted)")
            assert e["shown"] in path.read_text(encoding="utf-8"), key
