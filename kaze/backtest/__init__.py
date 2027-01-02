"""The backtest harness (roadmap day 25): rolling-origin evaluation, never a random split.

    from kaze.backtest import run, score
    res = run(features_table, MyModel, target="target_potential_mw")
    score(res.predictions, by="area")

How a fold is cut, what a model may see and how scores are defined:
`kaze/backtest/harness.py`. The toy series it's tested on, where the right
answer is known by hand: `tests/test_backtest.py`. The three baselines every
model has to beat (persistence, the 7-day slot average, physics) and their
report: `kaze/backtest/baselines.py`, `data/baselines/BACKTEST.md` (day 26).
"""
from kaze.backtest.harness import (ALL, BacktestError, LeakageError, Model, Result, leak_check, origins, run, score,
                                   target_columns)

__all__ = ["ALL", "BacktestError", "LeakageError", "Model", "Result", "leak_check", "origins", "run", "score",
           "target_columns"]
