# the area supply-and-demand files (エリア需給実績): format notes

What `kaze/grid/parse.py` expects, written down from the real Kyushu files in
`raw/09/` (34 files, 2024-03 → 2026-12, as committed on 2026-12-09). Run
`python -m kaze.grid.parse data/grid/raw/09` to re-check.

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

## first real files from other areas (2026-12-10, not handled by the parser yet)

The first full fetch of Hokkaido (01), Tohoku (02), Tokyo (03) and Shikoku (08),
run by hand after day 05 merged, committed their files. Running
`python -m kaze.grid.parse data/grid/raw/NN` on them fails, on purpose,
for these reasons (checked on the committed files):

- **TIME is the slot *start* in all four:** the first row of a day is `0:00`
  (Hokkaido writes `00:00`) and the last is `23:30`. Kyushu writes the slot
  *end* (`0:30` … `24:00`). Reading them the Kyushu way would shift every
  value by 30 minutes. The parser has to know the convention per area.
- **Tokyo's files are UTF-8**, not Shift-JIS; the parser rejects UTF-8 on purpose.
- **Shikoku leaves cells blank** in 地熱, 蓄電池 and その他 (e.g. 2025-01);
  blank in a required column is an error today. whether blank means 0 has to
  be decided and written down, not assumed.
- **same everywhere so far:** the banner is `単位[MW平均]` (MW, like Kyushu),
  the 20-column header matches Kyushu's, the demand column is plain
  `エリア需要` (also in Tokyo), and dates are `YYYY/M/D` or `YYYY/MM/DD`.

## chubu (04) is packaged differently

Chubu's monthly folder keeps only the newest two months as
`eria_jukyu_YYYYMM_04.csv`; everything older is in yearly zips in the same
folder (`eria_jukyu_2023.zip` … `eria_jukyu_2026.zip`). The fetch keeps both,
bytes untouched. Not checked yet: what the zips contain (monthly csvs in the
standard format?), and whether "2025" means calendar 2025 or fiscal 2025
(April 2025 → March 2026). The parser doesn't read zips yet.
