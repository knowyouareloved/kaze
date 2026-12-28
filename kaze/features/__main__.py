"""`python -m kaze.features`: build the feature table (cached) or write its report.

    python -m kaze.features                      # every area, every day
    python -m kaze.features --area 09 --start 2026-05-01 --end 2026-06-01
    python -m kaze.features --report data/features/FEATURES.md
"""
from __future__ import annotations

import argparse
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.features", description=__doc__.splitlines()[0])
    ap.add_argument("--area", action="append", help="area code, repeatable (default: every area)")
    ap.add_argument("--start", help="first target day (default: the store's first day)")
    ap.add_argument("--end", help="day after the last target day (default: the day after the store's last)")
    ap.add_argument("--no-cache", action="store_true", help="compute even if a cached file exists")
    ap.add_argument("--report", metavar="MD", help="write the report (and features.json next to it)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if a.report:
        from pathlib import Path

        from kaze.features import report
        md = Path(a.report)
        report.write_report(md, md.with_name("features.json"))
        print(f"wrote {md}")
        return 0
    from kaze.features import pipeline as fp
    b = fp.build(a.area, a.start, a.end, use_cache=not a.no_cache)
    print(f"{'cache hit' if b.hit else 'built'}: {b.rows:,} rows, areas {', '.join(b.areas)}, "
          f"{b.start} → {b.end} (end excluded), {b.seconds:.2f} s\n{b.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
