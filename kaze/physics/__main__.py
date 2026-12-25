"""python -m kaze.physics --report PATH: rebuild data/weather/CLEARSKY.md (day 19)."""
from __future__ import annotations

import argparse
from pathlib import Path

from kaze.physics import report
from kaze.weather import parse as wpp


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.physics", description=__doc__)
    ap.add_argument("--report", type=Path, required=True, help="write the clear-sky report here")
    ap.add_argument("--raw", type=Path, default=wpp.RAW, help="observed weather folder")
    args = ap.parse_args(argv)
    text = report.write_report(args.report, raw=args.raw)
    print(f"wrote {args.report} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
