# weather: archived forecasts (Open-Meteo Previous Model Runs)

_built by `python -m kaze.weather --kind forecast --report`; do not edit by hand. what the files are and why this API: `data/weather/sources.json` ("forecast")._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `jma_msm`, leads 1, 2 day(s), processed by kaze.

## the cut-off

a forecast for day D is issued at 18:00 JST on D-1 (default; the real issue time is passed to `as_of()`). a value for hour T at lead N counts as known from T − 24 h × N + 6 h (the lag is an assumption, see sources.json). so tomorrow's hours get:

| hour labels (JST, radiation = the hour ending then) | lead used |
|---|---|
| 01:00 – 12:00 | 1 day(s) before |
| 13:00 – 24:00 | 2 day(s) before |

`kaze.weather.forecast.as_of()` drops every row not known at the issue time and `assert_known()` raises if one gets through; `tests/test_weather_forecast.py` changes every row known after the cut-off and checks that what a model sees doesn't change.

## coverage

as of 2026-12-22 (JST): 46 points, months 2018-01 → 2026-11 (107 months).

- point-months on disk: **0 of 4,922** (0.0%), 0 passing the checks
- still to fetch: 4,922 point-months (about 17 more runs at 300 a run)
- newest months first; a month is asked for once (a forecast doesn't change after it was issued).

| area | points | point-months | of | passing | first | last | raw |
|---|---:|---:|---:|---:|---|---|---:|
| 01 Hokkaido | 1 | 0 | 107 | 0 |  |  | 0.0 MB |
| 02 Tohoku | 7 | 0 | 749 | 0 |  |  | 0.0 MB |
| 03 Tokyo | 8 | 0 | 856 | 0 |  |  | 0.0 MB |
| 04 Chubu | 5 | 0 | 535 | 0 |  |  | 0.0 MB |
| 05 Hokuriku | 3 | 0 | 321 | 0 |  |  | 0.0 MB |
| 06 Kansai | 6 | 0 | 642 | 0 |  |  | 0.0 MB |
| 07 Chugoku | 5 | 0 | 535 | 0 |  |  | 0.0 MB |
| 08 Shikoku | 4 | 0 | 428 | 0 |  |  | 0.0 MB |
| 09 Kyushu | 7 | 0 | 749 | 0 |  |  | 0.0 MB |

## checks

every file is checked by `kaze.weather.forecast.check_month`: units as asked, JST offset, every hour of the month once per lead, values possible; a lead that is null all month is an error, some nulls are a warning (a regional model's runs don't all reach 2 days ahead). a missing value stays missing.

no files yet: the first run of `fetch-weather.yml` on main fetches them.
