# weather: the clear sky next to ERA5

_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA.

## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours

every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's grid cell) is at least 20 W/m². kt* above 1 isn't clipped: the Linke turbidity is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky is at least 200 W/m²; the largest values sit at sunrise and sunset, where both numbers are small.

| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|
| 01 Hokkaido | 1 | 21,640 | 2021-11-01 | 2026-11-30 | 0.78 | 0.98 | 6.0% | 0.54% | 0.00% | 1.57 (hokkaido, 2022-09-10 06:00, 34 / 22 W/m²) | 0 |
| 02 Tohoku | 7 | 149,580 | 2021-11-01 | 2026-11-30 | 0.73 | 0.99 | 8.0% | 0.95% | 0.00% | 1.70 (miyagi, 2025-09-02 06:00, 34 / 20 W/m²) | 0 |
| 03 Tokyo | 8 | 170,949 | 2021-11-01 | 2026-11-30 | 0.77 | 1.01 | 11.2% | 1.36% | 0.00% | 1.79 (gunma, 2024-05-29 19:00, 36 / 20 W/m²) | 0 |
| 04 Chubu | 5 | 107,461 | 2021-11-01 | 2026-11-30 | 0.81 | 1.03 | 16.3% | 2.33% | 0.00% | 1.89 (shizuoka, 2022-07-22 19:00, 38 / 20 W/m²) | 0 |
| 05 Hokuriku | 3 | 64,601 | 2021-11-01 | 2026-11-30 | 0.77 | 1.02 | 13.8% | 2.03% | 0.00% | 1.78 (toyama, 2023-08-11 06:00, 37 / 21 W/m²) | 0 |
| 06 Kansai | 6 | 130,316 | 2021-11-01 | 2026-11-30 | 0.80 | 1.01 | 12.4% | 2.08% | 0.00% | 1.73 (shiga, 2025-07-30 06:00, 35 / 20 W/m²) | 0 |
| 07 Chugoku | 5 | 108,203 | 2021-11-01 | 2026-11-30 | 0.78 | 1.01 | 11.7% | 1.66% | 0.00% | 1.70 (hiroshima, 2024-05-14 06:00, 35 / 21 W/m²) | 0 |
| 08 Shikoku | 4 | 86,800 | 2021-11-01 | 2026-11-30 | 0.82 | 1.02 | 14.3% | 1.96% | 0.00% | 1.74 (kagawa, 2024-08-12 19:00, 39 / 22 W/m²) | 0 |
| 09 Kyushu | 7 | 148,208 | 2021-11-01 | 2026-11-30 | 0.73 | 0.98 | 7.0% | 0.69% | 0.00% | 1.60 (oita, 2025-06-05 06:00, 38 / 24 W/m²) | 0 |

all areas: 987,758 daylight point-hours, median kt* 0.77, 11.2% above 1, 1.51% above 1.2; with the sun up (793,282 hours) 0.00% above 1.2 and the largest 1.17.

### median kt* by season

| area | DJF | MAM | JJA | SON |
|---|---:|---:|---:|---:|
| 01 Hokkaido | 0.84 | 0.83 | 0.70 | 0.76 |
| 02 Tohoku | 0.76 | 0.77 | 0.71 | 0.70 |
| 03 Tokyo | 0.88 | 0.75 | 0.73 | 0.73 |
| 04 Chubu | 0.86 | 0.81 | 0.78 | 0.79 |
| 05 Hokuriku | 0.73 | 0.81 | 0.79 | 0.74 |
| 06 Kansai | 0.80 | 0.79 | 0.79 | 0.80 |
| 07 Chugoku | 0.74 | 0.82 | 0.79 | 0.78 |
| 08 Shikoku | 0.86 | 0.81 | 0.79 | 0.81 |
| 09 Kyushu | 0.73 | 0.72 | 0.73 | 0.76 |

## is the label the end of the hour?

point-days with a daily kt* of at least 0.7: minutes by which the centroid of ERA5's GHI comes after the centroid of the clear sky, for three readings of the label. The right reading is near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30.

| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |
|---|---:|---|---|---|
| 01 Hokkaido | 1,158 | -1.0 (-6.2 to +3.7) | +59.0 (+53.8 to +63.7) | +29.1 (+23.8 to +33.7) |
| 02 Tohoku | 7,026 | -0.4 (-6.6 to +5.2) | +59.6 (+53.4 to +65.2) | +29.5 (+23.3 to +35.2) |
| 03 Tokyo | 8,758 | -1.0 (-6.0 to +3.6) | +59.0 (+54.0 to +63.6) | +28.8 (+23.9 to +33.5) |
| 04 Chubu | 5,886 | -1.0 (-6.7 to +3.0) | +59.0 (+53.3 to +63.0) | +28.9 (+23.3 to +32.9) |
| 05 Hokuriku | 3,243 | -1.2 (-7.2 to +3.6) | +58.8 (+52.8 to +63.6) | +28.7 (+22.9 to +33.6) |
| 06 Kansai | 7,017 | -1.0 (-7.2 to +3.7) | +59.0 (+52.8 to +63.7) | +28.9 (+22.7 to +33.8) |
| 07 Chugoku | 5,555 | -0.7 (-6.1 to +3.5) | +59.3 (+53.9 to +63.5) | +29.4 (+24.0 to +33.6) |
| 08 Shikoku | 4,826 | -0.9 (-6.2 to +3.2) | +59.1 (+53.8 to +63.2) | +29.1 (+23.9 to +33.3) |
| 09 Kyushu | 6,917 | -0.4 (-6.1 to +4.5) | +59.6 (+53.9 to +64.5) | +29.7 (+24.0 to +34.6) |
| all | 50,386 | -0.8 (-6.4 to +3.8) | +59.2 (+53.6 to +63.8) | +29.2 (+23.5 to +33.8) |
