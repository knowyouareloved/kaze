# kaze 風 — 30-day roadmap

**Goal:** follow japan's money into renewables. Which listed companies are betting on it, what the power is actually worth, where the projects are, and who's raising green money. It ends with one deal model: why mitsubishi walked away from japan's first offshore wind projects.

**One rule:** one real, shippable step per day. Each day ends with a commit that has code with tests, or data plus an analysis note, and one line in [`LOG.md`](LOG.md).

**One constraint:** the machine that builds most days can't reach Japanese websites from its shell. So **every data source gets a GitHub Actions fetch workflow early in its week** (the same pattern as [tokyo-comps](https://github.com/knowyouareloved/tokyo-comps)). The workflow commits the raw data to `data/`, and the analysis on later days reads that committed data. If a fetch hasn't run yet, that day's analysis works on a small synthetic fixture, clearly labelled, and switches to the real data once it lands.

Start: day 01 = 2026-12-06 · day 30 = 2027-01-04.

**Workflow:** from day 03, every day is an issue → branch → pull request that Hiro reviews and merges (see [`AGENTS.md`](AGENTS.md)). Each PR has a "your 20 minutes" task so the work stays his.

---

## Week 1: companies (who is betting on renewables?)

Source: EDINET API v2 (annual securities reports, XBRL→CSV), <https://disclosure2.edinet-fsa.go.jp/>. Needs the `EDINET_API_KEY` repo secret (same key as tokyo-comps). Credit as `出典：EDINET（金融庁）`. Universe: [`data/universe.json`](data/universe.json), checked against the JPX infrastructure fund list <https://www.jpx.co.jp/english/equities/products/infrastructure/issues/index.html>.

| Day | Task | Done when |
|---|---|---|
| 01 | Roadmap, repo scaffold, CI, renewables universe | universe of 18 companies and funds, each with its source; `pytest` green in CI |
| 02 | Extract the EDINET engine from tokyo-comps into `kaze/edinet/` (client, CSV parser, `elements.yaml`), as a reusable package | tokyo-comps' parser tests ported and passing against synthetic fixtures; no network in tests |
| 03 | `fetch-edinet.yml` workflow: find each universe entity's latest annual report and commit the parsed facts to `data/edinet/<code>.json` | workflow runs on `workflow_dispatch` + monthly; facts for the 13 operating companies land in the repo |
| 04 | Infrastructure-fund parser: investment-corporation filings use different XBRL elements (NAV, distributions per unit, units outstanding) | the 5 infra funds parse with provenance; a flag on anything not found |
| 05 | Prices and multiples: EV/EBITDA, P/E, P/B for companies; P/NAV and distribution yield for funds | `data/companies.json` built; unit tests for every formula and edge case (negative earnings, stock splits) |
| 06 | `site/companies.html`: a sortable comps view by segment, EN/JA labels | page renders from the committed JSON; screenshot checked at 390px and 1440px |
| 07 | Week-1 note, `notes/01-who-is-betting.md`: what the market pays for renewables exposure, utilities vs developers vs funds | a 500–800 word note; every number traced to `data/` |

## Week 2: power (what is solar power actually worth?)

Source: JEPX day-ahead spot market, 30-minute prices, system price + 9 areas, yearly CSV downloads, <https://www.jepx.jp/en/electricpower/market-data/spot/>. Credit JEPX as the source.

| Day | Task | Done when |
|---|---|---|
| 08 | `fetch-jepx.yml`: download the yearly spot CSVs (last 5 fiscal years plus the current one) into `data/jepx/raw/` | raw files in the repo; the workflow is safe to re-run (it only downloads files that changed) |
| 09 | `kaze/jepx.py`: parse to a tidy table (date, slot 1–48, system + area prices), with validation (48 slots/day, DST-free JST) | tidy parquet/CSV in `data/jepx/`; tests on a synthetic fixture |
| 10 | Area statistics: monthly mean/peak/off-peak by area, the east–west spread, market-split rate | `data/jepx/monthly.json`; tests |
| 11 | Solar capture price vs baseload: price weighted by a documented solar generation shape, compared per area and month | capture rate (solar ÷ baseload) by area-year; the method and its limits written down |
| 12 | Midday collapse: count of ¥0.01/kWh hours and of midday-dip hours, by area and year | a table plus a chart showing where and when it's getting worse |
| 13 | `site/power.html`: area price heatmaps and capture-rate chart | renders from committed JSON, mobile-checked |
| 14 | Note, `notes/02-the-duck-curve-in-yen.md` | the duck curve explained with the actual yen numbers, and what it means for FIT vs FIP projects |

