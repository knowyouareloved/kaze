# weather: capacity-weighted index per area

_built by `python -m kaze.weather --index-report`; do not edit by hand. the rule and its limits: the docstring of `kaze/weather/index.py`._

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), model `era5`, processed by kaze. Generated using Copernicus Climate Change Service information. Capacity: 出典：再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成 (METI/ANRE certified facility data, processed by kaze).

## the rule

index(area, hour) = Σ w·x over the area's points, w = the operating certified solar output (kW) of the point's prefecture ÷ the area's total. One point per prefecture, so each prefecture's capacity sits on its prefectural office's grid cell. Solar under 20 kW (house rooftops) isn't in the source, so these are the weights of non-residential solar. An hour where a point is missing has no index (NaN), it isn't averaged over the rest.

## weights (FIT/FIP release as of 2026-11-30, operating solar, output kW)

| area | point | prefecture | capacity (MW) | weight | split prefecture |
|---|---|---|---:|---:|---|
| 01 Hokkaido | hokkaido | 北海道 | 2,057.4 | 100.0% |  |
| 02 Tohoku | fukushima | 福島県 | 3,302.6 | 39.8% |  |
| 02 Tohoku | miyagi | 宮城県 | 2,167.5 | 26.1% |  |
| 02 Tohoku | iwate | 岩手県 | 1,008.7 | 12.1% |  |
| 02 Tohoku | aomori | 青森県 | 896.9 | 10.8% |  |
| 02 Tohoku | niigata | 新潟県 | 384.3 | 4.6% |  |
| 02 Tohoku | yamagata | 山形県 | 273.3 | 3.3% |  |
| 02 Tohoku | akita | 秋田県 | 271.5 | 3.3% |  |
| 03 Tokyo | ibaraki | 茨城県 | 4,077.5 | 29.4% |  |
| 03 Tokyo | tochigi | 栃木県 | 2,788.8 | 20.1% |  |
| 03 Tokyo | chiba | 千葉県 | 2,730.9 | 19.7% |  |
| 03 Tokyo | gunma | 群馬県 | 2,321.0 | 16.7% |  |
| 03 Tokyo | saitama | 埼玉県 | 1,076.6 | 7.8% |  |
| 03 Tokyo | yamanashi | 山梨県 | 525.2 | 3.8% |  |
| 03 Tokyo | kanagawa | 神奈川県 | 272.3 | 2.0% |  |
| 03 Tokyo | tokyo | 東京都 | 83.2 | 0.6% |  |
| 04 Chubu | mie | 三重県 | 2,525.2 | 30.8% | yes |
| 04 Chubu | aichi | 愛知県 | 1,653.1 | 20.2% |  |
| 04 Chubu | shizuoka | 静岡県 | 1,627.2 | 19.8% | yes |
| 04 Chubu | nagano | 長野県 | 1,212.5 | 14.8% |  |
| 04 Chubu | gifu | 岐阜県 | 1,185.2 | 14.4% | yes |
| 05 Hokuriku | ishikawa | 石川県 | 575.5 | 55.9% |  |
| 05 Hokuriku | toyama | 富山県 | 255.3 | 24.8% |  |
| 05 Hokuriku | fukui | 福井県 | 199.3 | 19.3% | yes |
| 06 Kansai | hyogo | 兵庫県 | 2,354.8 | 46.4% | yes |
| 06 Kansai | shiga | 滋賀県 | 698.5 | 13.8% |  |
| 06 Kansai | wakayama | 和歌山県 | 676.0 | 13.3% |  |
| 06 Kansai | osaka | 大阪府 | 529.6 | 10.4% |  |
| 06 Kansai | nara | 奈良県 | 421.0 | 8.3% |  |
| 06 Kansai | kyoto | 京都府 | 400.0 | 7.9% |  |
| 07 Chugoku | okayama | 岡山県 | 1,973.2 | 37.1% |  |
| 07 Chugoku | hiroshima | 広島県 | 1,346.4 | 25.3% |  |
| 07 Chugoku | yamaguchi | 山口県 | 1,337.5 | 25.2% |  |
| 07 Chugoku | tottori | 鳥取県 | 354.1 | 6.7% |  |
| 07 Chugoku | shimane | 島根県 | 305.4 | 5.7% |  |
| 08 Shikoku | kagawa | 香川県 | 729.3 | 29.1% |  |
| 08 Shikoku | tokushima | 徳島県 | 697.3 | 27.8% |  |
| 08 Shikoku | ehime | 愛媛県 | 684.0 | 27.3% |  |
| 08 Shikoku | kochi | 高知県 | 395.4 | 15.8% |  |
| 09 Kyushu | kagoshima | 鹿児島県 | 2,229.6 | 23.2% |  |
| 09 Kyushu | fukuoka | 福岡県 | 1,791.2 | 18.6% |  |
| 09 Kyushu | kumamoto | 熊本県 | 1,556.9 | 16.2% |  |
| 09 Kyushu | miyazaki | 宮崎県 | 1,412.6 | 14.7% |  |
| 09 Kyushu | oita | 大分県 | 1,342.5 | 14.0% |  |
| 09 Kyushu | nagasaki | 長崎県 | 766.5 | 8.0% |  |
| 09 Kyushu | saga | 佐賀県 | 506.1 | 5.3% |  |

