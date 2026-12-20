"""One way in to kaze's data (roadmap day 08).

    from kaze.data import load
    kyushu = load("09")                              # every half hour Kyushu has
    spring = load(["06", "09"], "2026-04-01", "2026-06-01")

`load()` returns the same tidy table `kaze.grid.parse.parse_dir()` does, but
reads it from the Parquet store (`data/grid/store/`, partitioned by
area/year/month) through DuckDB, after an incremental refresh from the raw
files. `query(sql)` runs SQL on the `grid` view; `build()` refreshes the
store. Details: `kaze/data/store.py`; sizes and timings: `data/STORE.md`.

Since day 09 every `load()` checks its rows against the data contract
(`kaze/data/contract.py`, results in `data/CONTRACT.md`) and raises
`ContractError` instead of returning a table that breaks it.

Since day 14 (history backfill) `load_hourly()` gives one hourly table over
the whole history: the older hourly files (`kaze.grid.legacy`) and the
30-minute data averaged into hours. What history is in the store, per area
and year, and what isn't read yet: `data/grid/BACKFILL.md`.
"""
from kaze.data.contract import ContractError, check
from kaze.data.store import StoreError, areas, build, build_hourly, connect, load, load_hourly, query

__all__ = ["ContractError", "StoreError", "areas", "build", "build_hourly", "check", "connect", "load",
           "load_hourly", "query"]
