Everything in this folder is SYNTHETIC test data in the shape of the real
エリア需給実績 files (Shift-JIS, banner row, header row, 48 half-hour rows a day).
The numbers are made up (but internally consistent: the supply columns add up
to 合計, and 合計 = エリア需要) and must never be shipped as data. The year 2099
in the file name is there to make that obvious.

`SYNTHETIC_eria_jukyu_209901_09.csv` was written by `make_csv()` in
`tests/test_grid_parse.py` (2 days, final, 20-column layout, unquoted,
last slot written `24:00:00`, like the 2024-03 → 2026-03 Kyushu files).

`SYNTHETIC_broken_eria_jukyu_209901_09.csv` (day 09) is the same two final
days, written by `make_broken_csv()` in `tests/test_data_contract.py`, with
four mistakes planted on purpose: a negative solar curtailment (-40 MW,
2099-01-01 12:00), one row in kW instead of MW (2099-01-01 20:00), a 合計 500 MW
too high (2099-01-02 15:00) and a missing row (2099-01-02 05:00). It parses
fine, so only the data contract (`kaze/data/contract.py`) can catch it.

`SYNTHETIC_area-2099.csv` (day 14) is an older **hourly** file in the layout
TEPCO's past-data page describes for `area-YYYY.csv` (unit banner `単位[MWh]`
with a SYNTHETIC label, header DATE, TIME, 東京エリア需要 … 合計, TIME = start of
the hour, 連系線 import-positive), two days of fiscal 2099. Written by
`make_legacy_csv()` in `tests/test_grid_legacy.py`. The real files' unit and
exact first rows haven't been seen yet.
