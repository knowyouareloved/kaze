# Certified solar capacity per grid area (FIT/FIP portal)

Rebuilt by `python -m kaze.capacity` (workflow `fetch-capacity.yml`). Do not edit by hand.

- release: **as of 2026-11-30** (the portal's 「時点」), downloaded 2026-12-25T09:02:44Z
- 47 prefecture files, 389,546 facilities of every kind, 87.9 MB of Excel (not committed; sizes and SHA-256 in `manifest.json`)
- addresses matched to a municipality: 389,544 (77,741 after skipping a county, 245 through a documented alias); **2 not matched** (kept in their prefecture, listed below)

## Solar per area

MW = sum of the facilities' kW ÷ 1000. *output* is the certified output (発電出力), *panels* the panels' total (太陽電池の合計出力). *in split prefectures* is how much of the operating output sits in a prefecture that more than one operator serves, so part of it may belong to a neighbouring area.

| area | operating facilities | operating output MW | operating panels MW | not reported: facilities | not reported: output MW | operating output in split prefectures |
|---|---:|---:|---:|---:|---:|---:|
| 01 Hokkaido | 8,053 | 2,057.4 | 2,862.0 | 105 | 149.2 | 0.0 MW (0%) |
| 02 Tohoku | 25,502 | 8,304.8 | 15,388.6 | 367 | 283.9 | 0.0 MW (0%) |
| 03 Tokyo | 109,610 | 13,875.5 | 29,515.1 | 908 | 300.0 | 0.0 MW (0%) |
| 04 Chubu | 69,765 | 8,203.1 | 17,420.3 | 668 | 333.6 | 5,337.6 MW (65%) |
| 05 Hokuriku | 4,928 | 1,030.1 | 1,269.4 | 28 | 25.3 | 199.3 MW (19%) |
| 06 Kansai | 35,000 | 5,079.9 | 7,109.5 | 222 | 147.1 | 2,354.8 MW (46%) |
| 07 Chugoku | 33,472 | 5,316.6 | 8,048.1 | 453 | 281.8 | 0.0 MW (0%) |
| 08 Shikoku | 21,853 | 2,506.1 | 3,776.9 | 205 | 35.4 | 0.0 MW (0%) |
| 09 Kyushu | 68,316 | 9,605.3 | 12,879.2 | 241 | 581.6 | 0.0 MW (0%) |
| 10 Okinawa | 3,500 | 216.7 | 250.3 | 13 | 1.0 | 0.0 MW (0%) |

## Other kinds (operating output, MW)

| area | wind_onshore | wind_offshore | hydro | biomass | geothermal | other |
|---|---:|---:|---:|---:|---:|---:|
| 01 Hokkaido | 1,344.8 | 100.0 | 245.2 | 630.3 | 8.8 | 88.0 |
| 02 Tohoku | 2,968.0 | 138.6 | 356.0 | 1,544.1 | 100.1 | 1,498.0 |
| 03 Tokyo | 163.9 | 2.4 | 341.0 | 1,507.5 | – | 2,522.0 |
| 04 Chubu | 452.2 | – | 556.2 | 1,679.1 | 2.5 | 5,170.0 |
| 05 Hokuriku | 168.6 | 7.5 | 113.1 | 1,590.1 | – | – |
| 06 Kansai | 216.8 | – | 24.8 | 885.5 | – | 602.5 |
| 07 Chugoku | 345.0 | – | 134.9 | 4,745.1 | 0.0 | 49.8 |
| 08 Shikoku | 283.7 | – | 28.8 | 593.1 | – | – |
| 09 Kyushu | 635.7 | 241.8 | 365.6 | 1,405.4 | 51.3 | 2,455.0 |
| 10 Okinawa | 16.5 | – | 1.8 | 68.4 | – | – |

Largest single facility per kind: biomass 1,000.0 MW, geothermal 46.2 MW, hydro 30.0 MW, other 4,100.0 MW, solar 400.0 MW, wind_offshore 684.0 MW, wind_onshore 193.1 MW. One row can be a whole plant, so the other kinds' totals say little about renewable output; kaze uses the solar rows.

## Addresses not matched to a municipality

| prefecture | address starts with | facilities |
|---|---|---:|
| 岐阜県 | 岐阜都市計画事業 | 1 |
| 愛知県 | 尾張北部都市計画 | 1 |

## Before using these numbers

- **Solar under 20 kW is not in the list** (the portal leaves it out), so rooftop solar on houses is missing. These are certified non-residential facilities, not all the solar there is.
- 'operating' means the operator reported a start of operation (運転開始報告年月). The portal warns that a lapsed certification can stay listed until the lapse is confirmed, and that paper applications may lag (see `sources.json`).
- 1,044 solar facilities list panels of more than 3× their output; they are kept as published.
- Each facility counts once, at its representative address (代表住所). A facility on lots in two municipalities is counted in the first.
- A prefecture goes to one grid area (the one that serves its prefectural office, as for the weather points). Shizuoka, Gifu, Mie, Fukui and Hyogo are served by more than one operator, so the last column is the part that may sit in the wrong area; TEPCO's service area also excludes remote islands, which stay in their prefecture.
- Only certified facilities under FIT/FIP: projects outside the scheme aren't here.

Source: 再生可能エネルギー電子申請サイト（https://www.fit-portal.go.jp/）の事業計画認定情報を加工して作成 (METI/ANRE, processed by kaze). Municipalities: 総務省「全国地方公共団体コード」を加工して作成.
