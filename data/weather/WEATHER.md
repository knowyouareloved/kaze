# weather: observed (ERA5 via Open-Meteo)

_built by `python -m kaze.weather --report`; do not edit by hand. what the files are, the point list and the credit: `data/weather/sources.json`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information.

## coverage

as of 2027-01-02 (JST): 46 points, months 2016-04 → 2026-11 (128 months, the newest closed month after the 6-day delay).

- point-months on disk: **4,792 of 5,888** (81.4%), 4,792 passing the checks, 147.0 MB of raw JSON
- still to fetch: 1,096 point-months (about 3 more runs at 400 a run); due for their one re-check: 0
- each run asks for the newest missing months first, so 2024 onwards (where the 30-minute grid data is) fills before the older history.

| area | points | point-months | of | passing | first | last | raw |
|---|---:|---:|---:|---:|---|---|---:|
| 01 Hokkaido | 1 | 105 | 128 | 105 | 2018-03 | 2026-11 | 3.2 MB |
| 02 Tohoku | 7 | 735 | 896 | 735 | 2018-03 | 2026-11 | 22.6 MB |
| 03 Tokyo | 8 | 832 | 1,024 | 832 | 2018-04 | 2026-11 | 25.5 MB |
| 04 Chubu | 5 | 520 | 640 | 520 | 2018-04 | 2026-11 | 15.9 MB |
| 05 Hokuriku | 3 | 312 | 384 | 312 | 2018-04 | 2026-11 | 9.6 MB |
| 06 Kansai | 6 | 624 | 768 | 624 | 2018-04 | 2026-11 | 19.2 MB |
| 07 Chugoku | 5 | 520 | 640 | 520 | 2018-04 | 2026-11 | 16.0 MB |
| 08 Shikoku | 4 | 416 | 512 | 416 | 2018-04 | 2026-11 | 12.8 MB |
| 09 Kyushu | 7 | 728 | 896 | 728 | 2018-04 | 2026-11 | 22.4 MB |

## points

asked = the coordinates kaze sends (the prefectural office, approximate); cell = the ERA5 grid cell Open-Meteo answered with (latitude, longitude, elevation in m), read from the newest passing file.

