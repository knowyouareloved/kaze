Everything in this folder is SYNTHETIC test data for `kaze/capacity` (day 17).
Nothing here is real and none of it may be shipped as data.

- `SYNTHETIC_PublicInfo.html` has the shape of the FIT/FIP portal's public
  page (https://www.fit-portal.go.jp/PublicInfo): one 「YYYY年M月D日 時点」
  line and one link per prefecture, plus two links that aren't prefecture
  files. The date (2099-01-31) and the file ids (`SYNTHETIC01`…) are made up.

The Excel workbooks the tests read are written at test time by
`make_workbook()` and `make_code_list()` in `tests/test_capacity.py`, in the
layout of the real files (header rows copied from the 2026-11-30 release and
MIC's code list of R6.1.1). Their operators are called 「SYNTHETIC…」, their
facility ids start with `SYN`, and the municipality codes in the synthetic
code list are made up (only their first two digits, the prefecture, are
checked).
