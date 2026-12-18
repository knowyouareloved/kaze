# when japan throws away sunshine

_week note 01 · kaze days 01–12 · grid data up to the end of november 2026_

On 17 may 2026, a sunday, Kyushu switched off more solar power than it used. Its solar farms delivered 35.9 GWh that day and were told to hold back another 44.6 GWh. The worst half hour started at 10:30: demand in the whole area was 7,956 MW, solar delivered 3,273 MW, and 5,818 MW of solar was switched off. In the same half hour the nuclear plants ran at 4,150 MW, pumped hydro was soaking up 858 MW to store for later, and 1,216 MW left Kyushu over the interconnector.

This is 出力制御, output curtailment. When the power on offer would be more than the area can use, store or send away, the grid operator orders solar and wind farms to stop. A day where more solar is thrown away than delivered is rare: it has happened on 6 days in the files so far, 5 of them in Kyushu and one in Hokuriku (2 may 2026).

## the data

Each of japan's ten grid operators publishes an area supply and demand file (エリア需給実績): demand, generation by fuel and curtailed solar and wind, every half hour. kaze fetches nine of them daily in GitHub Actions and commits them as downloaded. Okinawa's server refuses (on 18 december Tokyo's and Kansai's did too, for the first time), and Chubu only counts from november 2026 until its yearly archives are read (day 14). The formats disagree on slot times, interconnector signs and encodings; one parser hides that, and a data contract of 24 rules checks every table before anything reads it. When measured on 13 december, the store held 270 monthly files and 387,022 half hours.

## how much, and where

In fiscal 2024 (april 2024 to march 2025) the 8 areas with a full year of files switched off 1,498 GWh of solar, 1.91% of what their panels could have delivered. In fiscal 2025 it was 1,850 GWh, or 2.24%. Kyushu alone is about half of it: 48.6% of the total in fiscal 2024 and 51.2% in fiscal 2025.

And Kyushu is going the wrong way. It switched off 4.87% of its potential solar in fiscal 2024, 5.94% in fiscal 2025, and 9.52% from april to november 2026. May 2026 was the extreme: 30.1% of everything Kyushu's panels could have produced that month was thrown away.

Curtailment is a midday problem and a spring problem. 71% of the solar Kyushu has switched off was in the four hours from 10:00 to 14:00. And in three augusts, Kyushu didn't curtail any solar at all.

## the calendar decides who goes next

Tokyo's files start in february 2024, and Tokyo didn't curtail any solar until 1 march 2026. Since then it has done it on 23 days (days with at least 20 MWh), and every one of them was a weekend or a public holiday. On working days it hasn't switched off any solar. On the days it does curtail, it curtails a lot: the biggest half hour of curtailment in any area so far is Tokyo's, 6,243 MW at 10:30 on 5 may 2026, children's day.

Kyushu is past that stage: in spring it curtails on 63% of working days, not much less than the 76% of days off.

## can i trust these numbers?

I checked the ledger against the government's fiscal 2024 table. The curtailment rate agrees for Hokkaido, Tohoku, Tokyo, Chugoku and Kyushu (4.76% for solar and wind, published as 4.8%). Kansai and Shikoku agree only when added together, probably because of where southern Awaji is counted (not proven). Hokuriku differs, and I can't explain it yet. OCCTO counts 128 curtailment days for Kyushu in fiscal 2024. Counting every day with any curtailment gives 148; leaving out days under 20 MWh gives 128, matching month by month.

Two warnings. The current month is provisional and some operators keep correcting it, so a forecast may only use what was known when it was made, and a day counts as truth two days later. And since 1 november 2026 Kyushu's files show a little solar at night: up to 17 december, it isn't zero on 495 of 744 half hours between 20:00 and 04:00, at most 74 MW. The cause is unknown; it's kept as published.

## what's next

The numbers are on a page now, hiroyukisen.com/kaze, refreshed after every fetch. Next comes the history back to 2016, then the weather that was forecast at the time and a physics model of the panels. Counting what was thrown away is the easy part. The real question is whether it can be seen coming a day ahead.

---

Every number above is in [`01-numbers.json`](01-numbers.json) with what it is and where it comes from, written by [`01-numbers.py`](01-numbers.py) from the committed files in `data/` (half hours before 2026-12-01, plus figures quoted from `data/STORE.md`, `data/CALENDAR.md`, `data/grid/CURTAILMENT.md` and `data/grid/FORMAT.md`). The claims made in words, like "every one of them was a weekend or a public holiday", are checked there too. `python -m kaze.notes notes/01-when-japan-throws-away-sunshine.md` fails if a number in the note isn't in that file, and `python notes/01-numbers.py --check` says if the data has moved since.

The 18 december download errors are in the log of the fetch run, <https://github.com/knowyouareloved/kaze/actions/runs/50202071101> (HTTP 403 for every Tokyo and Kansai file).

Data: the ten grid operators' エリア需給実績 (credits in `data/grid/sources.json`); holidays from the Cabinet Office (CC BY); the comparison figures from 資源エネルギー庁 (2026-03-16) and OCCTO (2025-08-27), cited in `data/grid/CURTAILMENT.md`.
