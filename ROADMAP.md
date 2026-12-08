# kaze 風 — 30-day roadmap

**Goal:** japan's shift to renewables, in data. The question running through the month: **on sunny days, parts of japan already make more solar power than the grid can use, so operators switch solar farms off (出力制御, curtailment). when does it happen, why, and can we predict it a day ahead?** Kyushu is where it happens most, so it's the main case; the other areas come along for comparison.

**One rule:** one real, shippable step per day. Each day ends with a pull request that has code with tests, or data plus an analysis note, and one entry in [`LOG.md`](LOG.md).

**One constraint:** the machine that builds most days can't reach Japanese websites (or most of the web) from its shell. So **every data source gets a GitHub Actions fetch workflow**, the same pattern as [tokyo-comps](https://github.com/knowyouareloved/tokyo-comps). The workflow commits the raw data to `data/`, and analysis on later days reads that committed data. If a fetch hasn't run yet, that day's code is built and tested on a small synthetic fixture (labelled `SYNTHETIC`, in `tests/fixtures/`, never in `data/`) and switches to the real data once it lands.

**Honesty rules:** every number in a note comes from a committed file or a cited source. Models are judged on data they never saw (time-based splits, rolling backtests), against simple baselines. "The model didn't beat the baseline" is a valid result and gets written up as one.

Start: day 01 = 2026-12-06 · day 30 = 2027-01-04.

**Workflow:** from day 03, every day is an issue → branch → pull request that Hiro reviews and merges (see [`AGENTS.md`](AGENTS.md)). Each PR has a "your 20 minutes" task so the work stays his.

### Re-plan on 2026-12-07
Days 01–02 were planned around listed companies and their filings (EDINET). On day 02 the direction changed to **data science × environment**, so days 03–30 were rewritten around grid, weather and project data. The EDINET package and the company universe stay in the repo (`kaze/edinet/`, `data/universe.json`) but are no longer the focus. Nothing from days 01–02 was rewritten in `LOG.md`.

---

## Sources

| source | what | access | credit |
|---|---|---|---|
| **Area supply and demand results** (エリア需給実績), published by each of the ten general transmission and distribution operators | 30-minute demand and generation by fuel, including **solar and wind curtailed** (太陽光出力制御量, 風力出力制御量), one CSV per month in a standard format | Kyushu: <https://www.kyuden.co.jp/td_area_jukyu/jukyu.html>, monthly files `csv/eria_jukyu_YYYYMM_09.csv` from 2024-03, Shift-JIS, MW averages; the other areas' pages are recorded in `data/grid/sources.json` on day 05 | credit each operator as the source |
| **Open-Meteo** weather APIs | hourly shortwave radiation, temperature, cloud cover; historical weather (`/v1/archive`) and archived past forecasts (Historical Forecast API) | <https://open-meteo.com/>, no API key | CC BY 4.0, "Weather data by Open-Meteo.com" |
| **JEPX** day-ahead spot market | 30-minute prices, system and area | <https://www.jepx.jp/en/electricpower/market-data/spot/> | credit JEPX |
| **METI FIT/FIP certified facilities** (事業計画認定情報) | every certified solar and wind facility: capacity, municipality, status | <https://www.fit-portal.go.jp/PublicInfo> | Government Standard Terms of Use 2.0: credit + "processed data" notice |

Notes already known from checking the Kyushu files: solar and wind figures are **after** curtailment, so potential output = generated + curtailed; the interconnector column (連系線) is positive for export from Kyushu; the current month is provisional and gets overwritten with final values about a month later.

---

## Week 1: the grid (how much of the power is solar, and how much gets thrown away?)

| Day | Date | Task | Done when |
|---|---|---|---|
| 01 | 12-06 | Roadmap, repo scaffold, CI | `pytest` green in CI |
| 02 | 12-07 | EDINET reader as a reusable package | 36 tests passing (kept from the original plan) |
| 03 | 12-08 | `fetch-grid.yml` + `kaze/grid/fetch.py`: download Kyushu's monthly area files (2024-03 → now) into `data/grid/raw/09/`, raw bytes untouched | workflow runs on `workflow_dispatch` + daily; only changed files are re-committed; URL builder and change detection unit-tested |
| 04 | 12-09 | `kaze/grid/parse.py`: Shift-JIS CSV → tidy table (timestamp JST, area, demand, each fuel, solar, solar_curtailed, wind, wind_curtailed) with validation | 48 slots a day, supply total = demand check, sign of the interconnector documented; `data/grid/tidy/09.csv`; tests on a synthetic fixture |
| 05 | 12-10 | All ten areas: find each operator's page, add the URLs to `data/grid/sources.json`, extend the fetch and parser | files for every area that publishes the standard format; any area that differs is flagged, not forced |
| 06 | 12-11 | First look: solar share of demand by area × month × time of day | `data/grid/summary.json`; an hour × month heatmap per area |
| 07 | 12-12 | Curtailment ledger: curtailment rate = curtailed ÷ (generated + curtailed), curtailment days and hours, by area and month | numbers sanity-checked against the operators' own published rates where they exist; differences explained |
| 08 | 12-13 | `site/grid.html`: heatmaps and the curtailment chart, no build step | renders from committed JSON; checked at 390px and 1440px |
| 09 | 12-14 | Note, `notes/01-when-japan-throws-away-sunshine.md` | 500–800 words; every number traced to `data/` |