| area | points | largest weight | weight in split prefectures | equal weight would be |
|---|---:|---|---:|---:|
| 01 Hokkaido | 1 | hokkaido 100.0% | 0.0% | 100.0% |
| 02 Tohoku | 7 | fukushima 39.8% | 0.0% | 14.3% |
| 03 Tokyo | 8 | ibaraki 29.4% | 0.0% | 12.5% |
| 04 Chubu | 5 | mie 30.8% | 65.1% | 20.0% |
| 05 Hokuriku | 3 | ishikawa 55.9% | 19.3% | 33.3% |
| 06 Kansai | 6 | hyogo 46.4% | 46.4% | 16.7% |
| 07 Chugoku | 5 | okayama 37.1% | 0.0% | 20.0% |
| 08 Shikoku | 4 | kagawa 29.1% | 0.0% | 25.0% |
| 09 Kyushu | 7 | kagoshima 23.2% | 0.0% | 14.3% |

## capacity-weighted vs plain mean (GHI, daylight hours on disk)

hours where every point of the area has a value and the plain mean is above 0 W/m².

| area | hours | from | to | plain mean | weighted mean | mean abs diff | max abs diff |
|---|---:|---|---|---:|---:|---:|---:|
| 01 Hokkaido | 17,208 | 2023-04-01 | 2026-11-30 | 304.1 | 304.1 | 0.0 | 0.0 |
| 02 Tohoku | 17,458 | 2023-04-01 | 2026-11-30 | 294.4 | 295.4 | 23.1 | 198.3 |
| 03 Tokyo | 17,474 | 2023-04-01 | 2026-11-30 | 307.4 | 308.3 | 11.0 | 115.9 |
| 04 Chubu | 17,403 | 2023-04-01 | 2026-11-30 | 321.8 | 324.0 | 6.4 | 69.1 |
| 05 Hokuriku | 16,884 | 2023-05-01 | 2026-11-30 | 318.1 | 318.0 | 4.8 | 62.5 |
| 06 Kansai | 16,766 | 2023-05-01 | 2026-11-30 | 325.1 | 326.6 | 7.4 | 80.6 |
| 07 Chugoku | 17,009 | 2023-05-01 | 2026-11-30 | 319.3 | 323.5 | 12.8 | 209.8 |
| 08 Shikoku | 16,886 | 2023-05-01 | 2026-11-30 | 329.7 | 329.0 | 3.4 | 37.9 |
| 09 Kyushu | 17,083 | 2023-05-01 | 2026-11-30 | 308.4 | 308.6 | 7.2 | 74.9 |

(W/m². Hokkaido has one point, so the two are the same there.)