| point | area | asked | cell | months on disk |
|---|---|---|---|---:|
| hokkaido (Sapporo) | 01 | 43.06, 141.35 | 43.000, 141.250, 26 m | 105 |
| aomori (Aomori) | 02 | 40.82, 140.74 | 40.750, 140.750, 6 m | 105 |
| iwate (Morioka) | 02 | 39.70, 141.15 | 39.750, 141.250, 135 m | 105 |
| miyagi (Sendai) | 02 | 38.27, 140.87 | 38.250, 140.750, 53 m | 105 |
| akita (Akita) | 02 | 39.72, 140.10 | 39.750, 140.250, 5 m | 105 |
| yamagata (Yamagata) | 02 | 38.24, 140.36 | 38.250, 140.250, 191 m | 105 |
| fukushima (Fukushima) | 02 | 37.75, 140.47 | 37.750, 140.500, 66 m | 105 |
| niigata (Niigata) | 02 | 37.90, 139.02 | 37.750, 139.000, 7 m | 105 |
| ibaraki (Mito) | 03 | 36.34, 140.45 | 36.250, 140.500, 31 m | 104 |
| tochigi (Utsunomiya) | 03 | 36.57, 139.88 | 36.500, 140.000, 129 m | 104 |
| gunma (Maebashi) | 03 | 36.39, 139.06 | 36.500, 139.000, 115 m | 104 |
| saitama (Saitama) | 03 | 35.86, 139.65 | 35.750, 139.750, 16 m | 104 |
| chiba (Chiba) | 03 | 35.61, 140.12 | 35.500, 140.000, 11 m | 104 |
| tokyo (Shinjuku) | 03 | 35.69, 139.69 | 35.750, 139.750, 43 m | 104 |
| kanagawa (Yokohama) | 03 | 35.45, 139.64 | 35.500, 139.750, 2 m | 104 |
| yamanashi (Kofu) | 03 | 35.66, 138.57 | 35.750, 138.500, 275 m | 104 |
| nagano (Nagano) | 04 | 36.65, 138.18 | 36.750, 138.250, 377 m | 104 |
| gifu (Gifu) | 04 | 35.39, 136.72 | 35.500, 136.750, 10 m | 104 |
| shizuoka (Shizuoka) | 04 | 34.98, 138.38 | 35.000, 138.500, 30 m | 104 |
| aichi (Nagoya) | 04 | 35.18, 136.91 | 35.250, 137.000, 21 m | 104 |
| mie (Tsu) | 04 | 34.73, 136.51 | 34.750, 136.500, 10 m | 104 |
| toyama (Toyama) | 05 | 36.70, 137.21 | 36.750, 137.250, 10 m | 104 |
| ishikawa (Kanazawa) | 05 | 36.59, 136.63 | 36.500, 136.750, 9 m | 104 |
| fukui (Fukui) | 05 | 36.07, 136.22 | 36.000, 136.250, 10 m | 104 |
| shiga (Otsu) | 06 | 35.00, 135.87 | 35.000, 135.750, 111 m | 104 |
| kyoto (Kyoto) | 06 | 35.02, 135.76 | 35.000, 135.750, 53 m | 104 |
| osaka (Osaka) | 06 | 34.69, 135.52 | 34.750, 135.500, 11 m | 104 |
| hyogo (Kobe) | 06 | 34.69, 135.18 | 34.750, 135.250, 39 m | 104 |
| nara (Nara) | 06 | 34.69, 135.83 | 34.750, 135.750, 82 m | 104 |
| wakayama (Wakayama) | 06 | 34.23, 135.17 | 34.250, 135.250, 11 m | 104 |
| tottori (Tottori) | 07 | 35.50, 134.24 | 35.500, 134.250, 7 m | 104 |
| shimane (Matsue) | 07 | 35.47, 133.05 | 35.500, 133.000, 4 m | 104 |
| okayama (Okayama) | 07 | 34.66, 133.93 | 34.750, 134.000, 9 m | 104 |
| hiroshima (Hiroshima) | 07 | 34.40, 132.46 | 34.500, 132.500, 7 m | 104 |
| yamaguchi (Yamaguchi) | 07 | 34.19, 131.47 | 34.250, 131.500, 146 m | 104 |
| tokushima (Tokushima) | 08 | 34.07, 134.56 | 34.000, 134.500, 3 m | 104 |
| kagawa (Takamatsu) | 08 | 34.34, 134.04 | 34.250, 134.000, 4 m | 104 |
| ehime (Matsuyama) | 08 | 33.84, 132.77 | 33.750, 132.750, 39 m | 104 |
| kochi (Kochi) | 08 | 33.56, 133.53 | 33.500, 133.500, 27 m | 104 |
| fukuoka (Fukuoka) | 09 | 33.61, 130.42 | 33.500, 130.500, 8 m | 104 |
| saga (Saga) | 09 | 33.25, 130.30 | 33.250, 130.250, 6 m | 104 |
| nagasaki (Nagasaki) | 09 | 32.75, 129.87 | 32.750, 130.000, 3 m | 104 |
| kumamoto (Kumamoto) | 09 | 32.79, 130.74 | 32.750, 130.750, 22 m | 104 |
| oita (Oita) | 09 | 33.24, 131.61 | 33.250, 131.500, 8 m | 104 |
| miyazaki (Miyazaki) | 09 | 31.91, 131.42 | 32.000, 131.250, 9 m | 104 |
| kagoshima (Kagoshima) | 09 | 31.56, 130.56 | 31.500, 130.500, 5 m | 104 |

## checks

every file on disk is checked by `kaze.weather.parse.check_month`: units as asked, JST offset, every hour of the month once, no nulls, values physically possible (radiation 0–1,412 W/m², cloud 0–100 %, temperature −50…50 °C); warnings for sunshine between 0:00 and 3:00 JST and diffuse above global.

all 4,792 files pass.
