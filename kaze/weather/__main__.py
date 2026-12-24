"""python -m kaze.weather [--kind observed|forecast] --plan | --fetch | --probe | --report PATH | --index-report PATH"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kaze.grid.fetch import parse_month
from kaze.weather import fetch as wf
from kaze.weather import forecast as fc
from kaze.weather import forecast_report as fr
from kaze.weather import index as wi
from kaze.weather import parse as wpp
from kaze.weather import points as wp
from kaze.weather import report as wr

DEFAULT_BUDGET = 400


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.weather", description=__doc__)
    ap.add_argument("--kind", choices=["observed", "forecast"], default="observed",
                    help="observed weather (ERA5, day 15) or archived forecasts (day 16)")
    ap.add_argument("--plan", action="store_true", help="show what the next run would fetch")
    ap.add_argument("--fetch", action="store_true", help="fetch the due point-months")
    ap.add_argument("--probe", action="store_true",
                    help="fetch the newest closed month for one point, print it, write nothing")
    ap.add_argument("--report", type=Path, help="write the coverage report (WEATHER.md) here")
    ap.add_argument("--index-report", type=Path,
                    help="write the capacity-weighted index report (INDEX.md, day 18) here")
    ap.add_argument("--budget", type=int, default=DEFAULT_BUDGET, help="most point-months per run")
    ap.add_argument("--area", help="only this area (e.g. 03)")
    ap.add_argument("--point", help="only this point id (e.g. tokyo)")
    ap.add_argument("--start", help="first month, YYYY-MM (default: sources.json first_month)")
    ap.add_argument("--pause", type=float, default=0.5, help="seconds between requests")
    ap.add_argument("--raw", type=Path, default=None)
    args = ap.parse_args(argv)

    forecast = args.kind == "forecast"
    cfg = fc.load_config() if forecast else wp.load_config()
    if args.raw is None:
        args.raw = fc.RAW if forecast else wpp.RAW
    check_month = fc.check_month if forecast else wpp.check_month
    month_path = fc.month_path if forecast else wpp.month_path
    pts = [p for p in wp.load_points(area=args.area) if not args.point or p.id == args.point]
    if not pts:
        print("no such point", file=sys.stderr)
        return 2
    today = wf.today_jst()
    start = parse_month(args.start) if args.start else None
    code = 0

    if args.plan or args.fetch:
        tasks = wf.plan(pts, cfg, today, args.raw, start=start, month_path=month_path)
        print(f"{len(tasks)} point-month(s) due as of {today} (JST): "
              f"{sum(t.reason == 'new' for t in tasks)} new, {sum(t.reason == 'failed' for t in tasks)} failed "
              f"before, {sum(t.reason == 'recheck' for t in tasks)} re-checks; budget {args.budget}")
        if tasks:
            print(f"  first: {tasks[0].key} ({tasks[0].reason}), "
                  f"last in budget: {tasks[:args.budget][-1].key}")
        if args.fetch and tasks:
            import requests  # only needed for real runs
            with requests.Session() as session:
                results = wf.run(session, tasks, cfg, args.budget, args.raw, args.pause,
                                 check_month=check_month, month_path=month_path)
            print(f"fetched: {wf.summarize(results)}")
            for r in results:
                if r.status in ("error", "not asked"):
                    print(f"  {r.status:9} {r.key}: {r.error}")
            code = wf.exit_code(results)

    if args.probe:
        import requests
        p = pts[0]
        y, m = wf.last_closed_month(today, int(cfg["delay_days"]))
        address = wf.url(p, y, m, cfg)
        print(f"probe {p.id} {y}-{m:02d}: {address}")
        with requests.Session() as session:
            try:
                data = wf.get(session, address)
            except wf.FetchError as exc:
                print(f"  failed: {exc}")
                return 1
        rep = check_month(data, y, m, p.area, p.id, config=cfg)
        raw = wpp.load_json(data)
        print(f"  cell: {raw.get('latitude')}, {raw.get('longitude')}, elevation {raw.get('elevation')} m; "
              f"timezone {raw.get('timezone')} ({raw.get('utc_offset_seconds')} s)")
        print(f"  units: {raw.get('hourly_units')}")
        print("  " + rep.text().replace("\n", "\n  "))
        code = max(code, 0 if rep.ok else 1)

    if args.report:
        writer = fr.write if forecast else wr.write
        text = writer(args.report, today, raw=args.raw, cfg=cfg, budget=args.budget)
        print(text.split("## points")[0].split("## checks")[0].strip())

    if args.index_report:
        text = wi.write_report(args.index_report, raw=wpp.RAW)
        print(text.split("## the rule")[0].strip())
        print(f"wrote {args.index_report}")

    if not (args.plan or args.fetch or args.probe or args.report or args.index_report):
        ap.print_help()
    return code


if __name__ == "__main__":
    sys.exit(main())
