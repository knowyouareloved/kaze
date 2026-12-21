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

Archived *forecasts* (what the forecast said the day before) are day 16 and
are kept apart from this on purpose: a model may only see weather that was
known at the time it predicts.
"""
from kaze.weather.parse import load_observed  # noqa: F401
from kaze.weather.points import Point, load_points  # noqa: F401
