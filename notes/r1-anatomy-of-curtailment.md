# the anatomy of curtailment

_research note r1 · **drafted by Claude for Hiro to review**, not written by him · grid data up to the end of november 2026_

## the questions

The ledger says how much solar and wind each area switched off. This note asks what kind of thing that is. When does it happen? Is it rising, or was 2026 just a bad year? Is it spread out, or piled onto a few days? And what is behind the two figures nobody could explain: Hokuriku's total for fiscal 2024, and Kyushu's solar at night?

Short answers:

- An area curtails when demand minus potential sun and wind gets small. That one quantity sorts Kyushu's days almost perfectly.
- Kyushu's rate over the same months went 3.8%, 5.5%, 9.1%. But 89% of the last jump was may alone, and three years are too few to call it a trend.
- Kyushu's night solar has two explanations left, and they can both be true: final files cut the evening off and provisional ones don't, or what counts as solar changed on 1 november. A prediction will tell.
- Hokuriku's gap is still unexplained, but it is now confined to four months, and three explanations are out.

## the data and one definition

Nine areas, every half hour from february, march or april 2024 to november 2026: 429,552 half hours, 8,949 area-days. Tohoku ends in october 2026, because its server is down. A day counts as curtailed when at least 20 MWh was switched off, the ledger's rule.

That rule was fitted to one Kyushu year. OCCTO has since published a second, fiscal 2025: 129 days, and the rule also gives 129. That is partly luck. It matches in 10 of the 12 months, one day too many in april and one too few in february, and no threshold gets both right.

The key quantity is **residual load**: demand minus everything solar and wind could have made, switched-off energy included, averaged over 10:00–14:00. It is what is left for all other plants to do.

## when does it happen?

