"""Tests for kaze.notes (day 13) and the week notes (days 13 and 23).

The short texts here are SYNTHETIC, written to hit one rule each. The last
tests check the real notes against their committed numbers files; they don't
read the grid or weather data (that's `python notes/NN-numbers.py --check`)."""
from __future__ import annotations

import json
import re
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


# --- the real notes ---

NOTES = sorted((ROOT / "notes").glob("[0-9][0-9]-*.md"))
# reports rebuilt by a workflow after every fetch: a note must not quote them,
# or the next nightly commit would turn these tests red (note 02 recomputes instead)
REBUILT_NIGHTLY = ("data/baselines/PHYSICS.md", "data/baselines/SLOTS.md", "data/weather/CLEARSKY.md",
                   "data/weather/INDEX.md", "data/weather/WEATHER.md", "data/weather/FORECASTS.md")


def test_the_week_notes_are_found():
    assert [n.name for n in NOTES][:2] == ["01-when-japan-throws-away-sunshine.md",
                                         "02-weather-physics-and-the-panels.md"]


@pytest.mark.parametrize("note", NOTES, ids=lambda p: p.name[:2])
def test_week_note_length_is_within_the_roadmap(note):
    assert 500 <= kn.words(note.read_text(encoding="utf-8")) <= 800


@pytest.mark.parametrize("note", NOTES, ids=lambda p: p.name[:2])
def test_week_note_every_number_is_traced(note):
    assert kn.check(note, kn.numbers_file(note)) == []


@pytest.mark.parametrize("note", NOTES, ids=lambda p: p.name[:2])
def test_week_note_numbers_file_is_consistent(note):
    d = json.loads(kn.numbers_file(note).read_text(encoding="utf-8"))
    assert d["note"] == "notes/" + note.name
    assert d["claims"] and all(d["claims"].values())
    for key, e in d["numbers"].items():
        assert e["shown"] and e["what"] and e["source"], key
        if e["source"].endswith("(quoted)"):
            path = e["source"].removesuffix(" (quoted)")
            assert path not in REBUILT_NIGHTLY, key
            assert e["shown"] in (ROOT / path).read_text(encoding="utf-8"), key


@pytest.mark.parametrize("note", NOTES, ids=lambda p: p.name[:2])
def test_week_note_has_its_script(note):
    num = note.name.split("-", 1)[0]
    script = ROOT / "notes" / f"{num}-numbers.py"
    assert script.exists()
    text = script.read_text(encoding="utf-8")
    assert f'NOTE = "notes/{note.name}"' in text
    cutoff = json.loads(kn.numbers_file(note).read_text(encoding="utf-8"))["cutoff"]
    assert f'CUTOFF = "{cutoff}"' in text


def test_week_note_02_scores_only_days_before_its_cutoff():
    """Every day the note names lies before the cut-off its numbers were computed at."""
    text = kn.body((ROOT / "notes" / "02-weather-physics-and-the-panels.md").read_text(encoding="utf-8"))
    cutoff = json.loads((ROOT / "notes" / "02-numbers.json").read_text(encoding="utf-8"))["cutoff"]
    months = {m: i for i, m in enumerate(kn.MONTHS.split("|"), 1)}
    days = [f"{y}-{months[m]:02d}-{int(d):02d}" for d, m, y in re.findall(rf"\b(\d{{1,2}}) ({kn.MONTHS}) (\d{{4}})\b", text)]
    assert days and all(d < cutoff for d in days)
