# history in the store (day 14 backfill)

What `kaze.data` holds for each area, and what it doesn't. Rebuilt by `python -m kaze.data --backfill-report data/grid/BACKFILL.md` (the fetch workflow runs it after every refresh). Built from the store and `data/grid/sources.json` only.

Two tables, one store: the **half-hour** table (`kaze.data.load()`, the 30-minute monthly files, also read from yearly zips) and the **hourly** table (older hourly files, `kaze.grid.legacy`). `kaze.data.load_hourly()` puts both on one hourly scale; where both exist for an hour, the 30-minute data wins.

## rows per area and calendar year

half-hour rows (48 a day) / hourly rows (24 a day). blank = nothing in the store.

| area | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | 2027 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 01 Hokkaido | 6,600 h | 8,760 h | 6,552 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 13,200 / 2,184 h | 17,520 | 17,328 |  |
| 02 Tohoku |  |  |  |  |  |  |  |  | 16,080 | 17,520 | 16,032 |  |
| 03 Tokyo | 6,600 h | 8,760 h | 8,760 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 16,080 / 744 h | 17,520 | 17,520 | 71 |
| 04 Chubu |  |  |  |  |  |  |  |  | 14,688 | 17,520 | 17,520 | 70 |
| 05 Hokuriku | 6,600 h | 8,760 h | 8,760 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 13,200 / 2,184 h | 17,520 | 17,520 | 70 |
| 06 Kansai | 6,600 h | 8,760 h | 8,760 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 13,200 / 1,440 h | 17,520 | 17,520 | 70 |
| 07 Chugoku |  |  |  |  |  |  |  |  | 13,200 | 17,520 | 17,520 | 71 |
| 08 Shikoku |  |  |  |  |  |  |  |  | 14,688 | 17,520 | 17,520 | 71 |
| 09 Kyushu | 6,600 h | 8,760 h | 8,760 h | 8,760 h | 8,784 h | 8,760 h | 8,760 h | 8,760 h | 14,688 / 2,184 h | 17,520 | 17,520 | 71 |
| 10 Okinawa |  |  |  |  |  |  |  |  |  |  |  |  |

`h` marks hourly rows. totals: 443,198 half-hour rows, 346,248 hourly rows.

## where each area's history starts, and what isn't read

