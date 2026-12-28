"""The feature table as one DuckDB query (roadmap day 22).

`FEATURES_SQL` turns the Parquet inputs into one row per area × day × slot
(48 half hours a day). It expects these relations on the connection
(`kaze.features.build` registers them):

    grid     the grid store's half-hour rows (`kaze.data.store`, a view over
             area=NN/year=YYYY/month=MM/part-0.parquet)
    wx       archived weather forecasts per point and hour (`kaze.weather.
             forecast`'s tidy table as Parquet; time and available_by are JST
             wall-clock)
    weights  area, point, weight: day 18's capacity weights
    cal      area, date and the calendar columns (`kaze.calendar.days`)
    lags     area, lag_days: how many days before the target day the newest
             grid day it may learn from is (`kaze.physics.baseline.last_known_day`)

and three parameters: $start and $end (dates, end excluded), $issue_hour (the
forecast for day D is issued at this hour on D−1, JST) and $material (MWh: a
"curtailment day", day 07's threshold).

What a row may know. The row for day D is what a forecast issued at
$issue_hour on D−1 could have seen, nothing later:

- **grid history** only up to `known_through` = D − lag_days (settled by the
  issue time and already published, the same rule the physics baseline uses).
  Every window below ends at that day. A missing day stays missing: nothing
  is filled.
- **weather** only forecast values with `available_by <= issue`, the freshest
  lead per point and hour (the same rule as `kaze.physics.baseline.day_ahead`),
  then weighted over the area's points like `kaze.weather.index.area_index`
  (a value only if every point with weight has one). On slots by the rule in
  `kaze.align`: a slot sits in the hour labelled floor(start) + 1 h. Each slot
  gets its hour's value (a step); the slot shape comes from `slot` itself.
- **calendar** is known in advance.
- **targets** (`target_*`) are what happened in the slot. They are labels for
  training and scoring, never features (`FEATURES` leaves them out).

Everything is SQL: windows over (area, slot) by date for the per-slot history,
over area by date for the per-day history, `QUALIFY` for the freshest lead,
one GROUP BY for the weighting. The only Python is building the small lookup
tables (`cal`, `lags`, `weights`).
"""
from __future__ import annotations

KEYS = ["area", "date", "slot"]
# when the row's knowledge ends
TIMES = ["start", "issue", "known_through"]

CALENDAR = ["dow", "weekend", "holiday", "new_year", "day_off", "golden_week", "obon", "bridge",
            "prev_day_off", "next_day_off", "days_off_run", "school_break", "month", "day_of_year"]

# the same slot on the newest known day, and over the 7 known days ending there
SLOT_HISTORY = [
    "lag_potential_mw", "mean7_potential_mw", "max7_potential_mw",
    "lag_curtailed_mw", "mean7_curtailed_mw",
    "lag_demand_mw", "mean7_demand_mw",
]
# whole days, ending on the newest known day
DAY_HISTORY = [
    "lag_day_slots", "lag_potential_mwh", "lag_curtailed_mwh", "lag_curtailed_slots",
    "known_days_7d", "curtailed_mwh_7d", "curtailed_days_7d", "curtailed_days_28d",
    "days_since_curtailed",
]
WEATHER = [
    "wx_ghi_wm2", "wx_dni_wm2", "wx_dhi_wm2", "wx_temp_c", "wx_cloud_pct",
    "wx_lead_days", "wx_points", "wx_coverage",
    "wx_day_ghi_wm2", "wx_day_cloud_pct", "wx_day_hours",
]
FEATURES = ["slot", *CALENDAR, *SLOT_HISTORY, *DAY_HISTORY, *WEATHER]
TARGETS = ["target_potential_mw", "target_solar_mw", "target_solar_curtailed_mw", "target_final"]
COLUMNS = [*KEYS, *TIMES, *[c for c in FEATURES if c != "slot"], *TARGETS]

# calendar columns read from `cal` (the rest are computed here)
CAL_COLUMNS = [c for c in CALENDAR if c not in ("month", "day_of_year")]

