# what the physics gets right, and where it misses

_week note 02 · kaze days 14–22 · weather, physics and the panels · forecasts scored up to 30 november 2026_

On 30 may 2025 the forecast for Hokuriku said it would be a dull day: 2.5 GWh of solar. The panels could have made 8.8 GWh. That is the physics baseline's worst miss since march 2024, and it wasn't the physics that got it wrong. Fed the weather as it really turned out, the same model says 7.7 GWh. The evening's weather forecast had the clouds in the wrong place.

So this week's question: knowing where the panels are and what the weather will be, how close does plain physics get to tomorrow's solar, before any machine learning?

## the ingredients

Weather from Open-Meteo at 46 points, one per prefectural office. Two kinds, kept apart: what happened (ERA5, a reanalysis), and what JMA's MSM model forecast, as it stood at 18:00 the day before. A leakage test proves that nothing published later reaches a model.

Panels from METI's list of certified facilities: 47 prefecture files, 389,546 facilities, every address matched to a municipality except 2. That gives 56.0 GW of operating solar in the nine areas. Small home rooftops aren't in the list. Each weather point is weighted by its prefecture's solar capacity.

Physics from pvlib: sun position, panel angle and cell temperature turn the weather into what one kW of panels makes in each hour. One scale per area, k, turns that into MW. It is refitted every day on the last 28 days that would have been known at the time (at least 14). That is all the fitting.

## what it gets right

Scored on 8,665 area-days, the day-ahead forecast is off by 20.1% of the actual, hour by hour (nMAE). The two naive forecasts, tomorrow like the newest known day or like last week's mean, are off by 43.4% and 36.7%. Physics beats both in every area, and has less than half the error of persistence. Over all nine areas it is low by only 0.9%. Each day's total energy is off by 15.6%. The best area is Kyushu at 17.8%, the worst Hokkaido at 25.4%.

As a sanity check, k divided by the certified output sits between 0.97 and 1.26, highest in Hokkaido: the right order of size.

## where it misses

The big misses are the weather. Of the 10 worst days, 9 have the physics on observed weather closer to what happened than the forecast.

The everyday error is the model's. Give the physics the observed weather and the error only drops from 20.1% to 16.0%, so a perfect weather forecast would remove 20% of it (and ERA5 is a model too, so even that is generous). What's left is what one scale per area can't know: panels facing east or west, panels added inside the window, and snow.

Winter shows it. In the three snowy areas winter is the worst season: 32.7% in Hokkaido, 34.9% in Tohoku and 40.1% in Hokuriku, the worst area and season of all. In Tokyo winter is the best season, at 14.9%. My guess is snow lying on the panels, which the model can't see. I haven't tested it.

Tohoku has a problem of its own. Its operator publishes so late that the scale is fitted on data up to 54 days old, as it would be live. Its forecast is low by 4.2%, the only area off by more than one percent, with observed weather too. On 14 march 2026 it forecast 25.8 GWh, the panels could do 53.9, and with observed weather the model still said 27.8. That looks like a scale learned in midwinter applied to spring. Also a guess, also untested.

And time is easy to get wrong. ERA5 labels an hour by its end, the grid labels a half hour by its start. Read the weather's label the wrong way round and the half-hour forecast goes from 20.3% to 35.5%. One hour of slip costs more than the whole weather forecast error.

## what it means for the models

The number to beat is 20.1%. A model that can't beat a formula with one fitted number per area isn't learning anything. The weak spots are named: winter in the north, Tohoku's stale scale, and days when the forecast puts the clouds in the wrong place, which a model working from the same forecast can only partly fix. All of it already sits in one feature table, built by one DuckDB query.

And this is still potential solar, not curtailment. The physics knows nothing about the operators' orders to switch off. Next: a backtest harness that only ever trains on the past, the baselines inside it, and an experiment ledger.

---

Every number above is in [`02-numbers.json`](02-numbers.json) with what it is and where it comes from, written by [`02-numbers.py`](02-numbers.py). It reruns day 20's and day 21's code (`kaze/physics/baseline_report.py`, `kaze/physics/slots.py`) on the committed files cut at 30 november 2026, so the figures match `data/baselines/PHYSICS.md` and `SLOTS.md` as they stood on 29 december, and don't move when those are rebuilt with newer days. The claims made in words, like "physics beats both in every area" or "in Tokyo winter is the best season", are checked there too. `python -m kaze.notes notes/02-weather-physics-and-the-panels.md` fails if a number in the note isn't in that file, and `python notes/02-numbers.py --check` says if the data has moved since (about three minutes).

What to know before quoting it: the actuals are solar generated plus solar curtailed, as each operator publishes them; before december 2026 only the newest version of each file exists, so the scale learns from revised values, which can flatter the scores a little. The capacity weights come from the newest release of the list (as of 30 november 2026), also for 2024 and 2025. The snow and Tohoku explanations are guesses, written as guesses.

Data: the grid operators' エリア需給実績 (credits in `data/grid/sources.json`); weather by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), ERA5 from the Copernicus Climate Change Service and JMA MSM forecasts (credits in `data/weather/sources.json`); certified facilities from METI's FIT/FIP portal (`data/capacity/sources.json`); clear sky and PV model by pvlib.
