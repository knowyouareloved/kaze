# the area supply-and-demand files (エリア需給実績): format notes

What `kaze/grid/parse.py` expects, written down from the real Kyushu files in
`raw/09/` (34 files, 2024-03 → 2026-12, as committed on 2026-12-09); the other areas
are in the section further down. Run
`python -m kaze.grid.parse data/grid/raw/NN` to re-check an area.

## layout

| row | content |
|---|---|
| 1 | banner: `単位[MW平均]`, then `供給力(確報)` (final) or `供給力` (provisional) |
| 2 | header, starting `DATE,TIME` |
| 3+ | one row per 30-minute slot, values are MW averages over the slot |

- **encoding:** Shift-JIS (read as cp932), CRLF line endings.
- **DATE:** `YYYYMMDD`. one file, 2025-12, uses `YYYY/M/D` instead.
- **TIME:** the **end** of the slot. `0:30` is 00:00–00:30 JST; the last slot of
  a day is written `24:00:00` in most files and `24:00` in some (2024-07,
  2025-09, 2026-11, 2026-12). the parser turns it into `slot` 0–47 and `start`
  (slot start, Asia/Tokyo), so `24:00` stays on the same date.
- **quoting:** files up to 2026-10 are unquoted; 2026-11 and 2026-12 quote every field.
- **columns:** matched by name (after NFKC, so `火力（ＬＮＧ）` = `火力(LNG)`), never by position:
  - 2024-03 → 2026-03 and 2026-11 → 2026-12: 20 columns.
  - 2026-04 → 2026-10: 22 columns, adding `火力出力制御量` (thermal curtailed)
    and `バイオマス出力制御量` (biomass curtailed). these are NaN for files without them.
  - a header the parser doesn't know is an error, not silently dropped.

## columns

| header | tidy name | note |
|---|---|---|
| エリア需要 | `demand_mw` | area demand |
| 原子力 | `nuclear_mw` | |
| 火力（ＬＮＧ）/（石炭）/（石油）/（その他） | `thermal_lng_mw` / `thermal_coal_mw` / `thermal_oil_mw` / `thermal_other_mw` | |
| 火力出力制御量 | `thermal_curtailed_mw` | 2026-04 → 2026-10 only |
| 水力 | `hydro_mw` | |
| 地熱 | `geothermal_mw` | |
| バイオマス | `biomass_mw` | |
| バイオマス出力制御量 | `biomass_curtailed_mw` | 2026-04 → 2026-10 only |
| 太陽光発電実績 | `solar_mw` | **after** curtailment |
| 太陽光出力制御量 | `solar_curtailed_mw` | what was switched off |
| 風力発電実績 | `wind_mw` | **after** curtailment |
| 風力出力制御量 | `wind_curtailed_mw` | |
| 揚水 | `pumped_hydro_mw` | negative when pumping (storing) |
| 蓄電池 | `battery_mw` | negative when charging |
| 連系線 | `interconnector_mw` | **positive = export** (see below) |
| その他 | `other_mw` | |
| 合計 | `supply_total_mw` | |

## the balance, and the interconnector sign

On every row of every file:

    合計 = 原子力 + 火力(all four) + 水力 + 地熱 + バイオマス + 太陽光 + 風力 + 揚水 + 蓄電池 + その他 − 連系線

with a residual of exactly 0 MW on all 48,655 rows. the curtailment columns
are not in the sum (that power was never generated). because 連系線 is
*subtracted*, a positive value is power leaving Kyushu: **positive = export,
negative = import**. in the committed files it is positive on about 98% of
slots (Kyushu mostly exports to the rest of Japan).

On **final** files `合計 = エリア需要` exactly. On the two **provisional**
files (2026-11, 2026-12) they differ by more than 2 MW on 1,161 of 1,855 rows,
by up to 40 MW. the parser keeps them as published and reports them as a
warning; the operator replaces provisional months with final ones later.

## known quirks (kept as published)

- `solar_mw` is −2 MW on 3 night-time slots in 2026-11 (provisional).
- **solar at night in Kyushu since 2026-11-01** (found on day 12, on the first
  version of the web page). between 20:00 and 04:00 `solar_mw` was never
  anything but 0 from 2024-03 to 2026-10-31. from 2026-11-01 to 2026-12-17 it
  isn't 0 on 495 of 744 such slots, up to 74 MW, 1,595 MWh in total (0.14% of
  Kyushu's solar in the period). both months are provisional. cause unknown, kept as published.
  no other area changed on that date. Hokkaido, Hokuriku and Chugoku also have
  occasional night values, but of 10 MW at most.
  **correction (v2, 2026-12-23):** Chubu did change on that date. since 2026-11-01 it has 2 to
  30 MW of solar every night around 04:00–06:00 and 17:30–19:00, with the sun more than 6° below
  the horizon. it arrived in a correction: the zip packed on 2026-12-02 has 0 there, the csv
  downloaded on 2026-12-11 (JST) has the same energy moved from `その他` to solar. cause
  unknown there too. Hokkaido's largest night value is 16 MW, not 10. `python -m kaze.data.anomaly`
  lists every such run ([`QUALITY.md`](../QUALITY.md)).
