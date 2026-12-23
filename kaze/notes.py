"""Check that every number in a week note is traced to the data (roadmap day 13).

A week note (`notes/NN-*.md`) comes with a numbers file (`notes/NN-numbers.json`)
written by that note's script (`notes/NN-numbers.py`). Each entry says what a
number is, how it is shown in the note, and which committed file it comes from.
This module finds every number written in digits in the note and reports the
ones that aren't in the numbers file, so a number typed by hand fails the check.

    python -m kaze.notes notes/01-when-japan-throws-away-sunshine.md

What doesn't count as a number to trace: dates ("17 may 2026", "2026-05-17",
"may 2026", "fiscal 2024", "FY2024"), times of day ("10:30"), years on their
own, day numbers ("day 14", "days 01–12"), the note's own number ("week note
01"), anything inside `code`, fenced code or a link target, and the footer
after a line that is exactly `---`.

Numbers spelled out in words ("nine areas") aren't checked; keep data-derived
numbers in digits.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MONTHS = ("january|february|march|april|may|june|july|august|september|october|"
          "november|december")

_MARKUP = [
    r"```.*?```",                                        # fenced code
    r"`[^`]*`",                                          # inline code
    r"\]\([^)]*\)",                                      # link targets
    r"<[a-z]+://[^>]*>",                                 # bare links
    r"<!--.*?-->",                                       # html comments
    r"[_*]",                                             # emphasis, so _2026_ is a word on its own
]
_YEAR = r"(?:19|20)\d{2}"                                 # so "1200-50" isn't a month
_MONTH = r"(?:0[1-9]|1[0-2])"
# "of 40 plants 17 may be switched off": a number and a verb, not a date
_NOT_A_VERB = r"(?! (?:be|have|not|also|still|well|never|only|need|come|go|become|change|fall|rise)\b)"
# order matters: longer patterns first, so "17 may 2026" goes before "2026"
_IGNORE = [
    rf"\b{_YEAR}-{_MONTH}-\d{{2}}\b",                     # iso dates
    rf"\b{_YEAR}-{_MONTH}\b",                            # iso months
    rf"\b\d{{1,2}} (?:{MONTHS})(?: \d{{4}})?\b{_NOT_A_VERB}",  # 17 may 2026
    rf"\b(?:{MONTHS}) \d{{4}}\b",                        # may 2026
    r"\b(?:fiscal |FY)\d{4}\b",                          # fiscal 2024, FY2024
    r"\b\d{1,2}:\d{2}\b",                                # 10:30
    r"\bdays? \d{1,2}(?:\s*[–-]\s*\d{1,2})?\b",          # day 14, days 01–12
    r"\bweek note \d{1,2}\b",                            # week note 01
    rf"(?<!\d\.)\b{_YEAR}\b(?!\.\d)",                  # a year on its own
]
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")


def body(text: str) -> str:
    """The note without its footer: everything before a line that is exactly `---`."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == "---":
            return "\n".join(lines[:i])
    return text


def normalise(token: str) -> str:
    """'1,498' -> '1498', '4.8%' -> '4.8'. Trailing commas and dots from prose are dropped."""
    return token.rstrip(".,").replace(",", "").rstrip("%")


def numbers_in(text: str) -> list[str]:
    """Every number written in digits in `text`, as written, in order, minus what
    the module docstring lists as not a number to trace."""
    t = text
    for pat in _MARKUP + _IGNORE:
        t = re.sub(pat, " ", t, flags=re.DOTALL | re.IGNORECASE)
    return [m.group(0).rstrip(".,") for m in _NUMBER.finditer(t)]


def words(text: str) -> int:
    """Word count of the note's body (footer excluded), markdown symbols ignored."""
    t = re.sub(r"\]\([^)]*\)", "]", body(text))
    return len([w for w in re.split(r"\s+", t) if re.search(r"\w", w)])


def check(note: str | Path, numbers: str | Path) -> list[str]:
    """Numbers in the note's body that aren't shown by any entry of the numbers
    file. An empty list means every number is traced."""
    text = Path(note).read_text(encoding="utf-8")
    entries = json.loads(Path(numbers).read_text(encoding="utf-8"))["numbers"]
    known = {normalise(e["shown"]) for e in entries.values()}
    return [n for n in numbers_in(body(text)) if normalise(n) not in known]


def numbers_file(note: str | Path) -> Path:
    """notes/01-when-....md -> notes/01-numbers.json"""
    p = Path(note)
    return p.with_name(p.name.split("-", 1)[0] + "-numbers.json")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("notes", nargs="+", type=Path)
    a = ap.parse_args(argv)
    bad = 0
    for note in a.notes:
        missing = check(note, numbers_file(note))
        n = len(numbers_in(body(note.read_text(encoding="utf-8"))))
        if missing:
            bad += 1
            print(f"{note}: {len(missing)} of {n} numbers not traced: {', '.join(missing)}")
        else:
            print(f"{note}: all {n} numbers traced, {words(note.read_text(encoding='utf-8'))} words")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
