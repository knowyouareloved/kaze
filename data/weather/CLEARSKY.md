# weather: the clear sky next to ERA5

_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA.

## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours

every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's grid cell) is at least 20 W/m². kt* above 1 isn't clipped: the Linke turbidity is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky is at least 200 W/m²; the largest values sit at sunrise and sunset, where both numbers are small.

| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|
| 01 Hokkaido | 1 | 9,497 | 2024-09-01 | 2026-11-30 | 0.77 | 0.98 | 5.8% | 0.57% | 0.00% | 1.53 (hokkaido, 2026-09-10 06:00, 33 / 22 W/m²) | 0 |
| 02 Tohoku | 7 | 64,351 | 2024-09-01 | 2026-11-30 | 0.73 | 0.99 | 8.1% | 1.01% | 0.00% | 1.70 (miyagi, 2025-09-02 06:00, 34 / 20 W/m²) | 0 |
| 03 Tokyo | 8 | 72,417 | 2024-10-01 | 2026-11-30 | 0.75 | 1.00 | 10.7% | 1.22% | 0.00% | 1.71 (gunma, 2026-05-30 19:00, 35 / 21 W/m²) | 0 |
| 04 Chubu | 5 | 45,516 | 2024-10-01 | 2026-11-30 | 0.80 | 1.03 | 15.4% | 2.22% | 0.00% | 1.74 (aichi, 2025-08-02 06:00, 42 / 24 W/m²) | 0 |
| 05 Hokuriku | 3 | 27,357 | 2024-10-01 | 2026-11-30 | 0.77 | 1.02 | 13.2% | 2.02% | 0.00% | 1.74 (fukui, 2025-04-26 06:00, 36 / 21 W/m²) | 0 |
| 06 Kansai | 6 | 55,191 | 2024-10-01 | 2026-11-30 | 0.80 | 1.01 | 12.3% | 2.02% | 0.00% | 1.73 (shiga, 2025-07-30 06:00, 35 / 20 W/m²) | 0 |
| 07 Chugoku | 5 | 45,796 | 2024-10-01 | 2026-11-30 | 0.78 | 1.01 | 11.5% | 1.65% | 0.00% | 1.68 (shimane, 2025-07-15 06:00, 34 / 20 W/m²) | 0 |
| 08 Shikoku | 4 | 36,743 | 2024-10-01 | 2026-11-30 | 0.82 | 1.02 | 14.2% | 1.97% | 0.00% | 1.74 (tokushima, 2026-08-11 19:00, 37 / 21 W/m²) | 0 |
| 09 Kyushu | 7 | 63,532 | 2024-10-01 | 2026-11-30 | 0.74 | 0.98 | 6.6% | 0.68% | 0.00% | 1.60 (oita, 2025-06-05 06:00, 38 / 24 W/m²) | 0 |

all areas: 420,400 daylight point-hours, median kt* 0.77, 10.9% above 1, 1.47% above 1.2; with the sun up (337,111 hours) 0.00% above 1.2 and the largest 1.14.

### median kt* by season

| area | DJF | MAM | JJA | SON |
|---|---:|---:|---:|---:|
| 01 Hokkaido | 0.83 | 0.77 | 0.72 | 0.76 |
| 02 Tohoku | 0.79 | 0.73 | 0.72 | 0.69 |
| 03 Tokyo | 0.90 | 0.73 | 0.72 | 0.67 |
| 04 Chubu | 0.87 | 0.80 | 0.80 | 0.74 |
| 05 Hokuriku | 0.74 | 0.79 | 0.81 | 0.72 |
| 06 Kansai | 0.81 | 0.78 | 0.82 | 0.77 |
| 07 Chugoku | 0.76 | 0.81 | 0.83 | 0.74 |
| 08 Shikoku | 0.87 | 0.81 | 0.82 | 0.78 |
| 09 Kyushu | 0.78 | 0.73 | 0.75 | 0.71 |

## is the label the end of the hour?

point-days with a daily kt* of at least 0.7: minutes by which the centroid of ERA5's GHI comes after the centroid of the clear sky, for three readings of the label. The right reading is near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30.

| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |
|---|---:|---|---|---|
| 01 Hokkaido | 513 | -0.8 (-7.0 to +3.8) | +59.2 (+53.0 to +63.8) | +29.1 (+23.1 to +33.7) |
| 02 Tohoku | 3,058 | -0.3 (-6.5 to +5.4) | +59.7 (+53.5 to +65.4) | +29.7 (+23.4 to +35.3) |
| 03 Tokyo | 3,588 | -1.2 (-6.3 to +3.9) | +58.8 (+53.7 to +63.9) | +28.6 (+23.7 to +33.8) |
| 04 Chubu | 2,479 | -1.1 (-6.9 to +2.8) | +58.9 (+53.1 to +62.8) | +28.8 (+23.0 to +32.6) |
| 05 Hokuriku | 1,404 | -1.3 (-7.5 to +3.9) | +58.7 (+52.5 to +63.9) | +28.7 (+22.4 to +33.8) |
| 06 Kansai | 2,966 | -1.2 (-7.4 to +3.6) | +58.8 (+52.6 to +63.6) | +28.8 (+22.5 to +33.6) |
| 07 Chugoku | 2,371 | -0.7 (-6.0 to +3.2) | +59.3 (+54.0 to +63.2) | +29.4 (+24.1 to +33.3) |
| 08 Shikoku | 2,092 | -0.8 (-6.3 to +3.2) | +59.2 (+53.7 to +63.2) | +29.2 (+23.7 to +33.2) |
| 09 Kyushu | 3,034 | -0.3 (-6.1 to +4.7) | +59.7 (+53.9 to +64.7) | +29.8 (+23.9 to +34.8) |
| all | 21,505 | -0.9 (-6.6 to +3.9) | +59.1 (+53.4 to +63.9) | +29.1 (+23.4 to +33.9) |