- the newest day of the current month is partial (the operator publishes
  through the day); the validator accepts a partial newest day only on a
  provisional file.
- the two extra curtailment columns (2026-04 → 2026-10) often have one decimal
  place (e.g. 50.2); every other column is whole MW.

## the other nine areas (day 05, from the operators' pages, not yet from files)

Every operator names its monthly file `eria_jukyu_YYYYMM_NN.csv` with its
area code (01 Hokkaido, 02 Tohoku, 03 Tokyo, 04 Chubu, 05 Hokuriku, 06 Kansai,
07 Chugoku, 08 Shikoku, 09 Kyushu, 10 Okinawa). Where each one lives, and how
sure we are, is in `sources.json` (`status`, `evidence`). What the pages say
that may matter for the parser, **not yet checked on real files**:

- **demand header:** Tokyo's page calls it `東京エリア需要`. the parser accepts
  `<area name>エリア需要` only when the name matches the file's area code.
- **units:** Tohoku, Hokuriku, Chugoku and Shikoku describe the values as
  "30-minute averages of kW readings". Kyushu's banner says `単位[MW平均]`. if
  another area's banner says something else, the parser fails on the banner
  row instead of guessing a unit.
- **balance:** those pages say supply total − demand = interconnector +
  pumping + battery charging (Kansai adds "other transmission"). that looks
  like the balance Kyushu's files satisfy, but it has to be checked on the
  real files, area by area.
- **solar self-consumption:** Hokkaido, Tohoku and Chugoku say rooftop
  self-consumption isn't in solar or demand (it shows up as lower demand).
- **okinawa** has no link to the mainland grid, so it may have no 連系線 column,
  which the parser currently requires.
- **before 2024:** every operator kept an older, different format (quarterly or
  yearly files with other names). those aren't fetched.

The fetch workflow runs the parser on every area after each fetch and writes
the result to the run summary. an area whose files don't parse is flagged
there and fixed on its own day, not forced.

## the other areas' files (handled since day 06, 2026-12-11)

The first real files from Hokkaido (01), Tohoku (02), Tokyo (03), Chubu (04,
the two monthly csvs only), Hokuriku (05), Kansai (06), Chugoku (07) and
Shikoku (08) all parse and balance now. What differs from Kyushu, checked on
every committed file on 2026-12-11:

| | Kyushu (09) | the other eight |
|---|---|---|
| TIME | slot **end**: `0:30` … `24:00` | slot **start**: `0:00` (Hokkaido, Chugoku, Chubu: `00:00`) … `23:30` |
| 連系線 sign | **positive = export**: 合計 = generation − 連系線 | **positive = import**: 合計 = generation + 連系線 |
| banner | `供給力(確報)` on final months | `供給力` (Kansai: nothing), so never marked final |
| DATE | `YYYYMMDD` (one month `YYYY/M/D`) | `YYYY/M/D` or `YYYY/MM/DD` |

- **slot start vs end:** `parse.time_label()` reads it from the file itself
  (a `0:00` exists only as a start, a `24:00` only as an end) and checks it
  against `AREA_TIME_LABEL`, so an operator switching convention fails loudly
  instead of shifting every value by 30 minutes.
- **連系線 sign:** with Kyushu's sign the other eight areas don't balance on
  almost any row; with the opposite sign they balance with residual 0 MW on
  every row (Hokuriku: 52 rows off by exactly ±3 MW, rounding). The tidy
  column `interconnector_mw` is flipped for those areas, so it is **positive =
  export everywhere** (`AREA_INTERCONNECTOR_SIGN`). Sanity check from the
  data: Tokyo exports on 6 of 50,153 slots, Tohoku imports on 10 of 48,192.
- **encoding:** Tokyo's files are UTF-8 for 2024-02 → 2026-06 (29 files) and
  Shift-JIS again from 2026-07; the parser tries strict UTF-8 first, then cp932.
- **line endings:** Kansai's files for 2026-03 → 2026-09 use bare CR; the
  parser splits lines itself.
- **future rows:** Hokkaido and Hokuriku list every slot of the current month
  in advance with blank values; rows with no values at all are dropped.
- **blank cells:** Shikoku leaves 地熱 and その他 blank on every row and
  蓄電池 on about half. Kept as NaN (not 0) and reported as a warning; the
  balance counts them as 0 and still holds.
- **columns added mid-month:** Shikoku's 2026-12 file gained `火力出力制御量` and
  `バイオマス出力制御量` between the fetches of 2026-12-14 and 2026-12-16 (JST), filled
  back to 1 December; its older files don't have them (day 10).
- **published values change:** which columns, by how much and for how long is
  measured on every fetch in [`REVISIONS.md`](REVISIONS.md) (day 10).
- **kept as published:** one negative wind curtailment value in Kansai
  (−3 MW, 2026-03-01 08:00 slot), which the validator reports as an error;
  76 slots of −1/−2 MW wind in Shikoku (warning).

