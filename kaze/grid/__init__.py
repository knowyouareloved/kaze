"""Grid data: the area supply-and-demand results (エリア需給実績) that each
general transmission and distribution operator publishes as 30-minute CSVs.

  fetch  - download the monthly files, raw bytes untouched (day 03, Kyushu)
  parse  - CSV -> tidy, validated half-hour table (day 04 Kyushu, day 06 all
           areas with files: slot start/end, UTF-8, per-area 連系線 sign)
  summary - solar share by area x month x hour -> data/grid/summary.json and
           site/heatmaps/ (day 06)
  curtailment - curtailment ledger by area x month / fiscal year / hour,
           checked against published figures -> data/grid/curtailment.json,
           data/grid/CURTAILMENT.md (day 07)
  revisions - the git history of data/grid/raw/ as a snapshot store: as_of(area,
           when) and how much published values change after we record them ->
           data/grid/revisions.json, data/grid/REVISIONS.md (day 10)

Since day 08 summary and curtailment read their rows through kaze.data.load()
(the Parquet store); fetch and parse still work on the raw files.
"""
