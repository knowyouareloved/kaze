"""SQL over the store (roadmap day 08).

`LEDGER_SQL` is day 07's curtailment ledger (`kaze.grid.curtailment.ledger`)
written as one DuckDB query over the `grid` view: the same energy totals,
rates, day counts and hours, per area × fiscal year or per area × month, in
one pass over every area. It exists to show the store answers the same
question the pandas code does; `tests/test_data_sql.py` checks they agree.

What it leaves out: the time of each period's peak curtailed half hour (ties
make "the first one" a pandas-ordering detail) and the by-hour table.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from kaze.data import store as ds
from kaze.grid.curtailment import MATERIAL_DAY_MWH

# the period expression per grain; the only text formatted into the SQL
_PERIOD = {
    "fiscal_year": "CAST(year(start) - CASE WHEN month(start) < 4 THEN 1 ELSE 0 END AS INTEGER)",
    "month": "strftime(start, '%Y-%m')",
}

LEDGER_SQL = """
WITH slots AS (
    SELECT area, date, slot, final,
           {period}                          AS period,
           strftime(start, '%Y-%m')          AS month_label,
           coalesce(solar_mw, 0)             AS solar,
           coalesce(solar_curtailed_mw, 0)   AS solar_c,
           coalesce(wind_mw, 0)              AS wind,
           coalesce(wind_curtailed_mw, 0)    AS wind_c
    FROM grid
),
days AS (
    SELECT area, period, date,
           count(DISTINCT slot)              AS slots,
           sum(solar_c + wind_c) * 0.5       AS vre_curtailed_mwh
    FROM slots
    GROUP BY area, period, date
),
day_counts AS (
    SELECT area, period,
           count(*)                                              AS days,
           count(*) FILTER (WHERE slots = 48)                    AS complete_days,
           count(*) FILTER (WHERE vre_curtailed_mwh > 0)         AS curtailed_days,
           count(*) FILTER (WHERE vre_curtailed_mwh >= $min_day_mwh) AS material_days
    FROM days
    GROUP BY area, period
),
energy AS (
    SELECT area, period,
           count(DISTINCT month_label)                           AS months,
           bool_and(final)                                       AS final,
           sum(solar) * 0.5                                      AS solar_mwh,
           sum(solar_c) * 0.5                                    AS solar_curtailed_mwh,
           sum(wind) * 0.5                                       AS wind_mwh,
           sum(wind_c) * 0.5                                     AS wind_curtailed_mwh,
           count(*) FILTER (WHERE solar_c + wind_c > 0) * 0.5    AS curtailed_hours,
           max(solar_c)                                          AS max_solar_curtailed_mw
    FROM slots
    GROUP BY area, period
)
SELECT e.area, e.period, e.months, e.final, d.days, d.complete_days,
       e.solar_mwh, e.solar_curtailed_mwh, e.wind_mwh, e.wind_curtailed_mwh,
       e.solar_curtailed_mwh / nullif(e.solar_mwh + e.solar_curtailed_mwh, 0)       AS solar_rate,
       e.wind_curtailed_mwh / nullif(e.wind_mwh + e.wind_curtailed_mwh, 0)          AS wind_rate,
       (e.solar_curtailed_mwh + e.wind_curtailed_mwh)
         / nullif(e.solar_mwh + e.wind_mwh + e.solar_curtailed_mwh + e.wind_curtailed_mwh, 0) AS vre_rate,
       d.curtailed_days, d.material_days, e.curtailed_hours, e.max_solar_curtailed_mw
FROM energy e JOIN day_counts d USING (area, period)
ORDER BY e.area, e.period
"""


def ledger_sql(grain: str = "fiscal_year") -> str:
    """The ledger query for a grain: "fiscal_year" (april–march) or "month"."""
    if grain not in _PERIOD:
        raise ValueError(f"grain must be one of {sorted(_PERIOD)}, not {grain!r}")
    return LEDGER_SQL.format(period=_PERIOD[grain])


def ledger(grain: str = "fiscal_year", min_day_mwh: float = MATERIAL_DAY_MWH,
           store: Path | None = None, raw: Path = ds.RAW, refresh: bool = True) -> pd.DataFrame:
    """Run the ledger query on the store (refreshed first by default)."""
    if refresh:
        ds.build(raw, store)
    return ds.query(ledger_sql(grain), {"min_day_mwh": min_day_mwh}, store=store, raw=raw)
