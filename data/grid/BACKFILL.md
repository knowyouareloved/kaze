# history in the store (day 14 backfill)

What `kaze.data` holds for each area, and what it doesn't. Rebuilt by `python -m kaze.data --backfill-report data/grid/BACKFILL.md` (the fetch workflow runs it after every refresh). Built from the store and `data/grid/sources.json` only.

Two tables, one store: the **half-hour** table (`kaze.data.load()`, the 30-minute monthly files, also read from yearly zips) and the **hourly** table (older hourly files, `kaze.grid.legacy`). `kaze.data.load_hourly()` puts both on one hourly scale; where both exist for an hour, the 30-minute data wins.

## rows per area and calendar year

half-hour rows (48 a day) / hourly rows (24 a day). blank = nothing in the store.

| area | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 01 Hokkaido |  |  |  |  |  |  |  |  | 13,200 | 17,520 | 16,992 |
| 02 Tohoku |  |  |  |  |  |  |  |  | 16,080 | 17,520 | 14,592 |
| 03 Tokyo | 6,600 h | 8,760 h | 8,760 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 16,080 / 744 h | 17,520 | 17,111 |
| 04 Chubu |  |  |  |  |  |  |  |  | 14,688 | 17,520 | 17,110 |
| 05 Hokuriku |  |  |  |  |  |  |  |  | 13,200 | 17,520 | 17,110 |
| 06 Kansai |  |  |  |  |  |  |  |  | 13,200 | 17,520 | 17,110 |
| 07 Chugoku |  |  |  |  |  |  |  |  | 13,200 | 17,520 | 17,111 |
| 08 Shikoku |  |  |  |  |  |  |  |  | 14,688 | 17,520 | 17,110 |
| 09 Kyushu |  |  |  |  |  |  |  |  | 14,688 | 17,520 | 17,110 |
| 10 Okinawa |  |  |  |  |  |  |  |  |  |  |  |

`h` marks hourly rows. totals: 438,060 half-hour rows, 68,688 hourly rows.

## where each area's history starts, and what isn't read

| area | half-hour | hourly | from yearly zips | older files | what's known |
|---|---|---|---:|---|---|
| 01 Hokkaido | 2024-04 → 2026-12 | none |  | unknown | older data in quarterly sup_dem_results_*.csv files (hourly format), per the operator's page on 2026-12-10 **next:** read the page and record the file urls and the first quarter |
| 02 Tohoku | 2024-02 → 2026-10 | none |  | unknown | not looked for yet: the download page lists the 30-minute monthly files from 2024-02 only **next:** find whether Tohoku still publishes anything before 2024-02 |
| 03 Tokyo | 2024-02 → 2026-12 | 2016-04 → 2024-01 |  | verified | one hourly file per fiscal year, area-2016.csv … area-2023.csv, listed on area_jukyu_p-j.html (checked 2026-12-20). the page says TIME is the start of the hour, values are the hour's energy (1時間値), 揚水 is + for generation and − for pumping; it doesn't name the unit. from 2024-02 Tokyo publishes the 30-minute monthly files instead. |
| 04 Chubu | 2024-03 → 2026-12 | none | 32 | unknown | the yearly zips eria_jukyu_2023.zip … eria_jukyu_2026.zip hold the 30-minute monthly files from 2024-03 and are read into the store since day 14. FY2022 and earlier are YYYY_areabalance_current_term.csv files (a different format), per the operator's page on 2026-12-10; their urls weren't recorded **next:** record the areabalance file urls and check their format |
| 05 Hokuriku | 2024-04 → 2026-12 | none |  | unknown | data up to 2024-03 is on a separate archive page, per the operator's page on 2026-12-10 **next:** find the archive page's file urls |
| 06 Kansai | 2024-04 → 2026-12 | none |  | unverified | FY2016–2023 as yearly area_jyukyu_jisseki_YYYY.csv files on past.html, noted on 2026-12-10 but the file urls weren't seen on the page itself **next:** open past.html, record the exact urls, then add a Source in kaze/grid/legacy.py |
| 07 Chugoku | 2024-04 → 2026-12 | none |  | unknown | FY2023 and earlier are on a separate page, per the operator's page on 2026-12-10 **next:** find that page and its file urls |
| 08 Shikoku | 2024-03 → 2026-12 | none |  | unknown | not looked for yet: the download page lists the 30-minute monthly files from 2024-03 **next:** find whether Shikoku still publishes anything before 2024-03 |
| 09 Kyushu | 2024-03 → 2026-12 | none |  | unknown | not looked for yet: the page lists the 30-minute monthly files from 2024-03 **next:** find whether Kyushu still publishes anything before 2024-03 |
| 10 Okinawa | none | none |  | unknown | no files fetched at all yet (the monthly url gets HTTP 403) **next:** first get the current files |

`verified` = the operator's page lists the files and kaze reads them; `unverified` = file names noted but not seen on the page; `unknown` = no file urls recorded. Nothing unverified or unknown is fetched or guessed.

## months read from yearly zips

32 monthly partitions come from inside a yearly zip (the partition's source is `zip:member`).
zip copies not used because a newer monthly csv of the same month is on disk: `04/eria_jukyu_2026.zip:eria_jukyu_202611_04.csv`.

## older hourly files read

| file | rows | months | unit | TIME | 連系線 as published | warnings |
|---|---:|---:|---|---|---|---|
| `03/area-2016.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2017.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2018.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2019.csv` | 8,784 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2020.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2021.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2022.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2023.csv` | 7,344 | 10 | 万kWh | hour start | import-positive | - |

## errors and files not read

- no file failed to parse or validate.