![Kyushu's days: demand against potential solar and wind, with the boundary](figures/r1-boundary.svg)

A logistic regression on residual load alone puts Kyushu's boundary at 4.0 [3.8 to 4.2] GW: at that point a midday is as likely as not to be curtailed. (Brackets are 95% intervals throughout.) The line is fairly sharp. Going from a 10% to a 90% chance takes 2.1 [1.7 to 2.4] GW.

The same single number works everywhere. The score is the chance that a curtailed day has less residual load than an ordinary one; 0.5 would be a coin toss.

| area | curtailed days | boundary, GW | share of midday demand | score |
|---|---:|---:|---:|---:|
| Hokkaido | 73 | 0.6 [0.3 to 0.8] | 17% | 0.89 |
| Tohoku | 188 | 2.4 [2.1 to 2.6] | 24% | 0.97 |
| Tokyo | 23 | 9.7 [6.8 to 11.6] | 27% | 0.98 |
| Chubu | 59 | 3.4 [2.7 to 3.9] | 21% | 0.97 |
| Hokuriku | 52 | 1.4 [1.2 to 1.5] | 41% | 0.96 |
| Kansai | 189 | 10.6 [10.1 to 11.0] | 59% | 0.94 |
| Chugoku | 167 | 1.5 [1.2 to 1.6] | 21% | 0.96 |
| Shikoku | 212 | 0.8 [0.7 to 0.9] | 24% | 0.95 |
| Kyushu | 371 | 4.0 [3.8 to 4.2] | 37% | 0.98 |

**Nuclear takes up room, about one for one.** Kyushu's nuclear output moved between 2.1 and 4.2 GW. For each extra GW, the boundary sits 1.0 [0.8 to 1.4] GW higher. That is what you'd expect of plants that don't turn down for the sun. It doesn't hold everywhere: in Kansai and Chugoku the same estimate can't be told from zero, and in the other areas with nuclear it is too uncertain to say.

**The calendar works through demand.** Kyushu curtails on 47% of days off and 32% of working days. Once residual load and nuclear are the same, a day off adds nothing: the boundary is even slightly lower, by 0.3 GW.

**What was running while Kyushu switched sun off.** Weighted by the energy lost, demand was 8.6 GW against 7.8 GW of potential sun and wind. Nuclear made 3.6, hydro, geothermal and biomass 1.2, and thermal plants 1.6. Against that, 1.4 GW went into storage, 1.7 GW was exported, and 2.6 GW was switched off.

Was there room left? Only an upper bound is possible. If pumping had always run at the best rate Kyushu has shown, 33% of the lost energy would have fitted; for exports 50%, for both 68%. The true figures are lower, by an amount these files can't give: they don't say when a reservoir was full, a pump or a line was out, or a neighbour had no room.

One surprise: Tokyo, Kansai and Chubu were net *importers* during 100%, 99% and 80% of the energy they switched off. The files don't say why. Contracts and power plants that sit in another area are possible reasons, not checked here.

## is it rising?

![change in the curtailment rate per area over the same months](figures/r1-changes.svg)

Fiscal 2023 and 2026 are incomplete here, so only the same days are compared: 1 april to 30 november (Tohoku to 31 october). From FY2024 to FY2026 the rate rose clearly in four areas:

- Kyushu, 3.8% to 9.1%: up 5.3 [1.6 to 9.5] points
- Tohoku, 1.8% to 4.9%: up 3.0 [1.6 to 4.4] points
- Hokkaido, 0.1% to 1.6%: up 1.5 [0.7 to 2.4] points
- Tokyo, from nothing to 1.3%: up 1.3 [0.2 to 2.9] points

In the other five the interval includes zero. These intervals come from resampling blocks of 14 days, because sunny days come in runs. They say how sure we are about *these* three years.

A stricter test fits a line through every day, takes out the season, and corrects for having tested nine areas. Only two rises survive: Tohoku, 1.5 [0.8 to 2.2] points a year, and Hokkaido, 0.7 [0.2 to 1.2]. Kyushu's 2.3 [0.2 to 4.5] has p = 0.03 alone and 0.23 after the correction.

**What goes with the change.** Hold sun, wind, demand and nuclear fixed, and Tohoku's slope is −0.1 [−0.8 to 0.6] and Kyushu's 0.5 [−0.3 to 1.3]: both can be zero. For Kyushu, midday curtailment grew by 353 MW from FY2024 to FY2026. Of that, 333 [102 to 572] MW goes with more days that had little room left after nuclear, and 20 [−71 to 127] MW with more being switched off at the same room. A visible part of this is nuclear: in april and may it averaged 3.0 GW in 2024, 3.0 in 2025 and 4.1 in 2026. More panels don't stand out: potential sun and wind was 6.0 GW in 2025 and 5.8 in 2026. Hokkaido is the exception. Its slope stays at 0.7 [0.3 to 1.1], so something else changed there, and this note doesn't know what.

**Why this still isn't a trend.** Days within one spring share its weather, its outages and its reactors, so three years are really three observations. Treated that way, Kyushu's slope is 2.6 [−4.1 to 9.4] points a year, and no area's interval excludes zero.

![Kyushu's yearly curtailment rate since fiscal 2018](figures/r1-kyushu-years.svg)

The government's own yearly rates show the same thing. Kyushu was at 3.0% in FY2022, 8.3% in FY2023 and 4.8% in FY2024; our figure for FY2025 is 5.8%. In those eight years it rose 4 times and fell 3 times, typically by 2.8 points. FY2025 was still below FY2023. A record that starts in 2024 starts just after a peak, and can't show that.

## a few days, many areas

![share of the year's switched-off energy against the number of days](figures/r1-lorenz.svg)

In FY2025 half of Kyushu's lost energy fell on 24 days, half of Tohoku's on 16 and half of Kansai's on 7. The 10 biggest days held 25%, 37% and 72%. This matters for remedies: whatever is built to catch the big days stands idle most of the year.

Neighbours also curtail together. They share a season and a calendar, so the fair comparison is with days picked independently within the same month and kind of day. Of 36 pairs of areas, 11 share more days than that after correction, 1.4 to 1.7 times as many; 10 of the 11 are both on the western 60 Hz grid. When Kyushu was switching sun off, another western area was doing the same for 78% of the energy, and at least 3 of the other 5 for 50%. The neighbour who might take the surplus often has one too.

## puzzle: Kyushu's solar at night

![Kyushu's reported evening solar in november of three years](figures/r1-evenings.svg)

Kyushu's files are marked final or provisional. In all 32 final months, solar is exactly zero outside a fixed window (05:00–19:30 from march to september, 06:00–18:30 otherwise): 19,857 half hours without one exception. November 2026, provisional, breaks the pattern in 535 of 690.

The window looks like a cut, not like sunset. *Inside* it, output after dark was already growing in final files: a mean of 1 MW in november 2024, 11 MW in november 2025 and 50 MW in october 2026 (only 4 half hours are fully dark that month), and it stopped dead at 18:30. November 2026 starts at the same 50 MW and simply carries on, fading towards midnight. Kyushu's operator says its current month contains estimates and is overwritten around the end of the next one.

The rivals do badly. A slipped clock would move the whole solar day, which moved by 1 minute. Noise would go both ways, and 532 values are above zero against 3 below. A plug to close the balance, or wind booked as solar, would follow those columns; the correlations are 0.07 and −0.07.

So a missing cut-off step in provisional files fits everything in *Kyushu's* files. But Chubu weakens it. Since 1 november 2026, the same date, Chubu reports solar in the dark every night too: in 188 of 728 dark half hours that month, up to 30 MW. The copy of the month that Chubu packed on 2 december had none. The correction moved it, MW for MW, out of the "other" column. Chubu never marks a month final, so a missing cut can't explain that.

**So two explanations stand: the missing cut, and a change on 1 november in what is booked as solar.** What the evening power itself *is* stays open. Batteries at solar farms, charged by day and emptied in the evening, would fit the shape (85% of it comes before midnight) and the growth. Nothing in the files proves it.

The next final file separates them. If only the cut is missing, november's nights will be exactly zero again once the month is final. If solar was redefined, they will stay. `python -m kaze.analysis.nights` prints "pending" until then, and "confirmed" (the cut) or "refuted" after.

## puzzle: Hokuriku's fiscal 2024

Our ledger has 21.9 GWh, the government 16.5. The operator also published its own total for april to july 2024, which splits the year:

| | ours, GWh | published, GWh |
|---|---:|---:|
| april to july 2024 | 20.8 | 15.5 |
| august 2024 to march 2025 | 1.06 | 1.02 |

The whole gap, 5.3 GWh, is in the first four months. What that rules out:

- **kaze adding up wrongly.** Tohoku's operator published the same four months: 164.18 GWh, and ours is 164.18.
- **Another kind of curtailment on other days.** OCCTO counts only curtailment for the supply-demand balance, and has the same number of days in every month of both years: 22 and 5.
- **One constant factor.** Then august to march would be off too.

The operator does count in two ways, and in the other one an offline plant whose share was taken by another counts as stopped for eight hours. That could bring its figure to about 18.9 GWh, if april to july scales like the year. It would close most of the gap, not all, and leaves open why the later months agree.

Does the file overstate what was switched off? If so, adding it back should give more sun than the neighbours' weather suggests. Eight versions of that regression put Hokuriku at 0.86 to 1.04 MWh missing per MWh reported, where the published figure implies 0.74. The same regression gives 0.62 to 1.18 in four other areas, so the test is too blunt to decide.

**Still unexplained.** What is left is a revision of one source and not the other, or a different way of counting in those months. In 2025 the sign flips (0.09 GWh ours, 0.18 theirs), which also speaks against a fixed difference in scope. The operator could settle it with one answer.

## limits

- **Nothing here is causal.** Reactors, demand and curtailment moved together; nobody ran an experiment. "Goes with" is meant literally.
- **Potential output is partly the operators' estimate.** What a switched-off panel would have made can't be measured.
- **Weather is allowed for only through potential output.** That mixes sky and installed capacity. The ERA5 files in the repo start in march 2026 so far, and capacity per area comes later in the roadmap.
- **Midday means hide the hours,** and the boundary uses numbers known only afterwards. It is a description, not a forecast.
- **The daylight window was found by looking at the files** it is then checked on. The november prediction is its first real test.
- **november 2026 is provisional.**

---

Every number above is in [`r1-numbers.json`](r1-numbers.json) with the function that computes it, written by [`r1-numbers.py`](r1-numbers.py) from the committed files (half hours before 2026-12-01). `python -m kaze.notes notes/r1-anatomy-of-curtailment.md` fails if a number isn't in that file, and `python notes/r1-numbers.py --check` says if the data has moved since. Claims made in words are checked there too. The code is in `kaze/analysis/`.

**Sources.** Data: the grid operators' エリア需給実績 (credits in `data/grid/sources.json`); holidays from the Cabinet Office (CC BY). Published figures, each with its page and url in `data/grid/published_curtailment.json`: 資源エネルギー庁 2026-03-16 (yearly rates); OCCTO 2025-08-27 and 2026-11-11 (days, Kyushu and Hokuriku); the operators' reports to the 系統ワーキンググループ of 2024-09-18 and, for Hokuriku, 2025-12-24. Kyushu's notes on provisional months: <https://www.kyuden.co.jp/td_area_jukyu/jukyu.html>, read 2026-12-23. All were read through a text extraction, so check a figure against the PDF before quoting it.

**Where the methods come from.** Correlated days: Newey and West (1987), *Econometrica* 55, and Künsch (1989), *Annals of Statistics* 17. Testing nine areas at once: Holm (1979), *Scandinavian Journal of Statistics* 6. Splitting a change into "how often" and "how much": Kitagawa (1955), *Journal of the American Statistical Association* 50. These name the origin of each method. The papers themselves were not opened for this note.
