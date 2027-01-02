"""The experiment ledger (roadmap day 27): every backtest run, with its settings, the hash of the data
it saw, the code version and its scores, as one line in `experiments/ledger.jsonl`.

    from kaze.experiments import ledger, suites
    lines, _ = suites.run_suite(table, "physics-window")   # run, score, write down
    print(ledger.render(ledger.compare(ledger.read())))     # = `kaze report`

What a line holds and why it is append-only: `kaze/experiments/ledger.py`.
The named sets of runs (`kaze run <suite>`): `kaze/experiments/suites.py`.
The command line: `kaze/cli.py`.
"""
from kaze.experiments.ledger import LEDGER, LedgerError, compare, read, record, render, select

__all__ = ["LEDGER", "LedgerError", "compare", "read", "record", "render", "select"]