## chubu (04) is packaged differently

Chubu's monthly folder keeps only the newest two months as
`eria_jukyu_YYYYMM_04.csv`; everything older is in yearly zips in the same
folder (`eria_jukyu_2023.zip` … `eria_jukyu_2026.zip`). The fetch keeps both,
bytes untouched.

Checked on 2026-12-20 (day 14): each zip is **one fiscal year** of monthly
`eria_jukyu_YYYYMM_04.csv` files in the standard format, nothing else in them.
`eria_jukyu_2023.zip` holds only 2024-03 (the first month in this format),
`eria_jukyu_2024.zip` and `eria_jukyu_2025.zip` twelve months each (April →
March), and `eria_jukyu_2026.zip` 2026-04 → 2026-11 as it was on 2026-12-02.
Like most areas, Chubu never marks a month 確報 (final). `parse_dir()` and the
store read the monthly csvs inside the zips as if they were on disk; a monthly
csv on disk wins over the zip copy of the same month (right now that's
2026-11, which is in both). So Chubu goes back to 2024-03 like Kyushu, and
its FY2024 curtailment (solar + wind, 51.0 GWh, 0.32%) agrees with the
government's table (5,099万kWh, 0.3%).

## older hourly files, before the 30-minute format (day 14)

Before about 2024-04 the operators published the same エリア需給実績 hourly, in
files that differ by operator. What's known per area is in
`data/grid/sources.json` ("history") and [`BACKFILL.md`](BACKFILL.md).
Only Tokyo's is fetched and read so far, by `kaze/grid/legacy.py`:

- `area-YYYY.csv`, one per fiscal year, FY2016 → FY2023, listed on
  <https://www.tepco.co.jp/forecast/html/area_jukyu_p-j.html>.
- what that page says (read 2026-12-20): one row per hour; `TIME` is the
  **start** of the hour; values are the hour's energy (1時間値), so MWh per
  hour is the hour's average MW; columns DATE, TIME, 東京エリア需要, 原子力,
  火力 (one column, not split by fuel), 水力, 地熱, バイオマス, 太陽光発電実績,
  太陽光出力制御量, 風力発電実績, 風力出力制御量, 揚水 (+ generation, − pumping),
  連系線, 合計. from 2024-02 Tokyo publishes the 30-minute files instead.
- what the page doesn't say, so the reader checks it in each file instead of
  assuming: the unit (a `単位[...]` cell is required; MWh/MW, 万kWh/万kW or
  kWh/kW), the exact header layout (one or two header rows), and the sign of
  連系線 (worked out from the balance, like day 06).
- these hours go to their own table in the store (`store/hourly/`), never
  split into fake half hours. `kaze.data.load_hourly()` joins them with the
  30-minute data averaged into hours; where both exist (Tokyo: 2024-02 and
  2024-03), the 30-minute data wins and the two are compared in BACKFILL.md.
- (v2) three more areas' older files are read too, since their real first rows were seen on
  the operators' sites on 2026-12-23: Hokkaido (quarterly `sup_dem_results_YYYY_Nq.csv`), Kansai
  (yearly `area_jyukyu_jisseki_YYYY.csv`) and Kyushu (quarterly `area_jyukyu_jisseki_YYYY_NQ.csv`).
  the two layouts, with example rows, are at the top of `kaze/grid/legacy_formats.py`. Kansai's and
  Kyushu's have no 合計 column, so `supply_total_mw` is computed there from the parts.
- (2026-12-28) three Kyushu files (2018-10 to 2019-06) use other names for the same columns: 火力等
  is thermal, 連系線潮流 the interconnector. In Hokkaido's `sup_dem_results_2021_4q.csv`, nine daytime
  hours of 2022-03-31 don't add up to its own 合計 (4 to 12 MW off). They're listed in
  `KNOWN_OFF_BALANCE` (`kaze/grid/legacy.py`), kept as published and shown as a warning; any other
  mismatch still stops a file.
- (2026-12-30, day 24) Hokuriku's older files are read too: 76 csv files on
  <https://www.rikuden.co.jp/nw_jyukyudata/area_jisseki.html>, one per quarter until 2018-09 and one
  per month after it (2019-10 is named `area_jisseki_rikuden201910_01.csv`). All 76 were opened
  from the build machine that day and share one layout (`names_over_units` in
  `kaze/grid/legacy_formats.py`): names in the row above DATE,TIME, the unit (MWh) in the DATE,TIME
  row, no 合計, and a note saying 0:00 is the mean of 0:00 to 1:00 (TIME = the hour's start).
  generation + 連系線 = エリア需要 within 3 MW on all 70,128 hours, so 連系線 is import-positive. 地熱
  is 0 in the first three files and blank after. The raw files land when `fetch-grid.yml` runs,
  26 a run.
- not seen yet: a real file. The build machine can't download it; the fetch
  workflow does, once per file, and the first run shows whether the reader
  agrees with it (run summary, "parse + validate").
