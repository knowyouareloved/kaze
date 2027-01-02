"""`python -m kaze.backtest --report data/baselines/BACKTEST.md`: the baselines through the harness (day 26)."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.backtest", description=__doc__)
    ap.add_argument("--report", type=Path, required=True,
                    help="write the baseline report here (+ backtest.json beside it)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from kaze.backtest import report
    report.write_report(a.report, a.report.with_name("backtest.json"))
    print(f"wrote {a.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
