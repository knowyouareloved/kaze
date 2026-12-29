# incidents

When a pipeline run fails in a way that matters, it gets one entry here: the alert, the diagnosis, the fix and the backfill, each with the run or the PR that shows it. Facts only from kaze's own runs and files. Newest first.

---

## 2026-12-25 · older hourly files with new column names · fetch red 4 nights

**impact.** No wrong data reached the store or the page. The half-hour store and the data contract passed every night (`contract: 9 areas checked, 0 failing`), so `site/data/areas.json` and the ledger kept updating. What was missing: the older hourly history of the files that failed, which `kaze.data.load_hourly()` refuses while an area has a failed file. Nothing downstream used that history yet.

**alert.** "Fetch grid data (all areas)" ended red four nights in a row:

| night (UTC) | run | hourly files failed |
|---|---|---:|
| 2026-12-25 02:38 | [51710849378](https://github.com/knowyouareloved/kaze/actions/runs/51710849378) | 3 |
| 2026-12-26 02:25 | [51883737271](https://github.com/knowyouareloved/kaze/actions/runs/51883737271) | 4 |
| 2026-12-27 01:40 | [52039427033](https://github.com/knowyouareloved/kaze/actions/runs/52039427033) | 4 |
| 2026-12-28 02:13 | [52207863236](https://github.com/knowyouareloved/kaze/actions/runs/52207863236) | 4 |

The failing step was the store refresh, `python -m kaze.data --backfill-report data/grid/BACKFILL.md`, which exits 1 when any file fails to parse or validate.

**diagnosis.** From the run logs (`error area=…` lines of the store refresh):

- on 25 Dec three Kyushu quarterly files were downloaded for the first time ("new" in the fetch step): `area_jyukyu_jisseki_H30_3Q.csv`, `area_jyukyu_jisseki_H30_4Q.csv` and `area_jyukyu_jisseki_2019_1Q.csv` (2018-10 to 2019-06). The reader stopped all three with `unknown column(s)`: `火力等` in all three, `連系線潮流` in the two H30 files. They are the same columns as 火力 (thermal) and 連系線 (interconnector) under other names.
- from 26 Dec a fourth file failed: Hokkaido's `sup_dem_results_2021_4q.csv`, `validation failed`. Nine daytime hours of 2022-03-31 don't add up to Hokkaido's own 合計, 4 to 12 MW off, more than the 3 MW the balance check allows.

The reader did what it was built to do: a column it doesn't know is an error, not a guess. The cost was a red run for every other area too.

**fix.** [PR #61](https://github.com/knowyouareloved/kaze/pull/61), merged 2026-12-28 10:17 UTC (ffd54ff):

- `火力等` and `連系線潮流` became known names in `kaze/grid/legacy_formats.py`; with them, generation and interconnector add up to demand on all 6,552 rows of the three files (checked in that PR).
- the nine Hokkaido hours are listed by name in `KNOWN_OFF_BALANCE` (`kaze/grid/legacy.py`), kept as published and shown as a warning. The 3 MW check itself is unchanged: another hour, a bigger gap or the same gap in another file still stops the file, and each has a test.
- written down in `data/grid/FORMAT.md` (entry of 2026-12-28).

**backfill.** No new download was needed: the four raw files were already committed, as downloaded. The first run after the fix, 2026-12-29 04:14 UTC ([52447196673](https://github.com/knowyouareloved/kaze/actions/runs/52447196673)), was green and re-read the hourly history: `378 written … 0 errors`, 276,120 hourly rows against 267,408 the night before, so 8,712 more rows. It rebuilt `data/grid/BACKFILL.md`.

**what stops it happening quietly.** The parser tests in `tests/test_grid_legacy_formats.py` check that each unknown column, unit or layout is an error. Since this entry, `test_a_renamed_column_in_one_quarter_turns_the_run_red_and_says_which` also checks the whole path on SYNTHETIC files: one quarter with a made-up column name makes the store refresh exit 1, the message names the file and the column, `load_hourly()` refuses the area, and the other quarter still loads.

**left open.** Kyushu publishes these files on [its エリア需給実績 page](https://www.kyuden.co.jp/td_area_jukyu/jukyu.html) (source of the urls in `kaze/grid/legacy.py`). A future rename will fail the same way, loudly, and need the same one-line fix.
