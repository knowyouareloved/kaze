"""Grid data: the area supply-and-demand results (エリア需給実績) that each
general transmission and distribution operator publishes as 30-minute CSVs.

  fetch  - download the monthly files, raw bytes untouched (day 03, Kyushu)
  parse  - Shift-JIS CSV -> tidy, validated half-hour table (day 04, Kyushu)
"""
