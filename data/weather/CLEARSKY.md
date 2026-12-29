# weather: the clear sky next to ERA5

_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA.

## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours

every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's grid cell) is at least 20 W/m². kt* above 1 isn't clipped: the Linke turbidity is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky is at least 200 W/m²; the largest values sit at sunrise and sunset, where both numbers are small.

| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|
| 01 Hokkaido | 1 | 25,078 | 2021-02-01 | 2026-11-30 | 0.78 | 0.98 | 6.0% | 0.57% | 0.00% | 1.57 (hokkaido, 2022-09-10 06:00, 34 / 22 W/m²) | 0 |
| 02 Tohoku | 7 | 172,478 | 2021-02-01 | 2026-11-30 | 0.73 | 0.99 | 8.1% | 0.95% | 0.00% | 1.77 (fukushima, 2021-07-17 19:00, 39 / 22 W/m²) | 0 |
| 03 Tokyo | 8 | 195,721 | 2021-02-01 | 2026-11-30 | 0.77 | 1.01 | 11.2% | 1.35% | 0.00% | 1.80 (tochigi, 2021-07-18 19:00, 36 / 20 W/m²) | 0 |
| 04 Chubu | 5 | 124,268 | 2021-02-01 | 2026-11-30 | 0.80 | 1.03 | 16.1% | 2.30% | 0.00% | 1.89 (shizuoka, 2022-07-22 19:00, 38 / 20 W/m²) | 0 |
| 05 Hokuriku | 3 | 74,720 | 2021-02-01 | 2026-11-30 | 0.77 | 1.02 | 13.9% | 2.02% | 0.00% | 1.78 (toyama, 2023-08-11 06:00, 37 / 21 W/m²) | 0 |
| 06 Kansai | 6 | 149,335 | 2021-02-01 | 2026-11-30 | 0.79 | 1.01 | 12.5% | 2.09% | 0.00% | 1.78 (nara, 2021-08-05 19:00, 39 / 22 W/m²) | 0 |
| 07 Chugoku | 5 | 123,501 | 2021-03-01 | 2026-11-30 | 0.78 | 1.01 | 11.9% | 1.70% | 0.00% | 1.70 (hiroshima, 2024-05-14 06:00, 35 / 21 W/m²) | 0 |
| 08 Shikoku | 4 | 99,029 | 2021-03-01 | 2026-11-30 | 0.81 | 1.02 | 14.4% | 1.96% | 0.00% | 1.74 (kagawa, 2024-08-12 19:00, 39 / 22 W/m²) | 0 |
| 09 Kyushu | 7 | 171,116 | 2021-03-01 | 2026-11-30 | 0.73 | 0.99 | 7.1% | 0.74% | 0.00% | 1.63 (oita, 2021-06-21 06:00, 36 / 22 W/m²) | 0 |

all areas: 1,135,246 daylight point-hours, median kt* 0.77, 11.2% above 1, 1.52% above 1.2; with the sun up (913,869 hours) 0.00% above 1.2 and the largest 1.17.

### median kt* by season

| area | DJF | MAM | JJA | SON |
|---|---:|---:|---:|---:|
| 01 Hokkaido | 0.84 | 0.82 | 0.71 | 0.76 |
| 02 Tohoku | 0.77 | 0.76 | 0.70 | 0.70 |
| 03 Tokyo | 0.89 | 0.75 | 0.73 | 0.72 |
| 04 Chubu | 0.86 | 0.81 | 0.77 | 0.79 |
| 05 Hokuriku | 0.73 | 0.81 | 0.78 | 0.75 |
| 06 Kansai | 0.80 | 0.79 | 0.78 | 0.80 |
| 07 Chugoku | 0.74 | 0.81 | 0.78 | 0.77 |
| 08 Shikoku | 0.86 | 0.81 | 0.78 | 0.81 |
| 09 Kyushu | 0.73 | 0.72 | 0.71 | 0.76 |

## is the label the end of the hour?

point-days with a daily kt* of at least 0.7: minutes by which the centroid of ERA5's GHI comes after the centroid of the clear sky, for three readings of the label. The right reading is near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30.

| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |
|---|---:|---|---|---|
| 01 Hokkaido | 1,330 | -0.9 (-6.1 to +3.8) | +59.1 (+53.9 to +63.8) | +29.1 (+23.9 to +33.9) |
| 02 Tohoku | 8,024 | -0.4 (-6.6 to +5.4) | +59.6 (+53.4 to +65.4) | +29.6 (+23.3 to +35.4) |
| 03 Tokyo | 9,806 | -1.0 (-6.1 to +3.6) | +59.0 (+53.9 to +63.6) | +28.8 (+23.8 to +33.5) |
| 04 Chubu | 6,674 | -0.9 (-6.6 to +3.1) | +59.1 (+53.4 to +63.1) | +28.9 (+23.3 to +33.0) |
| 05 Hokuriku | 3,742 | -1.4 (-7.4 to +3.6) | +58.6 (+52.6 to +63.6) | +28.6 (+22.5 to +33.4) |
| 06 Kansai | 7,874 | -1.1 (-7.3 to +3.8) | +58.9 (+52.7 to +63.8) | +28.9 (+22.7 to +33.8) |
| 07 Chugoku | 6,217 | -0.7 (-6.3 to +3.5) | +59.3 (+53.7 to +63.5) | +29.4 (+23.8 to +33.6) |
| 08 Shikoku | 5,346 | -0.9 (-6.3 to +3.1) | +59.1 (+53.7 to +63.1) | +29.1 (+23.8 to +33.2) |
| 09 Kyushu | 7,878 | -0.4 (-6.1 to +4.5) | +59.6 (+53.9 to +64.5) | +29.7 (+24.0 to +34.6) |
| all | 56,891 | -0.8 (-6.5 to +3.9) | +59.2 (+53.5 to +63.9) | +29.1 (+23.4 to +33.9) |