## Week 2: why it happens (weather, demand and the calendar)

| Day | Date | Task | Done when |
|---|---|---|---|
| 10 | 12-15 | `fetch-weather.yml` + `kaze/weather.py`: hourly radiation, temperature and cloud cover from Open-Meteo for a documented set of points across Kyushu, 2024-03 → now | raw JSON committed; point list and attribution in `data/weather/sources.json` |
| 11 | 12-16 | Weather → area index: combine points into one Kyushu irradiance index (weights documented), align time conventions (Open-Meteo's hourly value is the mean of the *preceding* hour; grid slots are 30 minutes) | alignment unit-tested on hand-made cases |
| 12 | 12-17 | One modelling table: grid + weather + calendar (weekday, japanese public holidays, golden week, obon) | `data/model/kyushu_daily.csv` and a data-quality report (gaps, outliers, provisional months) |
| 13 | 12-18 | What makes a curtailment day: compare curtailed vs normal days on sunshine, demand, temperature, weekday and month | charts + simple statistics in `notes/` draft; no model yet |
| 14 | 12-19 | First model: logistic regression for "curtailment day, yes or no", time-based train/test split | precision, recall and a confusion matrix on the test period; a dumb baseline (e.g. "sunny weekend in spring") to beat |
| 15 | 12-20 | Read the model: coefficients, where it's wrong and why | an error table of the worst misses with the day's actual conditions |
| 16 | 12-21 | Note, `notes/02-why-the-sun-gets-switched-off.md` | the story told with the week's numbers, limits written down |

## Week 3: forecasting tomorrow's sun

| Day | Date | Task | Done when |
|---|---|---|---|
| 17 | 12-22 | Set up the forecasting problem: target = tomorrow's 48 half-hours of **potential** solar (generated + curtailed) in Kyushu; rolling-origin backtest; MAE and normalised MAE | two baselines scored: persistence (same as today) and the 7-day average for each slot |
| 18 | 12-23 | Use the forecast that was actually available the day before: fetch archived past forecasts (Open-Meteo Historical Forecast API) so the backtest doesn't cheat by using observed weather | leakage check written as a test |
| 19 | 12-24 | Model 1: linear regression on forecast radiation + sun position (computed in code, tested against a known reference) | backtest score vs both baselines |
| 20 | 12-25 | Model 2: gradient boosting (scikit-learn) with the same features | backtest score; the comparison table updated |
| 21 | 12-26 | Error analysis: by season, cloudiness and time of day | where each model fails, with plots |
| 22 | 12-27 | The price side: `fetch-jepx.yml`, then Kyushu's midday price vs solar share | a chart of the midday price dip next to the solar share; method written down |
| 23 | 12-28 | Note, `notes/03-forecasting-kyushus-sun.md` | honest results, including anything that didn't work |

## Week 4: the map and the capstone

| Day | Date | Task | Done when |
|---|---|---|---|
| 24 | 12-29 | `fetch-fit.yml` + `kaze/fit.py`: METI's certified solar and wind facilities for Kyushu's seven prefectures | tidy table; counts match the source files; attribution text in the repo |
| 25 | 12-30 | Where the panels are: capacity by prefecture, municipality and technology; certified vs operating | summary JSON plus the method for messy fields |
| 26 | 12-31 | `site/map.html`: a hand-made SVG map of solar capacity across Kyushu | renders from committed JSON; mobile-checked |
| 27 | 01-01 | Capstone model: "will tomorrow be a curtailment day?" from forecast weather, calendar and recent demand | backtested; probabilities checked for calibration |
| 28 | 01-02 | `predict.yml` + `site/tomorrow.html`: an evening GitHub Action runs the model on the latest forecast and commits the prediction; the page shows tomorrow's probability and the track record so far | the page updates by itself; past predictions are kept, never edited |
| 29 | 01-03 | Note, `notes/04-will-tomorrow-be-curtailed.md` | results, accuracy so far, limits, what i'd do next |
| 30 | 01-04 | Launch: `site/index.html`, README rewrite, LOG wrap-up, deploy to hiroyukisen.com/kaze | live link works; the README tells the story in 2 minutes |

New dependencies (pandas, scikit-learn) are added on the day they're first needed, with a line in LOG.md.

---

### If a day slips
Don't stack two days into one commit. Move the remaining days down, and note in `LOG.md` what changed and why. A fetch that fails (site changed, blocked) is a real result: log it, add a fallback, keep going.
