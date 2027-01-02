"""`kaze`: the command line (roadmap day 27).

    kaze report                          # every run in experiments/ledger.jsonl, one row each
    kaze report --batch physics-window-… # the runs made together
    kaze report --id r2027… --id r2027… --by area
    kaze run physics-window              # run a suite on the committed data and write it down
    kaze runs                            # list the ledger: id, batch, name

`python -m kaze.experiments …` is the same thing without the installed script.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kaze.experiments import ledger as xl


def _report(a) -> int:
    entries = xl.select(xl.read(a.ledger), ids=a.id, batch=a.batch, name=a.name, last=a.last)
    if not entries:
        print("no runs match.", file=sys.stderr)
        return 1
    text = xl.render(xl.compare(entries, by=a.by, metric=a.metric))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


def _runs(a) -> int:
    for e in xl.read(a.ledger):
        print(f"{e['id']}  {e.get('batch') or '-'}  {e['name']}")
    return 0


def _run(a) -> int:
    import logging

    from kaze.experiments import suites
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    suites.specs(a.suite)                          # unknown suite: fail before loading anything
    table, extra = suites.real_table()
    data = xl.data_info(table, **extra)
    lines, _ = suites.run_suite(table, a.suite, first=a.first, last=a.last, data=data, ledger=a.ledger,
                                notes=a.notes)
    print(xl.render(xl.compare(lines)), end="")
    print(f"\n{len(lines)} run(s) written to {a.ledger} (batch {lines[0]['batch']})")
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="kaze", description="kaze: the experiment ledger and its reports.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("report", help="compare runs from the ledger in one table")
    r.add_argument("--ledger", type=Path, default=xl.LEDGER)
    r.add_argument("--id", action="append", help="a run id (or a prefix that picks one); repeatable")
    r.add_argument("--batch", help="only the runs of this batch")
    r.add_argument("--name", help="only runs whose name contains this")
    r.add_argument("--last", type=int, help="only the newest N of what's left")
    r.add_argument("--by", choices=["area", "season"], help="one column per area or season")
    r.add_argument("--metric", default="nmae", choices=["mae", "nmae", "bias", "rmse"],
                   help="the metric shown with --by (default nmae)")
    r.add_argument("--out", type=Path, help="also write the table to this file")
    r.set_defaults(func=_report)

    ls = sub.add_parser("runs", help="list the ledger")
    ls.add_argument("--ledger", type=Path, default=xl.LEDGER)
    ls.set_defaults(func=_runs)

    from kaze.experiments.suites import SUITES
    ru = sub.add_parser("run", help="run a suite through the backtest on the committed data, write it down")
    ru.add_argument("suite", choices=sorted(SUITES))
    ru.add_argument("--first", help="first target day (default: the table's first)")
    ru.add_argument("--last", help="last target day (default: the table's last)")
    ru.add_argument("--notes", default="")
    ru.add_argument("--ledger", type=Path, default=xl.LEDGER)
    ru.set_defaults(func=_run)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.func(a)
    except xl.LedgerError as e:
        print(f"kaze: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