## Week 3: projects (where are they, who owns them, what never got built?)

Source: METI FIT/FIP certified business-plan disclosure (事業計画認定情報), published monthly per prefecture, <https://www.fit-portal.go.jp/PublicInfo>. Government Standard Terms of Use 2.0 (compatible with CC BY 4.0): you may reuse it if you credit the source and add a "processed data" notice.

| Day | Task | Done when |
|---|---|---|
| 15 | `fetch-fit.yml`: download the monthly disclosure for all 47 prefectures into `data/fit/raw/` | raw files in the repo, plus the attribution text |
| 16 | `kaze/fit.py`: normalise into one table (facility ID, operator, technology, kW, prefecture, municipality, certification date, operation start, FIT end) | schema tests; counts per prefecture match the source files |
| 17 | Capacity map: an SVG tile-grid map of Japan by prefecture and technology | `site/projects.html` v0 with the map |
| 18 | Who owns it: normalise operator names, top owners and concentration (HHI) by technology | the top-20 owners table, with the method for matching operator names documented |
| 19 | The unbuilt pipeline: certified but not operating, by technology and certification year | an "unbuilt GW" chart; flag where the data can't tell |
| 20 | The FIT expiry wave: capacity leaving FIT by year (卒FIT), and what it would earn at week-2 capture prices | an expiry-wave chart; links week 2 and week 3 |
| 21 | Note, `notes/03-where-the-panels-are.md`, and finish the projects page | note plus page, mobile-checked |

## Week 4: money and the capstone (who pays, and why did mitsubishi walk?)

Sources: JPX ESG Bond Information Platform (green, social, sustainability, sustainability-linked and transition bonds; Excel download), <https://www.jpx.co.jp/english/corporate/sustainability/esg-investment/products/03.html>. For the capstone: public statements and reporting on round 1. Every input is cited, and nothing is invented.

| Day | Task | Done when |
|---|---|---|
| 22 | `fetch-esg-bonds.yml` plus `kaze/bonds.py`: ingest the platform's Excel download | a tidy bond table; tests |
| 23 | Green bond tracker: issuance by year, label and issuer type; link issuers to the universe | `site/money.html` v0 |
| 24 | `kaze/projfin.py`: offshore wind project-finance model v0 (capex, opex, capacity factor, degradation, WACC → LCOE) | tested against textbook cases computed by hand |
| 25 | Revenue regimes: FIT vs FIP (premium on top of market) vs merchant, using week-2 capture prices → equity IRR, DSCR | the model returns IRR and DSCR for each regime; tests |
| 26 | Sensitivities: capex inflation, yen, interest rates, capacity factor, plus a tornado chart | sensitivity table plus chart |
| 27 | Round-1 inputs: a sourced table of auction results, capacities and timelines, plus the cost drivers in public reporting | `data/round1_sources.json`, with every number linked |
| 28 | Note, `notes/04-why-mitsubishi-walked-away.md`: run the model on 2021 vs 2025 assumptions and show where the economics broke | the capstone note; every assumption cited or clearly marked as an assumption |
| 29 | `site/offshore.html`: an interactive version of the model (sliders for capex, rates, price) | runs in the browser, no backend |

## Launch

| Day | Task | Done when |
|---|---|---|
| 30 | Launch: `site/index.html` tying the four layers together, README rewrite, LOG wrap-up, deploy to GitHub Pages at hiroyukisen.com/kaze, add kaze to hiroyukisen.com/projects | live link works; README tells the story in 2 minutes |

---

### If a day slips
Don't stack two days into one commit. Move the remaining days down, and note in `LOG.md` what changed and why. A fetch that fails (site changed, blocked) is a real result: log it, add a fallback, keep going.
