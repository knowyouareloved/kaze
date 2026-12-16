# Calendar

Built by `python -m kaze.calendar --report` from `data/calendar/` and the grid store. Sources and licences: [`data/calendar/sources.json`](calendar/sources.json).

The holiday list covers 1955-01-01 to 2027-12-31. Asking for a later date is an error, not "no holidays".

## What each kind of day does to demand

Each day's mean demand ÷ the median of the ordinary working days within 21 days of it. The table shows the median ratio, with the number of days in brackets. 0.80 = 20% less demand than an ordinary working day around the same time. Weather isn't taken out, and some kinds have only a few days, so read the size, not the second decimal.

| area | saturday | sunday | weekday holiday | new year | golden week, working day | bridge day | obon weekday |
|---|---|---|---|---|---|---|---|
| 01 Hokkaido | 0.93 (140) | 0.89 (140) | 0.92 (39) | 0.88 (12) | 0.97 (8) | 0.98 (8) | 0.96 (9) |
| 02 Tohoku | 0.89 (143) | 0.85 (142) | 0.90 (40) | 0.82 (12) | 0.91 (8) | 0.91 (7) | 0.85 (9) |
| 03 Tokyo | 0.89 (149) | 0.86 (149) | 0.89 (42) | 0.78 (12) | 0.92 (8) | 0.89 (8) | 0.80 (9) |
| 04 Chubu | 0.81 (6) | 0.77 (7) | 0.96 (2) | – | – | 0.96 (1) | – |
| 05 Hokuriku | 0.86 (140) | 0.79 (140) | 0.84 (39) | 0.74 (12) | 0.88 (8) | 0.87 (8) | 0.72 (9) |
| 06 Kansai | 0.88 (140) | 0.84 (140) | 0.87 (39) | 0.76 (12) | 0.90 (8) | 0.89 (8) | 0.80 (9) |
| 07 Chugoku | 0.89 (140) | 0.85 (140) | 0.90 (39) | 0.77 (12) | 0.87 (8) | 0.91 (8) | 0.81 (9) |
| 08 Shikoku | 0.89 (145) | 0.84 (145) | 0.87 (40) | 0.79 (12) | 0.92 (8) | 0.91 (8) | 0.84 (9) |
| 09 Kyushu | 0.92 (145) | 0.87 (145) | 0.90 (40) | 0.84 (12) | 0.93 (8) | 0.91 (8) | 0.85 (9) |

Days used: 01 Hokkaido 2024-04-01 to 2026-12-13 (987 days); 02 Tohoku 2024-02-01 to 2026-10-31 (1004 days); 03 Tokyo 2024-02-01 to 2026-12-15 (1049 days); 04 Chubu 2026-11-01 to 2026-12-15 (45 days); 05 Hokuriku 2024-04-01 to 2026-12-15 (989 days); 06 Kansai 2024-04-01 to 2026-12-15 (989 days); 07 Chugoku 2024-04-01 to 2026-12-15 (989 days); 08 Shikoku 2024-03-01 to 2026-12-15 (1020 days); 09 Kyushu 2024-03-01 to 2026-12-15 (1020 days).

## Curtailment in spring, working days vs days off

Days in march, april and may with at least 20 MWh of solar curtailed, ÷ all days of that kind (the threshold is day 07's, where it matched OCCTO's count for Kyushu).

| area | working days | days off |
|---|---|---|
| 01 Hokkaido | 9% (15 of 163) | 35% (29 of 82) |
| 02 Tohoku | 36% (66 of 183) | 66% (61 of 93) |
| 03 Tokyo | 0% (0 of 183) | 22% (20 of 93) |
| 05 Hokuriku | 4% (7 of 163) | 41% (34 of 82) |
| 06 Kansai | 44% (72 of 163) | 74% (61 of 82) |
| 07 Chugoku | 31% (51 of 163) | 61% (50 of 82) |
| 08 Shikoku | 45% (83 of 183) | 68% (63 of 93) |
| 09 Kyushu | 63% (116 of 183) | 76% (71 of 93) |

No spring in the store yet: 04 Chubu.

## School breaks

One documented place stands in for each area. Every municipality sets its own dates, so this is a proxy. Today's dates are applied to every year, except march to august 2020 (covid), which is missing.

| area | place | summer | winter | spring |
|---|---|---|---|---|
| 01 Hokkaido | [Sapporo](https://www.city.sapporo.jp/ncms/reiki/d1w_reiki_nonframe/H332920100006/H332920100006_j.html) | not fixed | not fixed | 03-26 to 04-07 |
| 02 Tohoku | [Sendai](https://www.city.sendai.jp/kyoikukate/kurashi/manabu/kyoiku/inkai/kanren/kyugyobi.html) | 07-21 to 08-24 | 12-24 to 01-07 | 03-25 to 04-07 |
| 03 Tokyo | [Yokohama](https://cgi.city.yokohama.lg.jp/somu/reiki/reiki_honbun/g202RG00001153.html) | 07-21 to 08-26 | 12-26 to 01-06 | 03-26 to 04-06 |
| 04 Chubu | [Nagoya](https://www.city.nagoya.jp/kodomo/schools/1027693/1016802/1016803/1016804.html) | 07-21 to 08-31 | 12-24 to 01-06 | 03-25 to 04-05 |
| 05 Hokuriku | [Kanazawa](https://www4.city.kanazawa.lg.jp/soshikikarasagasu/gakkoshidoka/yokuarushitsumon/3151.html) | 07-21 to 08-31 | 12-26 to 01-06 | 03-25 to 04-06 |
| 06 Kansai | [Osaka prefecture](https://www.pref.osaka.lg.jp/houbun/reiki/reiki_honbun/k201RG00001835.html) | 07-21 to 08-31 | 12-25 to 01-07 | 03-25 to 04-07 |
| 07 Chugoku | [Hiroshima](https://www.city.hiroshima.lg.jp/kikaku/houki/reiki_int/reiki_honbun/r500RG00000673.html) | 07-21 to 08-31 | 12-24 to 01-06 | 03-26 to 04-05 |
| 08 Shikoku | [Masaki (Ehime)](https://www.town.masaki.ehime.jp/reiki_int/reiki_honbun/o242RG00000438.html) | 07-21 to 08-31 | 12-26 to 01-07 | 03-26 to 04-07 |
| 09 Kyushu | [Fukuoka](https://www.city.fukuoka.lg.jp/d1w_reiki/reiki_honbun/q003RG00001078.html) | 07-22 to 08-26 | 12-24 to 01-06 | 03-25 to 04-06 |
| 10 Okinawa | nothing documented yet | – | – | – |
