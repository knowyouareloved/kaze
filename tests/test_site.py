"""Checks on the static page in site/ (day 12): it has no build step, so
nothing else would notice a broken link. No network, no browser."""
from __future__ import annotations

import gzip
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import yaml

from kaze import sitedata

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
    # v2: and the default day as a picture
    assert shown == {f"heatmaps/{p.name}" for p in (SITE / "heatmaps").glob("*.svg")} | {"data/days/record.svg"}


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


# --- v2: the page in modules ---

SCRIPTS = [SITE / "app.js", *sorted((SITE / "js").glob("*.js"))]


def test_every_import_exists_and_is_used_as_exported():
    """No build step means nothing else would notice a renamed function: the
    page would just stay empty."""
    for path in SCRIPTS:
        text = path.read_text(encoding="utf-8")
        for names, target in re.findall(r'^import (.+?) from "(\./[^"]+)";', text, re.M | re.S):
            file = (path.parent / target).resolve()
            assert file.is_file(), f"{path.name}: {target}"
            exported = set(re.findall(r"^export (?:async )?(?:function|const) ([\w$]+)", file.read_text(encoding="utf-8"), re.M))
            if star := re.match(r"\* as (\w+)", names):
                wanted = set(re.findall(rf"\b{star[1]}\.(\w+)", text))
            else:
                wanted = {n.strip() for n in names.strip("{} \n").split(",") if n.strip()}
            assert wanted <= exported, f"{path.name} wants {sorted(wanted - exported)} from {target}"


def test_modules_are_preloaded():
    """Without this the browser finds them one after the other."""
    listed = {a["href"] for a in index().all("link") if a.get("rel") == "modulepreload"}
    assert listed == {f"js/{p.name}" for p in SCRIPTS[1:]}


def test_the_page_asks_no_other_server_for_anything():
    for path in [*SCRIPTS, SITE / "style.css"]:
        urls = set(re.findall(r"https?://[^\s\"')`]+", path.read_text(encoding="utf-8")))
        assert urls <= {"http://www.w3.org/2000/svg"}, path.name


def test_data_never_becomes_html():
    for path in SCRIPTS:
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", path.read_text(encoding="utf-8")), path.name


def test_every_id_the_scripts_look_up_is_in_the_page():
    ids = {a["id"] for _, a in index().tags if "id" in a}
    wanted = {m for p in SCRIPTS for m in re.findall(r'\$\("#([\w-]+)', p.read_text(encoding="utf-8"))}
    assert wanted and wanted <= ids, sorted(wanted - ids)


def test_controls_have_names():
    page = index()
    labelled = page.all("select") + page.all("input")
    assert len(page.all("label")) >= len(labelled) == 3
    (day,) = [a for a in page.all("input") if a.get("type") == "date"]
    assert day["id"] == "date"


def test_the_day_colours_are_the_same_in_the_picture_and_the_page():
    text = (SITE / "js" / "day.js").read_text(encoding="utf-8")
    for key in ("solar", "solar_off"):
        assert re.search(rf'key: "{key}", name: "[^"]+", colour: "{sitedata.INK[key]}"', text)


def test_first_visit_stays_light():
    """Everything the page loads before the reader does anything, as gzip: the
    budget is 150 kB. The font is already compressed."""
    days = json.loads((SITE / "data" / "days" / "index.json").read_text(encoding="utf-8"))
    code = days["default_area"]
    first = [SITE / "index.html", SITE / "style.css", *SCRIPTS, *(SITE / "data").glob("*.json"),
             SITE / "data" / "days" / "index.json", SITE / "data" / "days" / code / "index.json",
             SITE / "data" / "days" / code / f"{days['areas'][code]['record']['day'][:7]}.json"]
    size = sum(len(gzip.compress(p.read_bytes(), 6)) for p in first) + (SITE / "fonts" / "space-grotesk.woff2").stat().st_size
    assert size < 150_000, size


def test_fetch_workflow_rebuilds_the_day_files_before_the_commit():
    steps = yaml.safe_load((WORKFLOWS / "fetch-grid.yml").read_text(encoding="utf-8"))["jobs"]["fetch"]["steps"]
    runs = [s.get("run", "") for s in steps]
    order = [next(i for i, r in enumerate(runs) if cmd in r) for cmd in
             ("kaze.grid.curtailment", "kaze.grid.revisions", "kaze.grid.finality", "kaze.sitedata", "git add")]
    assert order == sorted(order)          # it reads what the three before it write


def test_a_store_built_from_doubtful_files_is_not_kept():
    """The store trusts the manifests' checksums, so a file that doesn't match its own
    would be served from the cache for ever."""
    steps = yaml.safe_load((WORKFLOWS / "fetch-grid.yml").read_text(encoding="utf-8"))["jobs"]["fetch"]["steps"]
    gate = next(i for i, s in enumerate(steps) if "kaze.data.provenance --verify" in s.get("run", ""))
    save = next(i for i, s in enumerate(steps) if "cache/save" in s.get("uses", ""))
    assert gate < save
    assert f"steps.{steps[gate]['id']}.outcome == 'success'" in steps[save]["if"]


def test_share_image_is_there_at_the_size_the_page_says():
    meta = {a.get("property"): a["content"] for a in index().all("meta") if "property" in a}
    png = (SITE / meta["og:image"].removeprefix("https://hiroyukisen.com/kaze/")).read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) < 100_000
    assert [int.from_bytes(png[i:i + 4], "big") for i in (16, 20)] == [
        int(meta["og:image:width"]), int(meta["og:image:height"])]


# --- the closing section, and three things a first visitor could trip over ---

def closing_section() -> str:
    text = (SITE / "index.html").read_text(encoding="utf-8")
    return text[text.index('id="continued"'):text.index("</main>")]


def test_the_open_questions_quote_the_research_note():
    """These numbers are typed into the page, so nothing would update them if the
    note's numbers moved. Then this fails, and the page has to be read again."""
    shown = {k: v["shown"] for k, v in json.loads((ROOT / "notes" / "r1-numbers.json").read_text(encoding="utf-8"))["numbers"].items()}
    items = re.findall(r"<p>(.+?)</p>", closing_section().split("</ul>")[0].split("<ul", 1)[1], re.S)
    night, hokuriku, kyushu = (set(re.findall(r"\d+\.\d+%?|\d+%", p)) for p in items)
    assert night == set()
    assert hokuriku == {shown["hok_year_ours"], shown["hok_year_pub"]}
    assert kyushu == {shown[k] for k in ("rate_09_2024", "rate_09_2025", "rate_09_2026", "kyu_may_share")}


def test_links_into_the_repo_lead_to_files_that_exist():
    blob = "https://github.com/knowyouareloved/kaze/blob/main/"
    paths = [a["href"].removeprefix(blob) for a in index().all("a") if a["href"].startswith(blob)]
    assert "notes/r1-anatomy-of-curtailment.md" in paths and "ROADMAP.md" in paths
    for path in paths:
        assert (ROOT / path).is_file(), path


def test_the_sticky_row_never_covers_what_has_the_focus():
    """Going backwards with shift+tab, the browser scrolls a control only just into
    view, which is behind the sticky row unless the page says how tall that is."""
    css = (SITE / "style.css").read_text(encoding="utf-8")
    assert re.search(r"^html \{[^}]*scroll-padding-top: \d+px", css, re.M)
    assert "scroll-margin-top" not in css       # the two add up