FEATURES_SQL = """
WITH
spine AS (                    -- every area × day × slot asked for, data or not
    SELECT l.area,
           CAST(d.day AS DATE)                                        AS date,
           CAST(s.slot AS INTEGER)                                    AS slot,
           CAST(d.day AS TIMESTAMP) + to_minutes(CAST(s.slot * 30 AS BIGINT)) AS start,
           CAST(d.day AS TIMESTAMP) - INTERVAL 1 DAY
             + to_hours(CAST($issue_hour AS BIGINT))                  AS issue,
           CAST(CAST(d.day AS DATE) - l.lag_days AS DATE)             AS known_through
    FROM lags l
    CROSS JOIN range(CAST($start AS TIMESTAMP), CAST($end AS TIMESTAMP), INTERVAL 1 DAY) AS d(day)
    CROSS JOIN range(48) AS s(slot)
),
g AS (                        -- the grid, one row per area × day × slot
    SELECT area, date, slot, final, solar_mw, solar_curtailed_mw, demand_mw,
           solar_mw + coalesce(solar_curtailed_mw, 0)                 AS potential_mw,
           coalesce(solar_curtailed_mw, 0)                            AS curtailed_mw
    FROM grid
    WHERE area IN (SELECT area FROM lags) AND date < CAST($end AS DATE)
),
slot_hist AS (                -- per slot, the 7 days ending on each day
    SELECT area, date, slot,
           potential_mw                                   AS lag_potential_mw,
           avg(potential_mw)  OVER w7                     AS mean7_potential_mw,
           max(potential_mw)  OVER w7                     AS max7_potential_mw,
           curtailed_mw                                   AS lag_curtailed_mw,
           avg(curtailed_mw)  OVER w7                     AS mean7_curtailed_mw,
           demand_mw                                      AS lag_demand_mw,
           avg(demand_mw)     OVER w7                     AS mean7_demand_mw
    FROM g
    WINDOW w7 AS (PARTITION BY area, slot ORDER BY date
                  RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW)
),
day_hist AS (                 -- per day
    SELECT area, date,
           count(*)                                       AS slots,
           sum(potential_mw) * 0.5                        AS potential_mwh,
           sum(curtailed_mw) * 0.5                        AS curtailed_mwh,
           count(*) FILTER (WHERE curtailed_mw > 0)       AS curtailed_slots
    FROM g
    GROUP BY area, date
),
day_roll AS (                 -- per day, windows of days ending on it
    SELECT area, date,
           slots                                          AS lag_day_slots,
           CASE WHEN slots = 48 THEN potential_mwh END    AS lag_potential_mwh,
           curtailed_mwh                                  AS lag_curtailed_mwh,
           curtailed_slots                                AS lag_curtailed_slots,
           count(*)                       OVER d7         AS known_days_7d,
           sum(curtailed_mwh)             OVER d7         AS curtailed_mwh_7d,
           count(*) FILTER (WHERE curtailed_mwh >= $material) OVER d7  AS curtailed_days_7d,
           count(*) FILTER (WHERE curtailed_mwh >= $material) OVER d28 AS curtailed_days_28d,
           max(CASE WHEN curtailed_mwh >= $material THEN date END) OVER upto AS last_curtailed
    FROM day_hist
    WINDOW d7   AS (PARTITION BY area ORDER BY date RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW),
           d28  AS (PARTITION BY area ORDER BY date RANGE BETWEEN INTERVAL 27 DAYS PRECEDING AND CURRENT ROW),
           upto AS (PARTITION BY area ORDER BY date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
wx_known AS (                 -- forecast rows with every value, and the day they are for
    SELECT area, point, time, lead_days, available_by,
           ghi_wm2, dni_wm2, dhi_wm2, temp_c, cloud_pct,
           CAST(time - INTERVAL 1 HOUR AS DATE)           AS date   -- labels 01:00 … 24:00 are one day
    FROM wx
    WHERE area IN (SELECT area FROM lags)
      AND ghi_wm2 IS NOT NULL AND dni_wm2 IS NOT NULL AND dhi_wm2 IS NOT NULL
      AND temp_c IS NOT NULL AND cloud_pct IS NOT NULL
),
wx_point AS (                 -- known by the day's issue time, freshest lead per point and hour
    SELECT *
    FROM wx_known
    WHERE available_by <= CAST(date AS TIMESTAMP) - INTERVAL 1 DAY + to_hours(CAST($issue_hour AS BIGINT))
    QUALIFY row_number() OVER (PARTITION BY area, point, time ORDER BY lead_days) = 1
),
wx_sum AS (                   -- weighted over the area's points
    SELECT p.area, p.time, min(p.date)                    AS date,
           sum(w.weight)                                  AS weight,
           count(*)                                       AS wx_points,
           max(p.lead_days)                               AS wx_lead_days,
           sum(w.weight * p.ghi_wm2)                      AS ghi,
           sum(w.weight * p.dni_wm2)                      AS dni,
           sum(w.weight * p.dhi_wm2)                      AS dhi,
           sum(w.weight * p.temp_c)                       AS temp,
           sum(w.weight * p.cloud_pct)                    AS cloud
    FROM wx_point p
    JOIN weights w ON w.area = p.area AND w.point = p.point
    GROUP BY p.area, p.time
),
wx_area AS (                  -- a value only when every weighted point has one
    SELECT area, time, date, wx_points, wx_lead_days,
           least(weight, 1.0)                             AS wx_coverage,
           CASE WHEN weight >= 1 - 1e-9 THEN ghi   / weight END AS wx_ghi_wm2,
           CASE WHEN weight >= 1 - 1e-9 THEN dni   / weight END AS wx_dni_wm2,
           CASE WHEN weight >= 1 - 1e-9 THEN dhi   / weight END AS wx_dhi_wm2,
           CASE WHEN weight >= 1 - 1e-9 THEN temp  / weight END AS wx_temp_c,
           CASE WHEN weight >= 1 - 1e-9 THEN cloud / weight END AS wx_cloud_pct
    FROM wx_sum
),
wx_day AS (                   -- the whole target day, only when all 24 hours are there
    SELECT area, date,
           count(wx_ghi_wm2)                              AS wx_day_hours,
           CASE WHEN count(wx_ghi_wm2) = 24 THEN avg(wx_ghi_wm2) END    AS wx_day_ghi_wm2,
           CASE WHEN count(wx_cloud_pct) = 24 THEN avg(wx_cloud_pct) END AS wx_day_cloud_pct
    FROM wx_area
    GROUP BY area, date
)
SELECT s.area, s.date, s.slot, s.start, s.issue, s.known_through,
       {cal_columns},
       CAST(month(s.date) AS INTEGER)                     AS month,
       CAST(dayofyear(s.date) AS INTEGER)                 AS day_of_year,
       sh.lag_potential_mw, sh.mean7_potential_mw, sh.max7_potential_mw,
       sh.lag_curtailed_mw, sh.mean7_curtailed_mw,
       sh.lag_demand_mw, sh.mean7_demand_mw,
       CAST(dr.lag_day_slots AS INTEGER)                  AS lag_day_slots,
       dr.lag_potential_mwh, dr.lag_curtailed_mwh,
       CAST(dr.lag_curtailed_slots AS INTEGER)            AS lag_curtailed_slots,
       CAST(dr.known_days_7d AS INTEGER)                  AS known_days_7d,
       dr.curtailed_mwh_7d,
       CAST(dr.curtailed_days_7d AS INTEGER)              AS curtailed_days_7d,
       CAST(dr.curtailed_days_28d AS INTEGER)             AS curtailed_days_28d,
       CAST(date_diff('day', dr.last_curtailed, s.known_through) AS INTEGER) AS days_since_curtailed,
       wa.wx_ghi_wm2, wa.wx_dni_wm2, wa.wx_dhi_wm2, wa.wx_temp_c, wa.wx_cloud_pct,
       CAST(wa.wx_lead_days AS INTEGER)                   AS wx_lead_days,
       CAST(coalesce(wa.wx_points, 0) AS INTEGER)         AS wx_points,
       coalesce(wa.wx_coverage, 0.0)                      AS wx_coverage,
       wd.wx_day_ghi_wm2, wd.wx_day_cloud_pct,
       CAST(coalesce(wd.wx_day_hours, 0) AS INTEGER)      AS wx_day_hours,
       t.potential_mw                                     AS target_potential_mw,
       t.solar_mw                                         AS target_solar_mw,
       t.solar_curtailed_mw                               AS target_solar_curtailed_mw,
       t.final                                            AS target_final
FROM spine s
LEFT JOIN cal c        ON c.area = s.area AND c.date = s.date
LEFT JOIN slot_hist sh ON sh.area = s.area AND sh.date = s.known_through AND sh.slot = s.slot
LEFT JOIN day_roll dr  ON dr.area = s.area AND dr.date = s.known_through
LEFT JOIN wx_area wa   ON wa.area = s.area AND wa.time = date_trunc('hour', s.start) + INTERVAL 1 HOUR
LEFT JOIN wx_day wd    ON wd.area = s.area AND wd.date = s.date
LEFT JOIN g t          ON t.area = s.area AND t.date = s.date AND t.slot = s.slot
ORDER BY s.area, s.date, s.slot
"""


def features_sql() -> str:
    """The query with the calendar columns filled in (the only text formatted into it)."""
    return FEATURES_SQL.format(cal_columns=", ".join(f"c.{c}" for c in CAL_COLUMNS))


__all__ = ["KEYS", "TIMES", "CALENDAR", "SLOT_HISTORY", "DAY_HISTORY", "WEATHER", "FEATURES", "TARGETS",
           "COLUMNS", "CAL_COLUMNS", "FEATURES_SQL", "features_sql"]
