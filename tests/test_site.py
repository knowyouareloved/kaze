"""Checks on the static page in site/ (day 12): it has no build step, so
nothing else would notice a broken link. No network, no browser."""
from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
WORKFLOWS = ROOT / ".github" / "workflows"


class Page(HTMLParser):
    def __init__(self, text: str):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def all(self, tag: str) -> list[dict]:
        return [a for t, a in self.tags if t == tag]


def index() -> Page:
    return Page((SITE / "index.html").read_text(encoding="utf-8"))


def test_every_local_file_exists_and_is_relative():
    page = index()
    refs = ([a["href"] for a in page.all("link")] + [a["src"] for a in page.all("script") + page.all("img")])
    local = [r for r in refs if not r.startswith("data:")]
    assert local
    for ref in local:
        # the site lives under /kaze/, so a leading slash would leave it, and an
        # https:// one would mean a request to someone else's server
        assert not ref.startswith("/") and "://" not in ref, ref
        assert (SITE / ref).is_file(), ref


def test_files_named_in_css_and_js_exist():
    assert 'url("fonts/space-grotesk.woff2")' in (SITE / "style.css").read_text(encoding="utf-8")
    assert 'fetch("data/areas.json")' in (SITE / "app.js").read_text(encoding="utf-8")
    assert (SITE / "fonts" / "space-grotesk.woff2").is_file()
    assert (SITE / "fonts" / "OFL.txt").is_file()   # the font's licence travels with it
    assert (SITE / "data" / "areas.json").is_file()


def test_ids_the_script_uses_are_in_the_page():
    ids = {a["id"] for _, a in index().tags if "id" in a}
    assert {"area", "map", "legend", "headline", "caption", "months", "rates", "areas",
            "live", "status", "credits", "h-map"} <= ids


def test_basics_for_phones_and_screen_readers():
    page = index()
    assert page.all("html")[0]["lang"] == "en"
    viewport = next(a for a in page.all("meta") if a.get("name") == "viewport")
    assert "width=device-width" in viewport["content"] and "user-scalable" not in viewport["content"]
    assert len(page.all("h1")) == 1
    assert all(a.get("alt") for a in page.all("img"))


def test_without_javascript_every_area_has_its_image():
    shown = {a["src"] for a in index().all("img")}
    assert shown == {f"heatmaps/{p.name}" for p in (SITE / "heatmaps").glob("*.svg")}


def test_committed_page_data_has_what_the_script_reads():
    page = json.loads((SITE / "data" / "areas.json").read_text(encoding="utf-8"))
    assert page["fiscal_years"] == sorted(page["fiscal_years"])
    for a in page["areas"]:
        assert {"code", "name", "credit", "first", "last", "fiscal_years", "months",
                "solar_share", "curtailed_share"} <= set(a)
        assert {"fiscal_year", "complete", "solar_curtailed_mwh", "solar_rate", "material_days"} <= set(a["fiscal_years"][-1])


def test_fetch_workflow_rebuilds_and_commits_the_page_data():
    steps = yaml.safe_load((WORKFLOWS / "fetch-grid.yml").read_text(encoding="utf-8"))["jobs"]["fetch"]["steps"]
    runs = [s.get("run", "") for s in steps]
    order = [next(i for i, r in enumerate(runs) if cmd in r) for cmd in
             ("kaze.grid.summary", "kaze.grid.curtailment", "kaze.publish", "git add")]
    assert order == sorted(order)
    assert "site/data" in runs[order[-1]]


def test_publish_workflow_follows_the_fetch_by_its_real_name():
    fetch = yaml.safe_load((WORKFLOWS / "fetch-grid.yml").read_text(encoding="utf-8"))
    pages = yaml.safe_load((WORKFLOWS / "pages.yml").read_text(encoding="utf-8"))
    on = pages[True]   # yaml 1.1 reads the key `on` as true
    assert on["workflow_run"]["workflows"] == [fetch["name"]]
    upload = next(s for s in pages["jobs"]["publish"]["steps"] if "upload-pages-artifact" in s.get("uses", ""))
    assert upload["with"]["path"] == "site"
