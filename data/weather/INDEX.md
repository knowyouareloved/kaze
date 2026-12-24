# weather: capacity-weighted index per area

_built by `python -m kaze.weather --index-report`; do not edit by hand. the rule and its limits: the docstring of `kaze/weather/index.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Capacity: 出典：再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成 (METI/ANRE certified facility data, processed by kaze).

## the rule

index(area, hour) = Σ w·x over the area's points, w = the operating certified solar output (kW) of the point's prefecture ÷ the area's total. One point per prefecture, so each prefecture's capacity sits on its prefectural office's grid cell. Solar under 20 kW (house rooftops) isn't in the source, so these are the weights of non-residential solar. An hour where a point is missing has no index (NaN), it isn't averaged over the rest.

## weights

not built yet: `data/capacity/prefecture.csv` isn't there. `fetch-capacity.yml` builds it on the 16th and 25th of each month (or by hand) and rebuilds this file in the same run. Until then `load_weights(fallback=True)` gives equal weights, labelled `basis = "equal"`.

46 points in 9 areas are waiting for their weights.
