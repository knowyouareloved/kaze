"""One way in to kaze's data (roadmap day 08).

    from kaze.data import load
    kyushu = load("09")                              # every half hour Kyushu has
    spring = load(["06", "09"], "2026-04-01", "2026-06-01")

`load()` returns the same tidy table `kaze.grid.parse.parse_dir()` does, but
reads it from the Parquet store (`data/grid/store/`, partitioned by
area/year/month) through DuckDB, after an incremental refresh from the raw
files. `query(sql)` runs SQL on the `grid` view; `build()` refreshes the
store. Details: `kaze/data/store.py`; sizes and timings: `data/STORE.md`.
"""
from kaze.data.store import StoreError, areas, build, connect, load, query

__all__ = ["StoreError", "areas", "build", "connect", "load", "query"]
