"""The page's own arithmetic, run in node and compared with python's.

The scripts have no build step and no test runner, so this copies them next to
a one-line package.json and imports them. Skipped where node isn't installed
(GitHub's runners have it)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from kaze import sitedata as sd

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")

SITE = sd.ROOT / "site"
DAYS = sd.OUT / "days"


def node(tmp_path, script: str, data: object = None) -> object:
    """Run `script` with the page's modules in reach; it must set `out`."""
    shutil.copytree(SITE / "js", tmp_path / "js")
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    (tmp_path / "in.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "run.js").write_text(
        'import { readFileSync } from "node:fs";\nconst data = JSON.parse(readFileSync("in.json"));\n'
        f"let out;\n{script}\nconsole.log(JSON.stringify(out));\n", encoding="utf-8")
    done = subprocess.run(["node", "run.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def record_day() -> tuple[dict, dict]:
    """The default day as the page's loadDay() returns it, and its index entry."""
    index = json.loads((DAYS / "index.json").read_text(encoding="utf-8"))
    code = index["default_area"]
    entry = index["areas"][code]
    month = json.loads((DAYS / code / f"{entry['record']['day'][:7]}.json").read_text(encoding="utf-8"))
    at = (int(entry["record"]["day"][8:]) - 1) * 48
    day = {k: sd.undo_steps(v)[at:at + 48] for k, v in month["series"].items()}
    return {"n": 48, "final": month["final"], **day}, entry


def test_loading_a_day_gives_back_the_values(tmp_path):
    day, entry = record_day()
    code = json.loads((DAYS / "index.json").read_text(encoding="utf-8"))["default_area"]
    month = json.loads((DAYS / code / f"{entry['record']['day'][:7]}.json").read_text(encoding="utf-8"))
    got = node(tmp_path, """
        globalThis.fetch = async () => ({ ok: true, json: async () => data.month });
        const { loadDay } = await import("./js/data.js");
        out = await loadDay("00", data.day);""", {"month": month, "day": entry["record"]["day"]})
    assert got == day


def test_what_was_made_is_what_was_used_stored_or_sent(tmp_path):
    day, _ = record_day()
    slots = node(tmp_path, 'const { split } = await import("./js/day.js"); out = split(data);', day)
    assert len(slots) == 48
    for s in slots:
        assert s["made"] == pytest.approx(s["spent"], abs=2)       # each column is rounded to a MW
    assert max(s["exported"] for s in slots) == max(day["export"])
    assert max(s["stored"] for s in slots) > 0


def test_a_blank_series_and_an_unfinished_day_draw_as_far_as_they_go(tmp_path):
    slots = node(tmp_path, 'const { split } = await import("./js/day.js"); out = split(data);',
                 {"n": 2, "demand": [100, 90], "thermal": [120, None], "pumped": [-20, 5], "export": [0, -85]})
    assert [(s["made"], s["spent"]) for s in slots] == [(120, 120), (90, 90)]
    assert slots[1]["released"] == 5 and slots[1]["imported"] == 85 and slots[1]["solar"] == 0


def test_the_page_opens_on_the_recorded_half_hour(tmp_path):
    day, entry = record_day()
    got = node(tmp_path, """
        const d = await import("./js/day.js");
        const slots = d.split(data);
        out = [d.peakSlot(slots), d.dayWords(slots, "Kyushu")];""", day)
    assert got[0] == entry["record"]["slot"]
    assert f"{sum(day['solar']) / 2000:.1f} GWh" in got[1] and f"{sum(day['solar_off']) / 2000:.1f} GWh" in got[1]


def test_corrections_are_told_with_their_size(tmp_path):
    base = {"older_files": 214, "older_files_changed": 0}
    month = {"area": "04", "month": "2026-11", "days_after": [2, 11], "mwh_before": 1520, "mwh_after": 1424}
    none, some = node(tmp_path, """
        const { correctionWords } = await import("./js/tables.js");
        out = data.map((v) => correctionWords(v, { "04": "Chubu" }));""",
                      [{**base, "corrected_months": []}, {**base, "corrected_months": [month]}])
    assert none.startswith("no month's total has changed after it was over") and "guarantee" in none
    assert "Chubu's nov 2026 went from 1,520 to 1,424 MWh switched off, 2 to 11 days after the month ended" in some
    assert "so far by up to 6%" in some and "none of the 214 older monthly files changed" in some


def test_dates_do_not_depend_on_the_readers_time_zone(tmp_path):
    out = node(tmp_path, """
        process.env.TZ = "America/Los_Angeles";
        const u = await import("./js/util.js");
        out = [u.addDays("2024-02-28", 2), u.addDays("2026-03-29", -29), u.daysBetween("2024-03-01", "2026-12-22"),
               u.weekdayName("2026-05-17"), u.slotTime(21), u.slotTime(48)];""")
    assert out == ["2024-03-01", "2026-02-28", 1026, "sunday", "10:30", "24:00"]
