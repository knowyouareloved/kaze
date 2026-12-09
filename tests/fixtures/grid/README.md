Everything in this folder is SYNTHETIC test data in the shape of the real
エリア需給実績 files (Shift-JIS, banner row, header row, 48 half-hour rows a day).
The numbers are made up (but internally consistent: the supply columns add up
to 合計, and 合計 = エリア需要) and must never be shipped as data. The year 2099
in the file name is there to make that obvious.

`SYNTHETIC_eria_jukyu_209901_09.csv` was written by `make_csv()` in
`tests/test_grid_parse.py` (2 days, final, 20-column layout, unquoted,
last slot written `24:00:00`, like the 2024-03 → 2026-03 Kyushu files).