| area | half-hour | hourly | from yearly zips | older files | read / listed | what's known |
|---|---|---|---:|---|---:|---|
| 01 Hokkaido | 2024-04 → 2026-12 | 2016-04 → 2024-03 |  | verified | 31 / 31 | one hourly file per quarter, sup_dem_results_YYYY_Nq.csv, FY2016 to FY2023 (2016-04 to 2024-03), 32 files listed on the operator's page. 2018 q2 is an .xls and isn't fetched, so 2018-07 to 2018-09 stays missing. first rows of 2016 1q, 2019 1q and 2023 4q read: 単位[MWh], 月日 only at 0時, 時刻 like 0時, columns end in 供給力合計. |
| 02 Tohoku | 2024-02 → 2026-11 | none |  | unknown | 0 / ? | not looked for: the operator's data site has been paused since 2026-12-18 (see outage). the download page listed the 30-minute monthly files from 2024-02 only **next:** when the site is back, find whether Tohoku still publishes anything before 2024-02 |
| 03 Tokyo | 2024-02 → 2027-01 | 2016-04 → 2024-01 |  | verified | 8 / 8 | one hourly file per fiscal year, area-2016.csv … area-2023.csv, listed on area_jukyu_p-j.html (checked 2026-12-20). the page says TIME is the start of the hour, values are the hour's energy (1時間値), 揚水 is + for generation and − for pumping; it doesn't name the unit. from 2024-02 Tokyo publishes the 30-minute monthly files instead. |
| 04 Chubu | 2024-03 → 2027-01 | none | 32 | unverified | 0 / ? | the yearly zips eria_jukyu_2023.zip … eria_jukyu_2026.zip hold the 30-minute monthly files from 2024-03 and are read into the store since day 14. FY2022 and earlier are YYYY_areabalance_current_term.csv files (a different format), per the operator's page on 2026-12-10; their urls weren't recorded. on 2026-12-23 the page (https://powergrid.chuden.co.jp/denkiyoho/) was read again without javascript and showed no areabalance link, so the file urls are still not known **next:** open the operator's page in a browser and copy the areabalance links, then check their format |
| 05 Hokuriku | 2024-04 → 2027-01 | 2016-04 → 2024-03 |  | verified | 76 / 76 | 76 csv files, 2016-04 to 2024-03, listed on the operator's archive page: one per quarter until 2018-09, one per month from 2018-10 (2019-10 is named area_jisseki_rikuden201910_01.csv). all 76 opened on 2026-12-30: one layout, Shift-JIS, names in the row above DATE,TIME and the unit (MWh) in the DATE,TIME row; four notes (※) on top, the fourth saying 0:00 is the mean of 0:00 to 1:00, so TIME is the hour's start. no 合計 column: generation + 連系線 = エリア需要 within 3 MW on all 70,128 hours, 連系線 import-positive. 地熱 is 0 in the first three files and blank after. |
| 06 Kansai | 2024-04 → 2027-01 | 2016-04 → 2024-02 |  | verified | 8 / 8 | one hourly file per fiscal year, area_jyukyu_jisseki_YYYY.csv, FY2016 to FY2023, 8 files listed on the operator's page. the page says the 2023 file covers april to february, and its last row is 2024-02-29 23:00, so 2024-03 stays missing between it and the 30-minute files (from 2024-04). first rows of 2016 and 2023 read: DATE_TIME in one cell, unit 〔MWh〕 in every column name, no 合計 column. |
| 07 Chugoku | 2024-04 → 2027-01 | none |  | unknown | 0 / ? | FY2023 and earlier are on https://www.energia.co.jp/nw/service/retailer/data/area/, linked from the operator's page as 需給調整情報 (link seen on 2026-12-23). that page itself didn't load from here, so no file url is known **next:** open that page in a browser and record the file urls |
| 08 Shikoku | 2024-03 → 2027-01 | none |  | listed | 0 / 8 | one Excel file per fiscal year, jukyu2016.xlsx to jukyu2023.xlsx (the last one until 2024-02), listed on the operator's download page. kaze reads no Excel files and the layout hasn't been seen, so nothing is fetched yet. **next:** look at one file, then decide whether an Excel reader (openpyxl, a new dependency) is worth it |
| 09 Kyushu | 2024-03 → 2027-01 | 2016-04 → 2024-03 |  | verified | 32 / 32 | one hourly file per quarter, area_jyukyu_jisseki_YYYY_NQ.csv, FY2016 to FY2023 (2016-04 to 2024-03), 32 files listed on the operator's page; FY2016 to FY2018 are named by Heisei year (H28, H29, H30). first rows of H28 1Q, 2023 1Q and 2023 4Q read: the same layout as Kansai, the pumping column is 揚水等 in 2023. 2024-03 is also in the 30-minute files, which win. |
| 10 Okinawa | none | none |  | unknown | 0 / ? | no files fetched at all yet (the monthly url gets HTTP 403) **next:** first get the current files |

`verified` = the operator's page lists the files and kaze reads them; `listed` = the page lists the files, but their layout hasn't been seen, so there's no reader; `unverified` = file names noted but not seen on the page; `unknown` = no file urls recorded. Only verified files are fetched (up to 8 new ones per area and day), nothing is guessed.

## months missing in the middle

neither half-hour nor hourly rows, although there are rows before and after.

- 01 Hokkaido: 2018-07, 2018-08, 2018-09
- 06 Kansai: 2024-03

## months read from yearly zips

32 monthly partitions come from inside a yearly zip (the partition's source is `zip:member`).
zip copies not used because a newer monthly csv of the same month is on disk: `04/eria_jukyu_2026.zip:eria_jukyu_202611_04.csv`.

## older hourly files read

| file | rows | months | unit | TIME | 連系線 as published | warnings |
|---|---:|---:|---|---|---|---|
| `01/sup_dem_results_2016_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2016_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2016_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2016_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2017_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2017_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2017_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2017_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2018_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2018_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2018_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2019_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2019_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2019_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2019_4q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2020_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2020_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2020_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2020_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2021_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2021_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2021_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2021_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | 9 known rows where generation − interconnector != 合計 (max off 12 MW), kept as published |
| `01/sup_dem_results_2022_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2022_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2022_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2022_4q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2023_1q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2023_2q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2023_3q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `01/sup_dem_results_2023_4q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `03/area-2016.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2017.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2018.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2019.csv` | 8,784 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2020.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2021.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2022.csv` | 8,760 | 12 | 万kWh | hour start | import-positive | - |
| `03/area-2023.csv` | 7,344 | 10 | 万kWh | hour start | import-positive | - |
| `05/area_jisseki_rikuden201604_06.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `05/area_jisseki_rikuden201607_09.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `05/area_jisseki_rikuden201610_12.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `05/area_jisseki_rikuden201701_03.csv` | 2,160 | 3 | MWh | hour start | import-positive | 2160 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201704_06.csv` | 2,184 | 3 | MWh | hour start | import-positive | 2184 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201707_09.csv` | 2,208 | 3 | MWh | hour start | import-positive | 2208 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201710_12.csv` | 2,208 | 3 | MWh | hour start | import-positive | 2208 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201801_03.csv` | 2,160 | 3 | MWh | hour start | import-positive | 2160 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201804_06.csv` | 2,184 | 3 | MWh | hour start | import-positive | 2184 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201807_09.csv` | 2,208 | 3 | MWh | hour start | import-positive | 2208 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201810.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201811.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201812.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201901.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201902.csv` | 672 | 1 | MWh | hour start | import-positive | 672 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201903.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201904.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201905.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201906.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201907.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201908.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201909.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201910_01.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201911.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden201912.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202001.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202002.csv` | 696 | 1 | MWh | hour start | import-positive | 696 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202003.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202004.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202005.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202006.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202007.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202008.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202009.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202010.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202011.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202012.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202101.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202102.csv` | 672 | 1 | MWh | hour start | import-positive | 672 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202103.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202104.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202105.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202106.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202107.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202108.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202109.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202110.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202111.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202112.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202201.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202202.csv` | 672 | 1 | MWh | hour start | import-positive | 672 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202203.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202204.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202205.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202206.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202207.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202208.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202209.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202210.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202211.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202212.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202301.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202302.csv` | 672 | 1 | MWh | hour start | import-positive | 672 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202303.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202304.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202305.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202306.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202307.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202308.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202309.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202310.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202311.csv` | 720 | 1 | MWh | hour start | import-positive | 720 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202312.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202401.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202402.csv` | 696 | 1 | MWh | hour start | import-positive | 696 blank values in geothermal_mw, kept as NaN |
| `05/area_jisseki_rikuden202403.csv` | 744 | 1 | MWh | hour start | import-positive | 744 blank values in geothermal_mw, kept as NaN |
| `06/area_jyukyu_jisseki_2016.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2017.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2018.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2019.csv` | 8,784 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2020.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2021.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2022.csv` | 8,760 | 12 | MWh | hour start | import-positive | - |
| `06/area_jyukyu_jisseki_2023.csv` | 8,040 | 11 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2019_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2019_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2019_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2019_4Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2020_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2020_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2020_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2020_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2021_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2021_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2021_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2021_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2022_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2022_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2022_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2022_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2023_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2023_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2023_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_2023_4Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H28_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H28_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H28_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H28_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H29_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H29_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H29_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H29_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H30_1Q.csv` | 2,184 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H30_2Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H30_3Q.csv` | 2,208 | 3 | MWh | hour start | import-positive | - |
| `09/area_jyukyu_jisseki_H30_4Q.csv` | 2,160 | 3 | MWh | hour start | import-positive | - |

## hours published both ways

Where an old hourly file and the 30-minute files cover the same hours, the two are compared column by column (hourly value vs the mean of the two half hours).

| area | column | hours | max abs diff (MW) | mean abs diff (MW) |
|---|---|---:|---:|---:|
| 09 | demand_mw | 744 | 0.0 | 0.00 |
| 09 | nuclear_mw | 744 | 12.0 | 0.02 |
| 09 | thermal_mw | 744 | 241.0 | 213.43 |
| 09 | hydro_mw | 744 | 0.0 | 0.00 |
| 09 | geothermal_mw | 744 | 0.0 | 0.00 |
| 09 | biomass_mw | 744 | 0.0 | 0.00 |
| 09 | solar_mw | 744 | 0.5 | 0.01 |
| 09 | solar_curtailed_mw | 744 | 2.0 | 0.06 |
| 09 | wind_mw | 744 | 14.5 | 0.26 |
| 09 | wind_curtailed_mw | 744 | 0.5 | 0.01 |
| 09 | pumped_hydro_mw | 744 | 50.0 | 7.19 |
| 09 | interconnector_mw | 744 | 4.0 | 0.86 |
| 09 | supply_total_mw | 744 | 15.0 | 0.17 |

## errors and files not read

- no file failed to parse or validate.
