# weather: the clear sky next to ERA5

_built by `python -m kaze.physics --report`; do not edit by hand. the method and its limits: the docstrings of `kaze/physics/clearsky.py` and `kaze/physics/report.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Clear sky: pvlib (BSD-3-Clause), Ineichen–Perez model with pvlib's Linke turbidity climatology, sun position by NREL SPA.

## clear-sky index kt* = GHI ÷ clear-sky GHI, daylight hours

every point-hour on disk whose clear-sky GHI (mean over the hour ending at the label, at the point's grid cell) is at least 20 W/m². kt* above 1 isn't clipped: the Linke turbidity is a monthly climatology, not the haze of that day. '> 1.2, sun up' counts only hours whose clear sky is at least 200 W/m²; the largest values sit at sunrise and sunset, where both numbers are small.

| area | points | daylight hours | from | to | median | 90th pct | > 1 | > 1.2 | > 1.2, sun up | largest (point, hour ending, GHI / clear sky) | GHI > top of atmosphere |
|---|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|
| 01 Hokkaido | 1 | 18,897 | 2022-07-01 | 2026-11-30 | 0.77 | 0.98 | 5.9% | 0.59% | 0.00% | 1.57 (hokkaido, 2022-09-10 06:00, 34 / 22 W/m²) | 0 |
| 02 Tohoku | 7 | 130,634 | 2022-07-01 | 2026-11-30 | 0.73 | 0.99 | 8.1% | 1.02% | 0.00% | 1.70 (miyagi, 2025-09-02 06:00, 34 / 20 W/m²) | 0 |
| 03 Tokyo | 8 | 145,876 | 2022-08-01 | 2026-11-30 | 0.77 | 1.01 | 11.3% | 1.44% | 0.00% | 1.79 (gunma, 2024-05-29 19:00, 36 / 20 W/m²) | 0 |
| 04 Chubu | 5 | 91,634 | 2022-08-01 | 2026-11-30 | 0.81 | 1.03 | 16.3% | 2.40% | 0.00% | 1.87 (shizuoka, 2022-09-16 18:00, 39 / 21 W/m²) | 0 |
| 05 Hokuriku | 3 | 55,091 | 2022-08-01 | 2026-11-30 | 0.77 | 1.02 | 13.9% | 2.08% | 0.00% | 1.78 (toyama, 2023-08-11 06:00, 37 / 21 W/m²) | 0 |
| 06 Kansai | 6 | 111,057 | 2022-08-01 | 2026-11-30 | 0.80 | 1.01 | 12.6% | 2.16% | 0.00% | 1.73 (shiga, 2025-07-30 06:00, 35 / 20 W/m²) | 0 |
| 07 Chugoku | 5 | 92,263 | 2022-08-01 | 2026-11-30 | 0.78 | 1.01 | 11.7% | 1.69% | 0.00% | 1.70 (hiroshima, 2024-05-14 06:00, 35 / 21 W/m²) | 0 |
| 08 Shikoku | 4 | 73,997 | 2022-08-01 | 2026-11-30 | 0.82 | 1.02 | 14.4% | 2.02% | 0.00% | 1.74 (kagawa, 2024-08-12 19:00, 39 / 22 W/m²) | 0 |
| 09 Kyushu | 7 | 128,043 | 2022-08-01 | 2026-11-30 | 0.74 | 0.98 | 6.9% | 0.73% | 0.00% | 1.60 (oita, 2025-06-05 06:00, 38 / 24 W/m²) | 0 |

all areas: 847,492 daylight point-hours, median kt* 0.77, 11.2% above 1, 1.57% above 1.2; with the sun up (680,821 hours) 0.00% above 1.2 and the largest 1.17.

### median kt* by season

| area | DJF | MAM | JJA | SON |
|---|---:|---:|---:|---:|
| 01 Hokkaido | 0.83 | 0.82 | 0.70 | 0.76 |
| 02 Tohoku | 0.76 | 0.76 | 0.71 | 0.70 |
| 03 Tokyo | 0.88 | 0.75 | 0.74 | 0.72 |
| 04 Chubu | 0.86 | 0.81 | 0.78 | 0.78 |
| 05 Hokuriku | 0.73 | 0.80 | 0.79 | 0.74 |
| 06 Kansai | 0.80 | 0.79 | 0.80 | 0.80 |
| 07 Chugoku | 0.73 | 0.82 | 0.80 | 0.77 |
| 08 Shikoku | 0.85 | 0.81 | 0.80 | 0.81 |
| 09 Kyushu | 0.74 | 0.73 | 0.73 | 0.76 |

## is the label the end of the hour?

point-days with a daily kt* of at least 0.7: minutes by which the centroid of ERA5's GHI comes after the centroid of the clear sky, for three readings of the label. The right reading is near 0; if the label is the end of the hour, 'hour starting' comes out near +60 and 'instant' near +30.

| area | point-days | hour ending at label (median, IQR) | hour starting at label | instant at label |
|---|---:|---|---|---|
| 01 Hokkaido | 986 | -1.1 (-6.6 to +3.8) | +58.9 (+53.4 to +63.8) | +29.0 (+23.2 to +33.9) |
| 02 Tohoku | 5,999 | -0.4 (-6.7 to +5.2) | +59.6 (+53.3 to +65.2) | +29.6 (+23.2 to +35.3) |
| 03 Tokyo | 7,357 | -1.0 (-6.1 to +3.6) | +59.0 (+53.9 to +63.6) | +28.8 (+23.9 to +33.5) |
| 04 Chubu | 4,967 | -1.0 (-6.8 to +2.9) | +59.0 (+53.2 to +62.9) | +28.8 (+23.1 to +32.8) |
| 05 Hokuriku | 2,757 | -1.4 (-7.2 to +3.3) | +58.6 (+52.8 to +63.3) | +28.5 (+22.8 to +33.3) |
| 06 Kansai | 5,932 | -1.0 (-7.1 to +3.7) | +59.0 (+52.9 to +63.7) | +29.0 (+22.9 to +33.7) |
| 07 Chugoku | 4,711 | -0.7 (-6.2 to +3.2) | +59.3 (+53.8 to +63.2) | +29.3 (+23.9 to +33.3) |
| 08 Shikoku | 4,095 | -0.9 (-6.2 to +3.2) | +59.1 (+53.8 to +63.2) | +29.1 (+23.9 to +33.2) |
| 09 Kyushu | 6,095 | -0.4 (-6.2 to +4.3) | +59.6 (+53.8 to +64.3) | +29.7 (+23.8 to +34.4) |
| all | 42,899 | -0.8 (-6.5 to +3.8) | +59.2 (+53.5 to +63.8) | +29.1 (+23.5 to +33.8) |
