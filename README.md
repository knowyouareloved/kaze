# kaze 風

**japan's shift to renewables, in data.**

> 🚧 **status: day 27 of 60.** A 60-day build in public, one shippable step per day, ending in a live forecast at hiroyukisen.com/kaze. See [`ROADMAP.md`](ROADMAP.md) for the plan and [`LOG.md`](LOG.md) for what's actually been done.

## the idea

On sunny days, parts of Japan already make more solar power than the grid can use, so the grid operators switch solar farms off (出力制御, curtailment). Kyushu does it most. kaze uses only public data to answer three questions:

1. **when and where does it happen?** 30-minute demand, generation and curtailment from the grid operators' own published files, for every area.
2. **why?** join it with the weather that was forecast at the time, a physics model of the panels (pvlib) and the calendar.
3. **can we see it coming?** probabilistic forecasts of tomorrow's solar output and calibrated curtailment probabilities, backtested honestly against simple and physics baselines, with every experiment recorded.
4. **run it for real.** every evening a GitHub Action predicts tomorrow for each area and publishes it at hiroyukisen.com/kaze; once the real data lands, it scores itself in public. predictions are never edited after the fact.

| source | what |
|---|---|
| area supply and demand results (エリア需給実績), each grid operator | 30-min demand, generation by fuel, solar and wind curtailed |
| [Open-Meteo](https://open-meteo.com/) | hourly radiation, temperature, cloud cover; archived past forecasts |
| [JEPX](https://www.jepx.jp/en/electricpower/market-data/spot/) | day-ahead power prices, 30-min, by area |
| [Cabinet Office](https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html) (CC BY) | the official list of national holidays, 1955 to 2027 |
| [METI FIT/FIP portal](https://www.fit-portal.go.jp/PublicInfo) | certified solar and wind facilities (20 kW and up), capacity by municipality, prefecture and grid area |
| [MIC municipality codes](https://www.soumu.go.jp/denshijiti/code.html) | the official list of municipalities, to place each facility's address |

The full source table with terms and credits is in [`ROADMAP.md`](ROADMAP.md#sources). Fetching runs in GitHub Actions and the raw data is committed under `data/`, so every chart can be traced back to a file. The one exception is the FIT/FIP portal's Excel files (about 84 MB a month, with operators' names and phone numbers): only the capacity tables and each file's SHA-256 are committed.

## layout

```
kaze/            python package (grid, data = the Parquet store and its checks, weather, physics, align = hours vs slots, features = the feature table in SQL, backtest = rolling-origin evaluation and the three baselines, experiments = the run ledger behind `kaze report`, capacity, analysis, the page's data; plus the edinet reader)
data/            committed data: universe.json, then raw + tidy data per source
experiments/     ledger.jsonl: every backtest run, its settings, data hash, commit and scores (day 27)
notes/           week notes and research notes, each with a script that recomputes its numbers
site/            the web page (GitHub Pages), static files, no build step
tests/           pytest, with synthetic fixtures only and no network
.github/workflows/  CI + one fetch workflow per source
```

## kaze.grid

Each grid area's half-hourly files (エリア需給実績), fetched by GitHub Actions (`kaze.grid.fetch`, days 03 and 05) and parsed into one tidy table (`kaze.grid.parse`, day 04). Nine areas have confirmed urls and are fetched every day; Okinawa's url is refused (HTTP 403) and stays flagged (see `data/grid/sources.json`). Since day 06 every area with files parses and balances (Chubu's older months come out of its yearly zips since day 14). The areas differ in ways written down in [`data/grid/FORMAT.md`](data/grid/FORMAT.md); the tidy table hides them (slot start in JST, interconnector positive = export everywhere):

```python
from kaze.grid import parse as gp

df = gp.parse_dir("data/grid/raw/09")   # one row per 30-min slot, MW, start in JST
rep = gp.validate(df)                   # 48 slots a day, supply balance, total vs demand
print(rep.text())
```

The format quirks (end-of-slot times, two column layouts, the interconnector sign) are written down in [`data/grid/FORMAT.md`](data/grid/FORMAT.md).

A first look (day 06): `python -m kaze.grid.summary` writes the solar share of demand by area × month × hour of day to [`data/grid/summary.json`](data/grid/summary.json) and an hour × month heatmap per area to [`site/heatmaps/`](site/heatmaps/), e.g. [Kyushu](site/heatmaps/solar-share-09.svg). The fetch workflow rebuilds both after each fetch.

The curtailment ledger (day 07): `python -m kaze.grid.curtailment` writes how much solar and wind each area switched off, by month, fiscal year and hour of day, to [`data/grid/curtailment.json`](data/grid/curtailment.json) and readable tables in [`data/grid/CURTAILMENT.md`](data/grid/CURTAILMENT.md). It checks itself against the figures the government and OCCTO publish ([`data/grid/published_curtailment.json`](data/grid/published_curtailment.json), each with its source and page): for FY2024 the curtailment rate agrees in Hokkaido, Tohoku, Chugoku and Kyushu (4.76% vs 4.8%), Kansai + Shikoku agree together, and Hokuriku differs, not explained yet.

Provisional vs final (day 10): the operators keep correcting what they published. Every version the workflow ever downloaded is still in this repo's git history, so `python -m kaze.grid.revisions` reads them back and measures what changes, by how much and for how many days: [`data/grid/REVISIONS.md`](data/grid/REVISIONS.md), rebuilt on every fetch, with the rule the models follow. It also answers "what did we know that evening?", which is all a forecast may use:

```python
from kaze.grid import revisions as gr

gr.as_of("07", "2026-12-12T18:00+09:00")   # Chugoku exactly as recorded by then, nothing later
```

When is a number final? [`data/grid/FINALITY.md`](data/grid/FINALITY.md) (v2) turns the same history into a chance that a value of a given age still changes, with an interval. Two weeks of watching say little about curtailment so far, but one thing is clear: operators go back over a month that's already over. Kansai published its whole november 2026 again 23 days after it ended (switched-off energy 11,272 → 11,399 MWh), and Chubu corrected its own (1,520 → 1,424 MWh). So treat the newest full month as provisional.

## kaze.data: one store, one way in

Since day 08 every area's tidy table also lives in a Parquet store, `data/grid/store/area=NN/year=YYYY/month=MM/part-0.parquet`: one file per raw monthly csv, rebuilt **incrementally** (a month is rewritten only when its raw bytes change, by the fetch manifest's sha256, or when the parser changes) and queried with DuckDB. The store is a cache of `data/grid/raw/`, so it isn't in git; `python -m kaze.data` builds it (about 9 s from scratch, about 0.01 s when nothing changed), and the fetch workflow keeps it between runs with `actions/cache`.

```python
from kaze import data

kyushu = data.load("09")                                   # same table as parse_dir, from Parquet
may = data.load(["06", "09"], "2026-05-01", "2026-06-01")  # [start, end) in JST
data.query("SELECT area, hour(start) AS h, sum(solar_curtailed_mw) * 0.5 AS mwh "
           "FROM grid GROUP BY ALL ORDER BY mwh DESC LIMIT 5")
```

`load()` is the one entry point: the day 06 summary and the day 07 ledger read through it now (same output, byte for byte). Day 07's ledger is also one DuckDB query, [`kaze/data/sql.py`](kaze/data/sql.py), and agrees with `data/grid/curtailment.json` on every area × fiscal year. Rows, sizes and timings: [`data/STORE.md`](data/STORE.md).

Since day 09 every `load()` checks its rows against a **data contract** before handing them out ([`kaze/data/contract.py`](kaze/data/contract.py)): schema and types, one row per slot, 48 slots a day, no missing days, values in range (curtailment never negative, no kW/MW slip, solar peaks around noon JST), and the totals balance. A broken rule raises `ContractError` naming the rule, the row and its source file; real quirks of the published files are warnings, and the one value that breaks a rule but is what the operator published is listed as a known exception. The fetch workflow runs `python -m kaze.data --check` after every refresh and turns red if an area fails. Rules and today's results: [`data/CONTRACT.md`](data/CONTRACT.md).

A build can be killed at any moment and the next one ends in the same bytes as a build from scratch (v2). [`tests/test_store_model.py`](tests/test_store_model.py) checks that with random edits, damaged files and kills.

**Allowed, but still odd** (v2). The contract can't see a gigawatt booked in the wrong half hour if the totals add up. [`kaze/data/anomaly.py`](kaze/data/anomaly.py) looks for that kind of thing and only reports: [`data/QUALITY.md`](data/QUALITY.md). It was graded by hiding 972 known faults in copies of the real files, and found 82% of them ([`data/QUALITY_EVAL.md`](data/QUALITY_EVAL.md), also with what it misses).

**From a number back to its source** (v2). The line in the operator's csv, the file's sha256, the url and the commit that brought it in, each link checked on the way:

```bash
python -m kaze.data.provenance 09 "2026-05-17 12:00"    # one half hour
python -m kaze.data.provenance 09 --fy 2025             # a total in the ledger, added up again
```

History (day 14): Chubu's older months come out of its yearly zips (`eria_jukyu_YYYY.zip`, one fiscal year of monthly csvs each), so every area now starts in February to April 2024. Before that the operators published hourly files in other layouts; [`kaze/grid/legacy.py`](kaze/grid/legacy.py) reads Tokyo's (`area-2016.csv` … `area-2023.csv`, fetched once by the workflow), since v2 Hokkaido's, Kansai's and Kyushu's, and since day 24 Hokuriku's (a few files per daily run until all are in), into a second, hourly table in the same store, and `data.load_hourly()` gives one hourly series over both. What each area has, per year, and what isn't read yet (and why): [`data/grid/BACKFILL.md`](data/grid/BACKFILL.md).

```python
tokyo = data.load_hourly("03")   # hourly from FY2016 once the old files land, MW averages
```

## kaze.weather

Day 15: observed hourly weather for a documented point grid, one point per prefecture (the prefectural office), assigned to the grid area that serves it: 46 points for the nine areas kaze has grid data for. The weather is ERA5 reanalysis from [Open-Meteo](https://open-meteo.com/)'s archive (one model for every year, so a jump in the series is weather and not a model switch): global, direct-normal and diffuse radiation, 2 m temperature and cloud cover, in JST, one raw JSON file per point per month under `data/weather/raw/observed/`, exactly as downloaded. `fetch-weather.yml` fetches the newest missing months first within a budget per run, so the 2024 → months that overlap the 30-minute grid data arrive first and the history back to 2016-04 fills in behind them. Every file is checked (units, JST, every hour once, no nulls, physically possible values, no sun at 1–3 am) and [`data/weather/WEATHER.md`](data/weather/WEATHER.md) shows coverage, the grid cell each point got and the checks. The points, their rule and their limits, the licence and the credit: [`data/weather/sources.json`](data/weather/sources.json).

```python
from kaze import weather as kw

df = kw.load_observed(area="03", start="2025-05-01", end="2025-06-01")   # one row per point per hour
# radiation (ghi_wm2, dni_wm2, dhi_wm2) is the mean over the hour that *ends* at `time`
```

Day 16: archived **forecasts** for the same points, kept apart under `data/weather/raw/forecast/`: what JMA's MSM model forecast 1 and 2 days before each hour, from Open-Meteo's [Previous Model Runs API](https://open-meteo.com/en/docs/previous-runs-api) (not the Historical Forecast API, which stitches the first hours of each run together and is close to what happened). Each value carries `available_by` = valid time − 24 h × lead + an assumed publishing lag, and `as_of(df, issue_time)` keeps only what was known at the issue time (the freshest lead that was), so a model can't see a forecast issued after it predicts. With the default issue time (18:00 JST the evening before) and lag (6 h), tomorrow's hours up to noon get the forecast from 1 day before and the afternoon the one from 2 days before. A test overwrites every row known after the cut-off and checks that what a model sees doesn't change. Coverage and the rule: [`data/weather/FORECASTS.md`](data/weather/FORECASTS.md).

```python
seen = kw.for_day("2025-05-04")              # what a day-ahead model may see about 4 May, issued 3 May 18:00 JST
seen = kw.for_day("2025-05-04", issue="2025-05-03 09:00")   # an earlier issue time sees less
```

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), generated using Copernicus Climate Change Service information (observed) and from JMA MSM (forecasts).

## kaze.capacity: where the panels are

Day 17. Weather only matters where the panels are, so kaze reads METI/ANRE's monthly list of certified FIT/FIP facilities: one Excel file per prefecture on the [FIT/FIP portal](https://www.fit-portal.go.jp/PublicInfo), one row per facility. `fetch-capacity.yml` reads the page twice a month; when its release date (「…時点」) is new, `python -m kaze.capacity --fetch` downloads the 47 files, refuses any file whose layout, name or date isn't the known one, matches each facility's address to a municipality with MIC's official code list (longest name the address starts with, a county skipped, a few documented old names), and writes capacity per municipality, prefecture and grid area to [`data/capacity/`](data/capacity/): `municipality.csv`, `prefecture.csv`, `area.csv` (facility count, certified output kW and panel kW, operating or not yet reported) and [`CAPACITY.md`](data/capacity/CAPACITY.md). Only sums are committed, never a facility's operator, phone or street address, and not the Excel files themselves (their sizes and SHA-256 are in `manifest.json`; the run keeps them 90 days as an artifact).

```python
import pandas as pd

cap = pd.read_csv("data/capacity/prefecture.csv", dtype={"pref_code": str, "area": str})
solar = cap.query("kind == 'solar' and status == 'operating'")   # day 18 weights the weather points with this
```

Before using it: solar under 20 kW (rooftops on houses) is not in the list at all, a prefecture goes to the grid area that serves its prefectural office (as for the weather points), and five prefectures (Shizuoka, Gifu, Mie, Fukui, Hyogo) are served by more than one operator, so `area.csv` says how much sits in them. Sources, terms and the rules: [`data/capacity/sources.json`](data/capacity/sources.json). Source: 再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成.

### one weather index per area, weighted by capacity

Day 18. [`kaze/weather/index.py`](kaze/weather/index.py) turns an area's points into one series: each point is weighted by its prefecture's operating certified solar output, so Tokyo's index leans towards the prefectures with the panels, not the ones with the people. Every weather column is weighted the same way (GHI is the irradiance index), observed and forecast alike (forecasts stay apart by lead). An hour where a point is missing has no index rather than one quietly averaged over the points that are left. [`data/weather/INDEX.md`](data/weather/INDEX.md) lists the weights and how far the weighted index is from a plain mean; the capacity workflow rebuilds it when a release lands.

```python
w = kw.load_weights()                     # needs data/capacity/prefecture.csv; fallback=True gives equal weights, labelled
idx = kw.area_index(kw.load_observed("03"), w)   # time, area, ghi_wm2, …, coverage, points
```

### the sun and a clear sky (pvlib)

Day 19. [`kaze/physics/clearsky.py`](kaze/physics/clearsky.py) says, for any place and interval, how high the sun stands and what a cloudless sky would bring: pvlib's NREL SPA for the sun, the Ineichen–Perez clear-sky model with pvlib's Linke turbidity climatology, at each weather point's own ERA5 grid cell. Every value is the mean over the interval (samples every 5 minutes), not the value at one instant, because a grid slot is a 30-minute mean and an Open-Meteo hour the mean over the hour ending at its label; near sunrise the two are far apart. The clear-sky index kt\* = GHI ÷ clear-sky GHI takes the sun's daily and yearly path out of the weather. The tests check it against the examples in pvlib's own test suite (the SPA paper's worked example, the Ineichen and Linke examples) and against kaze's library-free `kaze/sun.py`. [`data/weather/CLEARSKY.md`](data/weather/CLEARSKY.md), rebuilt by the weather workflow, puts the clear sky next to every observed hour on disk, and checks that ERA5's label really is the end of the hour.

```python
from kaze.physics import clearsky as cs

cs.slots(kyushu["start"].unique(), lat=33.5, lon=130.5, altitude=8)   # sun and clear sky per grid slot
cs.add_clearsky(kw.load_observed("09"))                               # + cs_ghi_wm2, sun_up, kt, … per hour
cs.area_slots(starts, "09", w)                                        # the area's clear sky, weighted like the index
```

### the physics baseline: a forecast without machine learning

Day 20. [`kaze/physics/pv.py`](kaze/physics/pv.py) turns each point's hourly weather into what one kW of panels gives: the sun's position, the sunshine on a panel tilted 20° south (pvlib's isotropic sky), the cell temperature (Faiman) and PVWatts' temperature loss, all written-down assumptions, then weighted over the area's points like the index. [`kaze/physics/baseline.py`](kaze/physics/baseline.py) multiplies that by the area's **effective capacity**, refitted every day from the last 28 days that were known at the issue time (18:00 the evening before; truth from D+2, and no newer than the area's publishing delay, so Tohoku's scale is almost two months old). The actual it learns from and is scored on is solar generated plus solar curtailed. Fed with JMA MSM's archived forecasts as known at the issue time, it is kaze's first day-ahead forecast. [`data/baselines/PHYSICS.md`](data/baselines/PHYSICS.md), rebuilt by the weather workflow, scores it per area and season against persistence, a 7-day mean and the same physics on the observed weather.

```python
from kaze.physics import baseline as bl, pv

pts = pv.point_output(bl.day_ahead(kw.load_forecast(area="09")))    # pv_pu per point, as known at 18:00 the day before
f = bl.forecast(pv.area_output(pts, w), bl.grid_hours(load("09")), delay=bl.delays())   # k × pv_pu per hour
bl.score(f, "physics")                                              # MAE, nMAE, bias, daily nMAE
```

### time alignment: hours and slots

Day 21. The weather is hourly and labelled by the hour's **end** (radiation is the mean over the hour before the label, temperature the value at it); the grid is per 30-minute slot, labelled by the slot's **start**. [`kaze/align.py`](kaze/align.py) holds the rules in one place: the slot 12:00 sits in the hour labelled 13:00, the slot that ends at 0:00 sits in the hour labelled 00:00 the next day (in the next month's raw file on a month's last day) and still belongs to its own day. Hour means go onto slots by a **clear-sky split** (the hour shared between its two slots in proportion to the clear sky in each, so they average back to the hour and the dark half of the sunrise hour gets nothing), instants by a straight line between labels; nothing missing is filled in, and times without a time zone are refused. [`data/baselines/SLOTS.md`](data/baselines/SLOTS.md), rebuilt by the weather workflow, scores the physics forecast per slot that way, against a plain step, an interpolation and, on purpose, the label read as the hour's start.

```python
from kaze import align
from kaze.physics import slots as ps

align.hour_label(grid["start"])                                     # the weather hour each slot sits in
align.weather_to_slots(obs, shape=clear_sky_per_point_slot)         # radiation split, temperature interpolated
ps.to_slots(f, "clearsky", ps.area_shape(days, w))                  # the hourly forecast on slots
```

### the feature table: one DuckDB query

Day 22. [`kaze/features/`](kaze/features/) builds the table the models will learn from: one row per area × day × half hour, with what a forecast issued at 18:00 JST the evening before could know, and what then happened (`target_*`, labels only). It is **one DuckDB query** ([`kaze/features/sql.py`](kaze/features/sql.py)) over the grid store's Parquet partitions and the archived weather forecasts as Parquet: windows by date for the same slot over the last 7 known days, per-day curtailment counts over 7 and 28 days, the freshest forecast lead known at the issue time (`QUALIFY`), the capacity weighting in one GROUP BY. Grid history stops at `known_through`, the newest day that is settled and published by the issue time (3 days back for most areas, 9 for Hokkaido, 56 for Tohoku); nothing missing is filled in.

The result is cached by the sha256 of every input (store partitions, weather file, weights, calendar, query text, code, library versions, range): same inputs → the same file, byte for byte. That needs DuckDB on one thread, because with more the float sums come out a last bit apart (three runs on 2 threads give different files, see the report). [`data/features/FEATURES.md`](data/features/FEATURES.md) has the size, the build times (all 9 areas × every day: about 2 s, a cache hit about 0.2 s) and two checks of the SQL against the pandas code it replaces (weather within 5e-13, grid lags exactly).

```python
from kaze.features import features, FEATURES
f = features("09", "2026-05-01", "2026-06-01")    # Kyushu, May 2026, 1,488 rows
X, y = f[FEATURES], f["target_potential_mw"]
```

`python -m kaze.features` builds everything; `--report data/features/FEATURES.md` rewrites the report.

## kaze.calendar

Demand depends on whether people work, and low demand plus sun is when solar gets switched off. Since day 11 [`kaze/calendar.py`](kaze/calendar.py) turns a date into what's known about it in advance: weekday, national holiday, new year, golden week, obon, bridge days, how long the run of days off is, and school breaks where a date is documented.

```python
from kaze import calendar as kc

kc.days("2026-04-25", "2026-05-10", area="09")   # one row per date
kc.for_slots(kyushu["start"], area="09")          # the same features for each half hour
```

Holidays are read from the Cabinet Office's own list ([`data/calendar/raw/`](data/calendar/raw/), refreshed monthly by `fetch-calendar.yml`), never computed, because special laws moved them in 2019, 2020 and 2021. A date past the end of the list is an error, not "no holiday". Sources: [`data/calendar/sources.json`](data/calendar/sources.json). What each kind of day does to demand and curtailment: [`data/CALENDAR.md`](data/CALENDAR.md).

## the page

[`site/`](site/) is what hiroyukisen.com/kaze serves: one html file, one stylesheet, a few small scripts, no libraries and no build step. It opens on the half hour with the most solar switched off and shows that day in 48 steps: what was made, what was used, and the solar that was turned away. Below it: every day so far as a calendar, a map and a table of the nine areas, the month × hour heatmap, how far to trust the numbers, and what's still open. Pick an area or a day anywhere and everything follows; the address keeps the view, so a link opens the same one.

| file | written by | when |
|---|---|---|
| `site/data/areas.json` | `python -m kaze.publish`, from the day 06 summary and the day 07 ledger | every fetch |
| `site/data/days/`, `site/data/trust.json` | `python -m kaze.sitedata` (v2): every half hour, one small file per area and month, loaded when needed | every fetch |
| `site/data/map.json` | `python -m kaze.areamap` (v2), from municipal boundaries (国土数値情報, CC BY 4.0) | once |

`pages.yml` publishes the folder as it is. To see it locally:

```bash
python -m http.server -d site 8000   # then open http://localhost:8000
```

The font is [Space Grotesk](https://github.com/floriankarsten/space-grotesk) (SIL Open Font License, in `site/fonts/`), served from here so the page asks no other server for anything.

## notes

Week notes in plain words, starting with [`notes/01-when-japan-throws-away-sunshine.md`](notes/01-when-japan-throws-away-sunshine.md) (day 13): how much solar each area switched off, where and when, and how far the numbers can be trusted. [`notes/02-weather-physics-and-the-panels.md`](notes/02-weather-physics-and-the-panels.md) (day 23): what the physics baseline gets right and where it misses, the number the models have to beat. Each note comes with a script that recomputes every number in it from the committed data and checks the claims it makes in words, and [`kaze/notes.py`](kaze/notes.py) fails if the note has a number the script didn't produce:

```bash
python notes/01-numbers.py --check                                  # has the data moved since the note was written?
python -m kaze.notes notes/01-when-japan-throws-away-sunshine.md     # is every number in the note traced?
python notes/02-numbers.py --check                                  # note 02 reruns the physics baseline: about three minutes
python -m kaze.notes notes/02-weather-physics-and-the-panels.md
```

Research notes go deeper into one question. [`notes/r1-anatomy-of-curtailment.md`](notes/r1-anatomy-of-curtailment.md) (v2) asks when an area curtails, whether it's really rising, how few days hold most of the energy, and what's behind two numbers the ledger couldn't explain. The code is in [`kaze/analysis/`](kaze/analysis/), and the note is checked the same way:

```bash
python notes/r1-numbers.py --check
```

## related work

An outside number to beat, for Kyushu: [masauehr/solar_curtailment_kyushu](https://github.com/masauehr/solar_curtailment_kyushu) predicts whether a day is curtailed (715 days, FY2018–FY2025, from Kyushu's 出力制御実績 Excel) with a logistic regression on a time-ordered split (the first 70% to train, the last 30%, end of 2023 to 2026-03, to test). Its README reports a day-level ROC-AUC of **0.904** with month, Fukuoka's sunshine, weekday and a trend, and **0.925** with sunshine averaged over the 7 prefectures' AMeDAS stations (read 2026-12-30). Its sunshine is measured on the day, not forecast the evening before, so it's a reference, not a like-for-like day-ahead score. When kaze's curtailment classifier runs on Kyushu (day 31), it also reports a day-level ROC-AUC on a time-ordered split so the two can sit side by side. Link only: no code or data copied (the repo shows no licence).

## kaze.edinet

The reader for Japanese annual reports (有価証券報告書), extracted from [tokyo-comps](https://github.com/knowyouareloved/tokyo-comps) on day 02, before the re-plan. It's kept as a tested, reusable package but isn't the focus of days 03–30. It knows nothing about a particular universe or output path: you pass codes, a cache folder and state in.

```python
from kaze import edinet as ke

client = ke.Edinet(cache_dir="cache")            # key from EDINET_API_KEY
state = ke.scan_filings(client, ["9519", "509A"], state={})
for code, filing in state["filings"].items():
    parsed = ke.parse_zip(client.csv_zip(filing["doc_id"]))
    print(code, parsed.accounting, parsed.financials["revenue"], parsed.provenance["revenue"])
```

- **Codes:** TSE codes can be alphanumeric since 2024 (`509A`); `ke.sec_code("509A")` gives EDINET's `509A0`.
- **Filings:** `scan_filings` only scans days it hasn't seen, and an amendment (130) never replaces the original annual report (120). `doc_types=` picks other report types.
- **Numbers:** `parse_zip` maps Japanese GAAP, IFRS and US GAAP line items to one set of metrics using `kaze/edinet/elements.yaml`, records the XBRL element behind every figure (`provenance`) and flags anything estimated or missing. Pass your own `cfg` to override the mapping.
- **Splits:** `ke.split_factor(splits, fy_end)` scales fiscal-year-end share counts for later stock splits.
- **Key:** only ever read from the environment, and redacted from every error message.

## run it

```bash
uv sync --locked --extra dev   # the exact versions in uv.lock, as CI uses them
uv run pytest                  # about 3 minutes, no network
```

or, without uv, `pip install -e ".[dev]"` and `pytest` (newest versions, not the locked ones). To move to newer versions on purpose: `uv lock --upgrade`, run the tests, commit `uv.lock`.

## the company universe (from the first plan)

[`data/universe.json`](data/universe.json): 18 TSE-listed entities across four groups: renewable developers, utilities, trading houses, and the five funds on the TSE infrastructure fund market. Each one was checked as still listed in December 2026, with a source link. One delisting is recorded too (Abalance, delisted September 2026).

---

built by [hiroyuki sen](https://hiroyukisen.com) · MIT licence · for education.
