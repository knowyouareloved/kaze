# experiments

Every backtest run in kaze is one line in [`ledger.jsonl`](ledger.jsonl) (day 27): what was run and with which settings, the hash of the exact table it saw, the git commit and a hash of the source, the library versions, which area-days it was scored on, and its scores (MAE, nMAE, bias, RMSE overall, by area and by season, as `kaze.backtest.score()` defines them). Lines are only ever added, never edited or deleted: a run that turns out wrong stays, and the one that replaces it says why in `notes`. What each field means: [`kaze/experiments/ledger.py`](../kaze/experiments/ledger.py).

```
uv run kaze runs                                  # list the ledger
uv run kaze report                                # every run, one row each
uv run kaze report --batch <batch> --by area      # runs made together, nMAE per area
uv run kaze run physics-window                    # run a suite on the committed data and add it to the ledger
```

(`python -m kaze.experiments …` is the same without the installed script. `kaze run` needs the grid store built first, `python -m kaze.data`; the baselines suite took 6 minutes and physics-window 8 on a 2-cpu machine.)

`kaze report` only shows the settings that differ between the runs it compares, and says under the table whether they are like for like: `data` is the input table's hash, `eval` the hash of the area-days scored, `code` the commit (`*` = uncommitted changes). All runs of one suite are scored on the same area-days (the ones where every run and the actual have all 48 slots), so a batch is like for like by construction. Two runs from different batches may not be.

## what's in it so far (2 jan 2027)

The tables below are the output of `kaze report` on the committed ledger, pasted here by hand; the ledger is the source.

### baselines (day 26's setups, now recorded)

`kaze report --batch baselines-20270102T060147Z`

| id | name | model | settings.forecast_rows | settings.window_days | params.days | params.column | params.min_days | params.window_days | data | eval | code | slots | area-days | mae | nmae | bias | rmse |
|---|---|---|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|
| r20270102T060147Z-80e752 | persistence | Persistence | 441120 | 1 | – | – | – | – | 4310c43b | 7cba27bc | 1889092 | 415,920 | 8,665 | 545 | 43.54% | +0.23% | 1,379 |
| r20270102T060147Z-7a4470 | 7-day slot average | SlotMean | 441120 | 7 | 7 | – | – | – | 4310c43b | 7cba27bc | 1889092 | 415,920 | 8,665 | 460 | 36.78% | +0.41% | 1,106 |
| r20270102T060147Z-5bd7e4 | physics, k over 28 days | Physics | 417522 | 28 | – | phys_pu | 14 | 28 | 4310c43b | 7cba27bc | 1889092 | 415,920 | 8,665 | 254 | 20.29% | -0.93% | 614 |

metrics over every scored slot. every run is scored on the same area-days (equal `eval` hash): like for like. same input table. same code.

The same three numbers as [`data/baselines/BACKTEST.md`](../data/baselines/BACKTEST.md) (43.5%, 36.8%, 20.3% on 8,665 area-days), now with the data hash and commit next to them.

### how many days the physics scale k is fitted over

`kaze run physics-window`: the physics baseline with k = Σ actual ÷ Σ `phys_pu` over the complete days among the newest 14, 28 or 56 known days (at least half of them complete). A shorter window follows panel growth and snow sooner; a longer one is steadier.

`kaze report --batch physics-window-20270102T060743Z`

| id | name | model | params.min_days | params.window_days | settings.forecast_rows | settings.window_days | data | eval | code | slots | area-days | mae | nmae | bias | rmse |
|---|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|
| r20270102T060743Z-786fa1 | physics, k over 14 days | Physics | 7 | 14 | 420546 | 14 | 4310c43b | cad43e72 | 1889092 | 409,872 | 8,539 | 254 | 20.29% | -0.54% | 615 |
| r20270102T060743Z-c5a2b6 | physics, k over 28 days | Physics | 14 | 28 | 417522 | 28 | 4310c43b | cad43e72 | 1889092 | 409,872 | 8,539 | 254 | 20.26% | -0.85% | 614 |
| r20270102T060743Z-5f4996 | physics, k over 56 days | Physics | 28 | 56 | 411474 | 56 | 4310c43b | cad43e72 | 1889092 | 409,872 | 8,539 | 259 | 20.71% | -1.32% | 624 |

metrics over every scored slot. every run is scored on the same area-days (equal `eval` hash): like for like. same input table. same code.

`kaze report --batch physics-window-20270102T060743Z --by area`

| id | name | model | params.min_days | params.window_days | settings.forecast_rows | settings.window_days | data | eval | code | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | all nmae |
|---|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| r20270102T060743Z-786fa1 | physics, k over 14 days | Physics | 7 | 14 | 420546 | 14 | 4310c43b | cad43e72 | 1889092 | 26.04% | 23.89% | 20.82% | 18.49% | 24.73% | 20.52% | 18.88% | 18.68% | 18.14% | 20.29% |
| r20270102T060743Z-c5a2b6 | physics, k over 28 days | Physics | 14 | 28 | 417522 | 28 | 4310c43b | cad43e72 | 1889092 | 25.61% | 24.46% | 20.75% | 18.42% | 24.56% | 20.49% | 18.90% | 18.60% | 17.88% | 20.26% |
| r20270102T060743Z-5f4996 | physics, k over 56 days | Physics | 28 | 56 | 411474 | 56 | 4310c43b | cad43e72 | 1889092 | 25.45% | 25.16% | 21.02% | 18.94% | 25.37% | 21.14% | 19.51% | 19.07% | 18.26% | 20.71% |

nmae by area. every run is scored on the same area-days (equal `eval` hash): like for like. same input table. same code.

28 days (the default since day 20) and 14 days are level overall (20.26% against 20.29%); 56 days is worse (20.71%) in every area but Hokkaido, where it is the best of the three (25.4%). Tohoku is best with 14 days (23.9% against 24.5%); maybe because its newest known day is already 56 days old, so a long window reaches back even further; not checked yet. The bias gets more negative the longer the window (−0.54%, −0.85%, −1.32%), as it would if a longer window lags further behind growing capacity; also not checked yet. Nothing here is a reason to change the default, so it stays 28.

### why the `eval` hash matters

The same run (physics, k over 28 days) is in both batches, with two different scores:

`kaze report --name "k over 28"`

| id | name | model | data | eval | code | slots | area-days | mae | nmae | bias | rmse |
|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|
| r20270102T060147Z-5bd7e4 | physics, k over 28 days | Physics | 4310c43b | 7cba27bc | 1889092 | 415,920 | 8,665 | 254 | 20.29% | -0.93% | 614 |
| r20270102T060743Z-c5a2b6 | physics, k over 28 days | Physics | 4310c43b | cad43e72 | 1889092 | 409,872 | 8,539 | 254 | 20.26% | -0.85% | 614 |

metrics over every scored slot. **not like for like:** the runs are scored on different area-days (`eval` hash). same input table. same code.

Both are right. The physics-window batch starts on 2024-03-17 instead of 2024-03-03, 14 days × 9 areas = 126 fewer area-days, because the 56-day window needs 28 complete known days before its first forecast, and every run of a batch is scored on the rows all of them have. So a number is only comparable with another one that has the same `eval` hash.
