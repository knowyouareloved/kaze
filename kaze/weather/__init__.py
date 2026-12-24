"""Weather for kaze (roadmap phase 2, days 15–24).

Day 15: observed hourly weather (Open-Meteo's archive of ERA5 reanalysis) for a
documented point grid, one point per prefecture, assigned to grid areas.

- `points`: the point list in `data/weather/sources.json`, checked on load.
- `fetch`:  which point-months are due, fetching them politely within a
  budget, writing the raw JSON exactly as downloaded.
- `parse`:  one raw response -> a tidy hourly table, plus the checks a raw
  month has to pass.
- `report`: `data/weather/WEATHER.md`, what is on disk and whether it passes.

    python -m kaze.weather --plan            # what the next run would fetch
    python -m kaze.weather --fetch --budget 400
    python -m kaze.weather --report data/weather/WEATHER.md

Day 16: archived *forecasts* (Open-Meteo's Previous Model Runs API, JMA MSM:
what was forecast 1 and 2 days before each hour), kept apart from the observed
weather on purpose: a model may only see weather that was known at the time it
predicts.

- `forecast`: parse and check the forecast files, `load_forecast()`, and the
  cut-off: `as_of(df, issue_time)` and `for_day(day, issue_time)`.
- `forecast_report`: `data/weather/FORECASTS.md`.

    python -m kaze.weather --kind forecast --plan
    python -m kaze.weather --kind forecast --fetch --budget 300

Day 18: one capacity-weighted index per area (`index`): each point weighted
by its prefecture's operating solar capacity (day 17), `area_index(df, w)`,
`load_weights()`, and `data/weather/INDEX.md`.

    python -m kaze.weather --index-report data/weather/INDEX.md
"""
from kaze.weather.forecast import as_of, for_day, load_forecast  # noqa: F401
from kaze.weather.index import area_index, load_index, load_weights  # noqa: F401
from kaze.weather.parse import load_observed  # noqa: F401
from kaze.weather.points import Point, load_points  # noqa: F401
