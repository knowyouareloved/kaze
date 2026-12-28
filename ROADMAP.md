# kaze 風 — roadmap (60 days)

**Goal:** a live, public forecast of japan's solar power, and of when it will be switched off (出力制御, curtailment), built with serious, honest machine learning. Every evening kaze predicts tomorrow for each grid area, with uncertainty, publishes it at hiroyukisen.com/kaze, and scores itself against what actually happened.

**The question:** on sunny days parts of japan make more solar power than the grid can use, so operators switch solar farms off. when does it happen, why, and can it be predicted a day ahead well enough to be useful?

**One rule:** one real, shippable step per day, as a pull request that Hiro reviews and merges, with a "your 20 minutes" task (see [`AGENTS.md`](AGENTS.md)).

**Honesty rules:** every number in a note comes from a committed file or a cited source. Models are judged only on data they never saw (rolling, time-based backtests), always against simple baselines and a physics baseline. Live predictions are append-only and never edited after the fact. "The model didn't beat the baseline" is a valid result and gets written up as one.

**One constraint:** the machine that builds most days can't reach the data sources from its shell, so **every source has a GitHub Actions workflow** that fetches it and commits the raw files to `data/`. Code is built and tested on small synthetic fixtures (`tests/fixtures/`, labelled `SYNTHETIC`) and runs on the real data in Actions.

Start: day 01 = 2026-12-06 · day 60 = 2027-02-03. Language: English.

### Change log
- **2026-12-07:** re-planned from listed companies and filings to grid, weather and curtailment data (data science × environment). Days 01–02 kept as they were.
- **2026-12-08:** extended from 30 to 60 days and upgraded to a **live public product** plus **serious ML** (probabilistic forecasts, calibration, experiment tracking, monitoring, retraining). The old week 3 price analysis (JEPX) was dropped to make room; it can come back as a stretch.

---

## Sources

| source | what | access | credit |
|---|---|---|---|
| **Area supply and demand results** (エリア需給実績), each of the ten grid operators | 30-minute demand and generation by fuel, including **solar and wind curtailed** (太陽光出力制御量, 風力出力制御量), one CSV per month | Kyushu: <https://www.kyuden.co.jp/td_area_jukyu/jukyu.html>, `csv/eria_jukyu_YYYYMM_09.csv` from 2024-03, Shift-JIS, MW averages, current month updated within about an hour of real time; other areas in `data/grid/sources.json` | credit each operator |
| **Open-Meteo** | observed hourly weather (`/v1/archive`), archived past forecasts (historical forecast data), and the live forecast | <https://open-meteo.com/>, no API key | CC BY 4.0, "Weather data by Open-Meteo.com" |
| **METI FIT/FIP certified facilities** (事業計画認定情報) | certified facilities (solar 20 kW and up) with output and address, one .xlsx per prefecture, monthly | <https://www.fit-portal.go.jp/PublicInfo> | Government Standard Terms of Use 2.0 (CC BY 4.0 compatible): credit + "processed data" notice |
| **MIC municipality codes** (全国地方公共団体コード) | official municipality list, to place addresses | <https://www.soumu.go.jp/denshijiti/code.html> | 公共データ利用規約 1.0: credit + "processed" |

Known from the real Kyushu files: solar and wind are **after** curtailment, so potential output = generated + curtailed; the interconnector column (連系線) is positive for export; the current month is provisional and gets overwritten later.

## Stack
Python 3.11+, pandas, DuckDB + Parquet, pvlib, LightGBM, scikit-learn, Optuna, SHAP, pytest, ruff; GitHub Actions for every scheduled job; a static site with no build step on GitHub Pages. Each library is added on the day it's first needed, with a line in LOG.md.

---

## Phase 1 · the data foundation (days 04–14)

Get every area's half-hourly grid data into one clean, validated, queryable store, and see what's in it.


> **Plan change 2026-12-11 (plan/scale-up):** my direction is big data engineering with a focus on ML, so kaze should show the data engineering, not only the forecast. Changes: day 08 (incremental, partitioned store), day 14 (history backfill instead of a buffer day), day 22 (features in DuckDB SQL), day 48 (scale report with benchmarks), day 50 and 56 (Docker), day 58 (architecture + "how it scales"). Honest about size: about ten areas × ten years × 48 slots a day is a few million rows, medium data, so the point is clean engineering that would scale, not pretending it's huge. Days 24 and 52 stay buffer days.

