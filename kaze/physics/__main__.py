"""python -m kaze.physics --report PATH: rebuild data/weather/CLEARSKY.md (day 19).
python -m kaze.physics --baseline PATH: rebuild data/baselines/PHYSICS.md (day 20).
python -m kaze.physics --slots PATH: rebuild data/baselines/SLOTS.md, the baseline on 30-minute slots (day 21)."""
from __future__ import annotations

import argparse
from pathlib import Path

from kaze.physics import report
from kaze.weather import parse as wpp


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.physics", description=__doc__)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--report", type=Path, help="write the clear-sky report here")
    what.add_argument("--baseline", type=Path, help="write the physics baseline report here (+ physics.json beside it)")
    what.add_argument("--slots", type=Path, help="write the slot report here (+ slots.json beside it)")
    ap.add_argument("--raw", type=Path, default=wpp.RAW, help="observed weather folder (--report only)")
    args = ap.parse_args(argv)
    if args.slots is not None:
        from kaze.physics import slots
        text = slots.write_report(args.slots, args.slots.with_name("slots.json"))
        print(f"wrote {args.slots} ({len(text.splitlines())} lines)")
        return 0
    if args.baseline is not None:
        from kaze.physics import baseline_report
        text = baseline_report.write_report(args.baseline, args.baseline.with_name("physics.json"))
        print(f"wrote {args.baseline} ({len(text.splitlines())} lines)")
        return 0
    text = report.write_report(args.report, raw=args.raw)
    print(f"wrote {args.report} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
