# weather: observed (ERA5 via Open-Meteo)

_built by `python -m kaze.weather --report`; do not edit by hand. what the files are, the point list and the credit: `data/weather/sources.json`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information.

## coverage

as of 2026-12-21 (JST): 46 points, months 2016-04 → 2026-11 (128 months, the newest closed month after the 6-day delay).

- point-months on disk: **0 of 5,888** (0.0%), 0 passing the checks, 0.0 MB of raw JSON
- still to fetch: 5,888 point-months (about 15 more runs at 400 a run); due for their one re-check: 0
- each run asks for the newest missing months first, so 2024 onwards (where the 30-minute grid data is) fills before the older history.

| area | points | point-months | of | passing | first | last | raw |
|---|---:|---:|---:|---:|---|---|---:|
| 01 Hokkaido | 1 | 0 | 128 | 0 |  |  | 0.0 MB |
| 02 Tohoku | 7 | 0 | 896 | 0 |  |  | 0.0 MB |
| 03 Tokyo | 8 | 0 | 1,024 | 0 |  |  | 0.0 MB |
| 04 Chubu | 5 | 0 | 640 | 0 |  |  | 0.0 MB |
| 05 Hokuriku | 3 | 0 | 384 | 0 |  |  | 0.0 MB |
| 06 Kansai | 6 | 0 | 768 | 0 |  |  | 0.0 MB |
| 07 Chugoku | 5 | 0 | 640 | 0 |  |  | 0.0 MB |
| 08 Shikoku | 4 | 0 | 512 | 0 |  |  | 0.0 MB |
| 09 Kyushu | 7 | 0 | 896 | 0 |  |  | 0.0 MB |

## points

asked = the coordinates kaze sends (the prefectural office, approximate); cell = the ERA5 grid cell Open-Meteo answered with (latitude, longitude, elevation in m), read from the newest passing file.

| point | area | asked | cell | months on disk |
|---|---|---|---|---:|
| hokkaido (Sapporo) | 01 | 43.06, 141.35 | not fetched yet | 0 |
| aomori (Aomori) | 02 | 40.82, 140.74 | not fetched yet | 0 |
| iwate (Morioka) | 02 | 39.70, 141.15 | not fetched yet | 0 |
| miyagi (Sendai) | 02 | 38.27, 140.87 | not fetched yet | 0 |
| akita (Akita) | 02 | 39.72, 140.10 | not fetched yet | 0 |
| yamagata (Yamagata) | 02 | 38.24, 140.36 | not fetched yet | 0 |
| fukushima (Fukushima) | 02 | 37.75, 140.47 | not fetched yet | 0 |
| niigata (Niigata) | 02 | 37.90, 139.02 | not fetched yet | 0 |
| ibaraki (Mito) | 03 | 36.34, 140.45 | not fetched yet | 0 |
| tochigi (Utsunomiya) | 03 | 36.57, 139.88 | not fetched yet | 0 |
| gunma (Maebashi) | 03 | 36.39, 139.06 | not fetched yet | 0 |
| saitama (Saitama) | 03 | 35.86, 139.65 | not fetched yet | 0 |
| chiba (Chiba) | 03 | 35.61, 140.12 | not fetched yet | 0 |
| tokyo (Shinjuku) | 03 | 35.69, 139.69 | not fetched yet | 0 |
| kanagawa (Yokohama) | 03 | 35.45, 139.64 | not fetched yet | 0 |
| yamanashi (Kofu) | 03 | 35.66, 138.57 | not fetched yet | 0 |
| nagano (Nagano) | 04 | 36.65, 138.18 | not fetched yet | 0 |
| gifu (Gifu) | 04 | 35.39, 136.72 | not fetched yet | 0 |
| shizuoka (Shizuoka) | 04 | 34.98, 138.38 | not fetched yet | 0 |
| aichi (Nagoya) | 04 | 35.18, 136.91 | not fetched yet | 0 |
| mie (Tsu) | 04 | 34.73, 136.51 | not fetched yet | 0 |
| toyama (Toyama) | 05 | 36.70, 137.21 | not fetched yet | 0 |
| ishikawa (Kanazawa) | 05 | 36.59, 136.63 | not fetched yet | 0 |
| fukui (Fukui) | 05 | 36.07, 136.22 | not fetched yet | 0 |
| shiga (Otsu) | 06 | 35.00, 135.87 | not fetched yet | 0 |
| kyoto (Kyoto) | 06 | 35.02, 135.76 | not fetched yet | 0 |
| osaka (Osaka) | 06 | 34.69, 135.52 | not fetched yet | 0 |
| hyogo (Kobe) | 06 | 34.69, 135.18 | not fetched yet | 0 |
| nara (Nara) | 06 | 34.69, 135.83 | not fetched yet | 0 |
| wakayama (Wakayama) | 06 | 34.23, 135.17 | not fetched yet | 0 |
| tottori (Tottori) | 07 | 35.50, 134.24 | not fetched yet | 0 |
| shimane (Matsue) | 07 | 35.47, 133.05 | not fetched yet | 0 |
| okayama (Okayama) | 07 | 34.66, 133.93 | not fetched yet | 0 |
| hiroshima (Hiroshima) | 07 | 34.40, 132.46 | not fetched yet | 0 |
| yamaguchi (Yamaguchi) | 07 | 34.19, 131.47 | not fetched yet | 0 |
| tokushima (Tokushima) | 08 | 34.07, 134.56 | not fetched yet | 0 |
| kagawa (Takamatsu) | 08 | 34.34, 134.04 | not fetched yet | 0 |
| ehime (Matsuyama) | 08 | 33.84, 132.77 | not fetched yet | 0 |
| kochi (Kochi) | 08 | 33.56, 133.53 | not fetched yet | 0 |
| fukuoka (Fukuoka) | 09 | 33.61, 130.42 | not fetched yet | 0 |
| saga (Saga) | 09 | 33.25, 130.30 | not fetched yet | 0 |
| nagasaki (Nagasaki) | 09 | 32.75, 129.87 | not fetched yet | 0 |
| kumamoto (Kumamoto) | 09 | 32.79, 130.74 | not fetched yet | 0 |
| oita (Oita) | 09 | 33.24, 131.61 | not fetched yet | 0 |
| miyazaki (Miyazaki) | 09 | 31.91, 131.42 | not fetched yet | 0 |
| kagoshima (Kagoshima) | 09 | 31.56, 130.56 | not fetched yet | 0 |

## checks

every file on disk is checked by `kaze.weather.parse.check_month`: units as asked, JST offset, every hour of the month once, no nulls, values physically possible (radiation 0–1,412 W/m², cloud 0–100 %, temperature −50…50 °C); warnings for sunshine between 0:00 and 3:00 JST and diffuse above global.

no files yet: the first run of `fetch-weather.yml` on main fetches them.
