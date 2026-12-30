# weather: the clear sky next to ERA5

_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA.

## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours

every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's grid cell) is at least 20 W/m². kt* above 1 isn't clipped: the Linke turbidity is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky is at least 200 W/m²; the largest values sit at sunrise and sunset, where both numbers are small.

| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|
| 01 Hokkaido | 1 | 28,318 | 2020-05-01 | 2026-11-30 | 0.77 | 0.98 | 5.8% | 0.59% | 0.00% | 1.57 (hokkaido, 2022-09-10 06:00, 34 / 22 W/m²) | 0 |
| 02 Tohoku | 7 | 193,814 | 2020-05-01 | 2026-11-30 | 0.72 | 0.99 | 7.9% | 0.97% | 0.00% | 1.77 (fukushima, 2021-07-17 19:00, 39 / 22 W/m²) | 0 |
| 03 Tokyo | 8 | 220,003 | 2020-06-01 | 2026-11-30 | 0.76 | 1.00 | 11.0% | 1.39% | 0.00% | 1.80 (tochigi, 2021-07-18 19:00, 36 / 20 W/m²) | 0 |
| 04 Chubu | 5 | 138,279 | 2020-06-01 | 2026-11-30 | 0.80 | 1.03 | 15.8% | 2.24% | 0.00% | 1.89 (shizuoka, 2022-07-22 19:00, 38 / 20 W/m²) | 0 |
| 05 Hokuriku | 3 | 83,138 | 2020-06-01 | 2026-11-30 | 0.76 | 1.02 | 13.3% | 1.95% | 0.00% | 1.78 (toyama, 2023-08-11 06:00, 37 / 21 W/m²) | 0 |
| 06 Kansai | 6 | 167,535 | 2020-06-01 | 2026-11-30 | 0.79 | 1.01 | 12.3% | 2.01% | 0.00% | 1.78 (nara, 2021-08-05 19:00, 39 / 22 W/m²) | 0 |
| 07 Chugoku | 5 | 139,097 | 2020-06-01 | 2026-11-30 | 0.77 | 1.01 | 11.5% | 1.65% | 0.00% | 1.70 (hiroshima, 2024-05-14 06:00, 35 / 21 W/m²) | 0 |
| 08 Shikoku | 4 | 111,565 | 2020-06-01 | 2026-11-30 | 0.81 | 1.02 | 14.1% | 1.89% | 0.00% | 1.74 (kagawa, 2024-08-12 19:00, 39 / 22 W/m²) | 0 |
| 09 Kyushu | 7 | 192,759 | 2020-06-01 | 2026-11-30 | 0.73 | 0.98 | 7.0% | 0.76% | 0.00% | 1.63 (oita, 2021-06-21 06:00, 36 / 22 W/m²) | 0 |

all areas: 1,274,508 daylight point-hours, median kt* 0.76, 11.0% above 1, 1.50% above 1.2; with the sun up (1,024,686 hours) 0.00% above 1.2 and the largest 1.17.

### median kt* by season

| area | DJF | MAM | JJA | SON |
|---|---:|---:|---:|---:|
| 01 Hokkaido | 0.84 | 0.82 | 0.71 | 0.75 |
| 02 Tohoku | 0.76 | 0.76 | 0.70 | 0.70 |
| 03 Tokyo | 0.89 | 0.75 | 0.72 | 0.71 |
| 04 Chubu | 0.86 | 0.81 | 0.76 | 0.79 |
| 05 Hokuriku | 0.73 | 0.81 | 0.77 | 0.75 |
| 06 Kansai | 0.81 | 0.79 | 0.77 | 0.80 |
| 07 Chugoku | 0.74 | 0.81 | 0.77 | 0.77 |
| 08 Shikoku | 0.86 | 0.81 | 0.78 | 0.81 |
| 09 Kyushu | 0.74 | 0.72 | 0.71 | 0.76 |

## is the label the end of the hour?

point-days with a daily kt* of at least 0.7: minutes by which the centroid of ERA5's GHI comes after the centroid of the clear sky, for three readings of the label. The right reading is near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30.

| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |
|---|---:|---|---|---|
| 01 Hokkaido | 1,481 | -0.9 (-6.1 to +3.8) | +59.1 (+53.9 to +63.8) | +29.1 (+24.0 to +33.9) |
| 02 Tohoku | 8,885 | -0.4 (-6.6 to +5.4) | +59.6 (+53.4 to +65.4) | +29.6 (+23.3 to +35.4) |
| 03 Tokyo | 10,878 | -1.0 (-6.1 to +3.6) | +59.0 (+53.9 to +63.6) | +28.9 (+23.9 to +33.5) |
| 04 Chubu | 7,392 | -0.9 (-6.7 to +3.1) | +59.1 (+53.3 to +63.1) | +28.9 (+23.3 to +33.0) |
| 05 Hokuriku | 4,128 | -1.4 (-7.3 to +3.6) | +58.6 (+52.7 to +63.6) | +28.6 (+22.6 to +33.6) |
| 06 Kansai | 8,818 | -1.1 (-7.4 to +3.6) | +58.9 (+52.6 to +63.6) | +28.9 (+22.5 to +33.6) |
| 07 Chugoku | 6,992 | -0.7 (-6.3 to +3.6) | +59.3 (+53.7 to +63.6) | +29.4 (+23.8 to +33.7) |
| 08 Shikoku | 6,056 | -0.9 (-6.2 to +3.2) | +59.1 (+53.8 to +63.2) | +29.1 (+23.8 to +33.2) |
| 09 Kyushu | 8,858 | -0.4 (-6.0 to +4.5) | +59.6 (+54.0 to +64.5) | +29.7 (+24.1 to +34.6) |
| all | 63,488 | -0.8 (-6.5 to +3.9) | +59.2 (+53.5 to +63.9) | +29.2 (+23.5 to +33.9) |