| Day | Date | Task | Done when |
|---|---|---|---|
| 01 | 12-06 | Roadmap, repo scaffold, CI | `pytest` green in CI ✅ |
| 02 | 12-07 | EDINET reader as a reusable package (first plan) | 36 tests passing ✅ |
| 03 | 12-08 | `fetch-grid.yml` + `kaze/grid/fetch.py`: Kyushu's monthly area files | 64 tests; first real files landed 2026-12-08 (2024-03 → 2026-12) ✅ |
| 04 | 12-09 | `kaze/grid/parse.py`: Shift-JIS CSV → tidy, validated half-hour table for Kyushu | 48 slots a day, supply total = demand check, interconnector sign documented; tests on a synthetic fixture plus a check on the real files ✅ (118 tests; all 34 real files validate, sign in `data/grid/FORMAT.md`) |
| 05 | 12-10 | All ten areas: find each operator's page, record URLs + credit in `data/grid/sources.json`, extend fetch and parser | files for every area that publishes the standard format; any area that differs is flagged, not forced ✅ (all ten in `sources.json`; 5 urls verified on the operators' pages and fetched daily, 4 flagged until probed, Chubu's url not found; 146 tests. real files land when the workflow runs on main) |
| 06 | 12-11 | First look: solar share by area × month × time of day | `data/grid/summary.json`; an hour × month heatmap per area ✅ (nine areas; needed the parser to read the other eight areas first: slot-start times, opposite 連系線 sign, UTF-8, blank cells; 199 tests) |
| 07 | 12-12 | Curtailment ledger: curtailment rate = curtailed ÷ (generated + curtailed), days and hours, by area and month | sanity-checked against the operators' own published figures where they exist; differences explained ✅ (`data/grid/CURTAILMENT.md`; FY2024 vs the government's area table: 5 areas agree, Kansai + Shikoku agree together (Awaji), Hokuriku differs and isn't explained yet, Chubu and Okinawa have no FY2024 files; Kyushu's days match OCCTO's 128 month by month once days under 20 MWh are left out; 228 tests) |
| 08 | 12-13 | One store, built to scale: every area's tidy data in Parquet partitioned by area/year/month, rebuilt **incrementally** from the fetch manifest (only months whose bytes changed are rewritten); DuckDB as the query layer; `kaze.data.load()` as the single entry point | one DuckDB query reproduces day 07's ledger; a test proves an unchanged month is not rewritten; rows, file sizes and load time logged in `data/STORE.md` ✅ (270 monthly partitions, 387,022 rows, 13.2 MB Parquet vs 32.4 MB CSV; the SQL ledger matches all 29 area × fiscal-year rows; store not in git, kept between workflow runs by actions/cache; Chubu's yearly zips not read yet (day 14); 259 tests) |
| 09 | 12-14 | Data contracts: schema and range checks on every load (types, slot count, non-negative curtailment, totals), failing loudly | a deliberately broken fixture fails the check with a clear message ✅ (`kaze/data/contract.py`: 24 rules, 18 errors + 6 warnings, run by every `load()`; `tests/fixtures/grid/SYNTHETIC_broken_…` parses fine but breaks 5 rules, each named with row and file; all nine areas with files pass, Kansai's −3 MW wind curtailment is the one known exception; the fetch workflow checks every area after each refresh; 306 tests) |
| 10 | 12-15 | Provisional vs final data: the current month is provisional and gets overwritten; keep snapshots and measure how much values change | a revision report: how big revisions are and which columns move; the rule the models will follow ✅ (`data/grid/REVISIONS.md`, rebuilt on every fetch; the snapshots are the git history of the raw files, read back by `as_of()`; rule: a day counts as truth from D+2, features only from what was recorded at issue time; no month has gone from provisional to final yet, so that step is still to be measured; 338 tests) |
| 11 | 12-16 | Calendar features: japanese public holidays, golden week, obon, new year, school holidays where documented | `kaze/calendar.py` with tests against known dates, sources cited ✅ (holidays read from the Cabinet Office list, 1955 to 2027, refreshed by `fetch-calendar.yml`; school breaks documented for nine areas, one place each, Hokkaido's summer and winter only as a window and Okinawa not at all; `data/CALENDAR.md`: all 23 days Tokyo has curtailed solar were weekends or holidays; 418 tests) |
| 12 | 12-17 | `site/` skeleton on GitHub Pages at hiroyukisen.com/kaze: one static page with the week's heatmaps, no build step | page live, mobile-checked at 390px and 1440px ✅ built and checked at both widths; live since 2026-12-18 (Pages on, first deploy by `pages.yml` when #31 merged). numbers from `site/data/areas.json`, refreshed after every fetch by `fetch-grid.yml` and published by `pages.yml`; found that Kyushu reports a little solar at night since 2026-11-01 (`data/grid/FORMAT.md`); 436 tests |
| 13 | 12-18 | Week note, `notes/01-when-japan-throws-away-sunshine.md` | 500–800 words; every number traced to `data/` ✅ (done 12-19; 779 words, 39 numbers; `notes/01-numbers.py` recomputes each one from the store with data up to 2026-11-30 and checks 26 claims made in words, `kaze/notes.py` fails if the note has a number it doesn't know; 458 tests) |
| 14 | 12-19 | History backfill: every month each operator still publishes before 2024-03 (older formats back to 2016 where available), parsed by format-specific readers into the same store | each older format has its own reader and tests on a synthetic fixture; rows per area per year logged; areas or years that can't be read are listed, not dropped silently; the Chubu line on the web page updated ✅ partly (done 12-20): Chubu's yearly zips read, so it starts 2024-03 like Kyushu and its FY2024 curtailment agrees with the government's table; Tokyo's hourly `area-YYYY.csv` (FY2016–2023) fetched once and read by `kaze/grid/legacy.py` into an hourly table in the same store (`load_hourly()`), tested on a SYNTHETIC fixture, real files land when the workflow runs on main; `data/grid/BACKFILL.md` lists rows per area per year and, for the other eight areas, why their older files aren't read (urls not recorded or not verified); 505 tests. **left:** the other areas' older formats, one verified url at a time (buffer day 24) |

## Phase 2 · weather and physics (days 15–24)

Bring in the weather that was actually *forecast* at the time, and a physics model of what panels should produce.

| Day | Date | Task | Done when |
|---|---|---|---|
| 15 | 12-20 | `fetch-weather.yml` + `kaze/weather/`: observed hourly radiation, temperature, cloud cover from Open-Meteo for a documented point grid per area | raw JSON committed; point list and attribution in `data/weather/sources.json` ✅ partly (done 12-21): 46 points (one per prefectural office, areas 01–09) with rule, limits, licence and credit in `data/weather/sources.json`; ERA5 pinned, JST, one raw JSON per point per month, newest first within a budget of 400 a run (about 15 runs back to 2016-04), each file checked, `data/weather/WEATHER.md` rebuilt each run; tested on a SYNTHETIC month; **raw JSON lands when the workflow runs on main** (the build machine can't reach Open-Meteo). also fixed day 14's reader for the real Tokyo hourly files (names in the row under DATE,TIME): all eight read, 68,688 hourly rows; 565 tests |
| 16 | 12-21 | Archived forecasts: Open-Meteo's historical forecast data, i.e. what the forecast said the day before, for the same points | stored separately from observed weather; a leakage test proves models can only see data issued before the cut-off ✅ (done 12-22): from the Previous Model Runs API instead (the Historical Forecast API stitches the first hours of each run, close to an analysis, so it would leak); JMA MSM at leads 1 and 2 days, one raw JSON per point per month under `data/weather/raw/forecast/`; every row has `available_by`, `as_of()` keeps only what was known at the issue time (default 18:00 JST the day before, 6 h publishing lag assumed): hours up to noon from lead 1, the afternoon from lead 2; leakage test overwrites everything known after the cut-off and nothing a model sees changes; tested on SYNTHETIC responses, **raw files land when the workflow runs on main**; also HQ motion 31: Tohoku logged as an operator-announced outage (`data/grid/OUTAGES.md`); 599 tests |
| 17 | 12-22 | Where the panels are: METI's certified solar facilities per prefecture (fit-portal), aggregated to capacity per area and municipality | tidy capacity table with attribution; if a download isn't machine-readable, the fallback (documented weights) is logged ✅ (done 12-23): the portal's files are machine-readable (one .xlsx per prefecture, monthly, release 2026-11-30 read on 12-23), so no fallback was needed; `fetch-capacity.yml` + `kaze/capacity/` download them when the release date is new, refuse an unknown layout, match each address to a municipality with MIC's code list (on the build machine all 47 real files read and all but 2 of 389,546 addresses matched) and commit capacity per municipality, prefecture and area (`data/capacity/*.csv`, `CAPACITY.md`); the Excel files (about 84 MB, with operators' names and phone numbers) aren't committed, only their SHA-256; solar under 20 kW isn't in the source; 5 prefectures served by two operators are flagged, not split yet; **tables land when the workflow runs on main**; also HQ motion 7: CI installs from `uv.lock`; 978 tests with main (v2) merged in |
| 18 | 12-23 | Capacity-weighted weather: combine points into one irradiance index per area, weighted by installed solar capacity | weights documented; index unit-tested on hand-made cases ✅ (done 12-24): `kaze/weather/index.py`: each point weighted by its prefecture's operating certified solar output (`data/capacity/prefecture.csv`, day 17), every weather column weighted the same way, forecasts kept apart by lead; an hour with a point missing has no index instead of one averaged over the rest (`min_coverage`); rule and limits in the module docstring and `data/weather/INDEX.md`, which both fetch workflows rebuild; equal weights only as a labelled fallback; 36 tests on hand-made SYNTHETIC cases; **the real weights land when `fetch-capacity.yml` first runs on main (scheduled 25 Dec)**; also HQ motion 8: ANRE's FY2026 outlook per area in `data/benchmarks/` (rule-change dates left out, no official source read); 1,028 tests |
| 19 | 12-24 | Sun geometry and clear-sky with `pvlib`: sun elevation, clear-sky irradiance, clear-sky index per slot | checked against pvlib's reference examples ✅ (done 12-25): `kaze/physics/clearsky.py`: NREL SPA sun position and the Ineichen–Perez clear sky with pvlib's Linke turbidity climatology, at each point's ERA5 grid cell, as the **mean over each interval** (5-minute samples), by grid slot (slot start) and by Open-Meteo hour (hour ending at the label); kt* = GHI ÷ clear-sky GHI, NaN below 20 W/m²; `area_slots()` weights the points like the day 18 index. checked against pvlib 0.16.2's own test examples (the SPA paper's Golden example to 1e-6°, the Tucson Ineichen inputs and output, the Linke lookup) and against `kaze/sun.py` (within 0.02°); `data/weather/CLEARSKY.md` on all 1,200 real observed point-months: median daylight kt* 0.77, none above 1.2 once the clear sky is at least 200 W/m², never above the top of the atmosphere, and the centroid test confirms ERA5's label is the end of the hour (−0.9 min against +59.1 for hour-start, +29.1 for instant); new library: pvlib (with h5py, scipy); 1,063 tests |
| 20 | 12-25 | Physics baseline: a simple PV model (irradiance → expected solar output per area, scaled to history) | a first forecast that needs no machine learning; its error measured ✅ (done 12-26): `kaze/physics/pv.py`: plane of array on panels assumed 20° south (pvlib isotropic), Faiman cell temperature, PVWatts, weighted like the day 18 index; `kaze/physics/baseline.py`: × the area's effective capacity, refitted each day from the last 28 days known at 18:00 the day before (truth from D+2 and no newer than the area's publishing delay), against solar generated + curtailed; fed with MSM forecasts as known at the issue time it's the first day-ahead forecast. `data/baselines/PHYSICS.md` on 5,086 area-days (2025-04-17 → 2026-11-29): hourly nMAE 19.9% over all nine areas (17.6% Kyushu to 24.8% Hokkaido) against 43.9% for persistence and 36.5% for a 7-day mean; 15.7% on the observed weather instead (what a perfect weather forecast would leave); worst in winter in Hokuriku (40.2%); scored by hour, slots need day 21; 1,122 tests |
| 21 | 12-26 | Time alignment: hourly weather (backward-averaged) vs 30-minute grid slots, JST throughout | alignment tests on hand-made cases, including the slot that ends at 0:00 ✅ (done 12-27): `kaze/align.py` holds the rules: a slot sits in the hour labelled floor(start) + 1 h, so the slot ending at 0:00 goes to the hour labelled 00:00 the next day (the next month's file on a month's last day) and stays on its own day; hour means go onto slots by a clear-sky split (each hour shared between its two slots by day 19's clear sky, so they average back to the hour), or a step, or a centre interpolation; instants (temperature, cloud) by a straight line between labels; nothing missing is filled, naive times are refused; 34 tests on SYNTHETIC hand-made cases (midnight, month and year end, UTC input, sunrise, every slot of 2024). `kaze/physics/slots.py` + `data/baselines/SLOTS.md` put the physics forecast on slots: day-ahead slot nMAE 20.2% with the clear-sky split (default fixed before scoring) against 20.1% by hour on the same 6,848 area-days, 21.9% for a step, 20.8% centre, 35.8% with the label read as the hour's start; in the sunrise hour the first half hour has 6.3% of the actual energy, 5.5% with the split, 50% with a step; on the real files every slot ending at 0:00 inside the weather found its hour (286 in the next month's file); 1,168 tests |
| 22 | 12-27 | Feature pipeline as DuckDB SQL over the Parquet store (not row-by-row pandas): one function builds the feature table for any area and date range, cached by input hash | same inputs → same features, byte for byte (test); build time for all areas × all years logged ✅ (done 12-28): `kaze/features/sql.py` is one DuckDB query over the store's Parquet partitions and the archived forecasts as Parquet: one row per area × day × slot with the calendar, the same slot on the newest known day and over 7 days (window functions), curtailment over 7 and 28 days and days since the last ≥ 20 MWh day, the forecast weather known at 18:00 the day before (freshest lead by `QUALIFY`, capacity-weighted, on slots by `kaze.align`'s hour rule) and `target_*` labels; grid history stops at `known_through` (3 days back, Hokkaido 9, Tohoku 56). `kaze/features/pipeline.py` caches by the sha256 of every input; DuckDB on one thread because 3 runs on 2 threads gave 3 different files (float sums in another order). `data/features/FEATURES.md`: 458,784 rows (9 areas, 2024-02-01 → 2026-12-28), all areas × all days in 2.12 s cold, 0.17 s from the cache, 17.8 s once to read the weather json; SQL vs the pandas code: weather within 4.5e-13, grid lags exact, 0 cut-off mismatches; 37 new tests on SYNTHETIC data (leakage, gaps, cache), 1,201 tests |
| 23 | 12-28 | Week note, `notes/02-weather-physics-and-the-panels.md` | what the physics baseline gets right and wrong, with numbers |
| 24 | 12-29 | Buffer / catch-up day | tests green; LOG says what was caught up |

## Phase 3 · serious ML (days 25–38)

Forecast tomorrow properly: honest backtests, uncertainty, calibrated probabilities, every experiment recorded.

| Day | Date | Task | Done when |
|---|---|---|---|
| 25 | 12-30 | Backtest harness: rolling-origin evaluation (train on the past, predict the next day, step forward), never a random split | harness tested on a toy series where the right answer is known |
| 26 | 12-31 | Baselines in the harness: persistence, 7-day slot average, physics baseline | scores on MAE, normalised MAE, per area and season |
| 27 | 01-01 | Experiment ledger: every run records config, data hash, code version and metrics in `experiments/ledger.jsonl`; a `kaze report` command compares runs | two runs with different settings compared in one table |
| 28 | 01-02 | Gradient boosting (LightGBM) on the feature table for tomorrow's 48 solar slots | backtest vs baselines; feature importance saved |
| 29 | 01-03 | Probabilistic forecasts: quantile models (10th, 50th, 90th percentile) | pinball loss and interval coverage reported |
| 30 | 01-04 | Calibration: conformal prediction on top of the quantiles so an 80% range really contains the truth about 80% of the time | coverage on held-out days close to target; reliability plot |
| 31 | 01-05 | Curtailment classifier: probability that tomorrow (and each slot) is curtailed, from the solar forecast, demand forecast inputs and calendar | Brier score, ROC-AUC, precision/recall vs a simple rule baseline |
| 32 | 01-06 | Probability calibration for the classifier (isotonic / Platt) and a reliability diagram | calibrated probabilities beat raw ones on held-out data, or the log says they didn't |
| 33 | 01-07 | Hyperparameter search with Optuna inside the backtest (time-aware, small budget) | best settings recorded in the ledger; gain vs default reported honestly |
| 34 | 01-08 | Explainability: SHAP values for the solar and curtailment models; which features drive a curtailment day | plots + a short write-up of what the model learned and whether it makes physical sense |
| 35 | 01-09 | Error analysis: worst days by season, cloud regime, holiday; where uncertainty is too narrow | an error table with each bad day's actual conditions |
| 36 | 01-10 | All areas: train and backtest the pipeline for every area with enough curtailment history | one comparison table across areas; areas with too little data are named, not hidden |
| 37 | 01-11 | Model card: what the models do, data, metrics, limits, intended use | `MODEL_CARD.md` reviewed against the ledger |
| 38 | 01-12 | Phase note, `notes/03-forecasting-tomorrows-sun.md` | honest results, including what didn't work |

## Phase 4 · the live product (days 39–52)

Run it for real every evening, in public, and keep score.

| Day | Date | Task | Done when |
|---|---|---|---|
| 39 | 01-13 | Live weather: fetch the newest Open-Meteo forecast for tomorrow for every area's points | workflow runs on a schedule; failures don't commit half-files |
| 40 | 01-14 | `predict.yml`: every evening, build tomorrow's features, run the saved models, commit `predictions/YYYY-MM-DD.json` (append-only, never edited) | two consecutive nightly runs produce valid predictions (from day 10: scheduled fetches have started 8 to 18 hours after their cron time, so check the data is fresh before predicting, and stamp the real issue time) |
| 41 | 01-15 | Model packaging: versioned model files with the ledger entry they came from; the predictor refuses a model without one | test: missing or mismatched model metadata fails loudly |
| 42 | 01-16 | `score.yml`: once actual grid data for a day lands, score that day's prediction and append to `predictions/scores.jsonl` | yesterday scored automatically; metrics match the backtest code |
| 43 | 01-17 | Site: tomorrow page, the forecast for each area with its uncertainty band and curtailment probability, updated nightly | live at hiroyukisen.com/kaze; mobile-checked |
| 44 | 01-18 | Site: track record, every past prediction vs what happened, rolling accuracy, calibration of the live probabilities | page builds from committed JSON only |
| 45 | 01-19 | Site: area pages and a methods page (data, models, limits, credits) | all source credits shown; mobile-checked |
| 46 | 01-20 | Monitoring: data freshness and drift checks (input ranges vs training data); a failing check opens a GitHub issue automatically | a simulated stale-data day opens an issue |
| 47 | 01-21 | Retraining policy: monthly scheduled retrain in Actions, new model only goes live if it beats the current one in the backtest | retrain run logged in the ledger with the go/no-go decision |
| 48 | 01-22 | Scale report: the same jobs in pandas, Polars and DuckDB on the full store (time, memory); run times of every workflow; repo size budget; what would change at 100× the data (object storage, a warehouse, Spark) and why it isn't needed yet | `notes/scale.md` with the benchmark table and honest conclusions |
| 49 | 01-23 | Accessibility and speed pass on the site (contrast, keyboard, page weight) | Lighthouse-style checks recorded |
| 50 | 01-24 | Containerised end to end: a `Dockerfile`, and one `docker run` does fetch → store → features → predict → score on a fixture day; CI builds the image and runs it | green in CI; image size logged |
| 51 | 01-25 | Live-run review: first full week of live predictions vs backtest expectations | a short write-up in LOG.md, good or bad |
| 52 | 01-26 | Buffer / catch-up day | tests green; LOG says what was caught up |

## Phase 5 · hardening and launch (days 53–60)

Make it something you'd be proud to put in front of an interviewer.

| Day | Date | Task | Done when |
|---|---|---|---|
| 53 | 01-27 | Ablations: what each feature group (weather forecast, physics, calendar, demand) is worth | a table of backtest scores with each group removed |
| 54 | 01-28 | Robustness: the model on extreme days (typhoons, heat waves, golden week) and on a fresh area | findings logged, no hiding |
| 55 | 01-29 | Code quality: type hints, ruff, docstrings on the public API, CI matrix | linters green in CI |
| 56 | 01-30 | Reproducibility: `docker run kaze make all` rebuilds store, features, models and site from the raw files on a fresh machine | a fresh clone in the container reproduces the ledger's best scores |
| 57 | 01-31 | Final note, `notes/04-will-tomorrow-be-curtailed.md`: the full story, results and live track record so far | every number traced; limits and next steps |
| 58 | 02-01 | README rewrite: the story in 2 minutes, an architecture diagram (sources → raw → Parquet store → features → models → predictions → site), a "how it scales" section, how to run it | a friend can understand it without asking you anything |
| 59 | 02-02 | Launch: hiroyukisen.com/kaze linked from the portfolio, GitHub profile and project page; LOG wrap-up | all links work |
| 60 | 02-03 | Retro: what i'd do differently, in your own words | written by Hiro |

---

### If a day slips
Don't stack two days into one PR. Use the buffer days, move the remaining days down, and note in `LOG.md` what changed and why. A fetch that fails (site changed, blocked) is a real result: log it, add a fallback, keep going.
