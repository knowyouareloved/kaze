# log

one line (or a few) per day. what i did, what i learned. no skipping, no backfilling.

---

**day 01 · 2026-12-06** · roadmap, scaffold and renewables universe

- **what i did:** planned the whole month in [`ROADMAP.md`](ROADMAP.md): four weeks for four data layers (companies, power prices, projects, green bonds), then the offshore wind model. set up the repo, the python package, tests and CI. built the peer universe of 18 listed names and checked every one against a live source.
- **what i learned:** the TSE infrastructure fund market is tiny right now, five funds, and the newest one (listed march 2026) has an alphanumeric code, 509A, so codes can't be treated as 4-digit numbers anymore. also, abalance, a solar name i expected to include, was delisted in september 2026, so i have to check a universe before trusting it.

**day 02 · 2026-12-07** · extract the EDINET engine into kaze/edinet

- **what i did:** pulled the EDINET reader out of tokyo-comps into its own package, `kaze/edinet`: the API client, the CSV parser and the element mapping, with a documented public API. ported 19 parser and client tests (synthetic data only, no network) and wrote 7 new ones, 36 passing in total. made it work with alphanumeric TSE codes like 509A, and made the report types and the element mapping injectable so the next layers can use it for infrastructure funds.
- **what i learned:** tokyo-comps quietly assumed every TSE code is four digits plus a "0" (7203 → 72030). that stopped being true in 2024, and the newest infra fund in my universe, 509A, would have been silently skipped, not errored. the bugs that worry me most are the ones where nothing breaks.

**day 03 · 2026-12-08** · fetch-grid.yml + kaze/grid/fetch.py (kyushu area files)

- **what i did:** wrote `kaze/grid/fetch.py`, which downloads kyushu's monthly area supply-and-demand files (`eria_jukyu_YYYYMM_09.csv`, 2024-03 → this month) into `data/grid/raw/09/` byte for byte, and only rewrites a file when its bytes changed. it rejects html error pages served as 200, treats a 404 on the newest month as "not published yet", and keeps a `manifest.json` of sha256 checksums with no timestamps, so a day with no new data makes no commit. added `fetch-grid.yml` (daily at 07:23 JST + manual run) and `data/grid/sources.json` with the source and credit. 28 new tests, 64 passing. no real data yet: the build machine can't reach kyuden.co.jp, so the tests use fake responses and a tiny synthetic csv, and the first real files land when the workflow runs on main.
- **what i learned:** do whats necessary -> "only commit what changed" is mostly about not adding noise: without a timestamp the manifest only changes when the data really changes, so the history stays honest. and old months can still change (the current month is provisional, and mistakes get fixed), so i re-download everything and only save what's different. 

**day 04 · 2026-12-09** · kaze/grid/parse.py: kyushu's csv → tidy, validated half-hour table

- **what i did:** wrote `kaze/grid/parse.py`, which turns the shift-jis monthly files into one table: a row per 30-minute slot, english column names, MW, and a `start` time in JST. columns are matched by name, not position, and an unknown column is an error. `validate()` checks 48 slots a day, no duplicate or missing days, that the supply columns add up to 合計, that 合計 = demand on final months, and that curtailment is never negative. ran it on all 34 real kyushu files (2024-03 → 2026-12-09, 48,655 slots): 0 errors, 3 warnings, all of them real quirks of the published data. wrote the format down in `data/grid/FORMAT.md`. added pandas as a dependency. 53 new tests on SYNTHETIC data (`tests/fixtures/grid/`) plus one test on the real files, 118 passing.
- **what i learned:** the files were not as consistent as I thought it would be. The files contained different time formats, extra two columns for half a year, and different dates style in one month. the data proved the interconnector sign for me. generation minus 連系線 = total on every row. (positive = export) also at noon on may 5 2026, kyushu threw away about 60% of its solar even after pumping water uphill and exporting as much as possible. and kyushu exports on about 98% of slots. on the provisional months 合計 and demand disagree by up to 40 MW, so "provisional" really means not finished yet.
