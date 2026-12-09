"""Windows-friendly command line: python -m marketlens.kalshi_research ..."""
from __future__ import annotations

import argparse
import json

from .api import PublicClient
from .audit import audit, save_report
from .collect import collect_cutoff, collect_markets, collect_sample, collect_series
from .store import connect, record_error
from .api import APIError
from .research import evaluate_cpi, screen_thresholds, write_evaluation
from .shadow import shadow_once
from .portwatch import collect_malacca, forecast_audit

DEFAULT_SERIES = ["KXFED", "KXCPI", "KXCPIYOY", "KXGDP", "KXWTI", "KXWTIW"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only Kalshi historical research")
    parser.add_argument("--db", default="output/kalshi-research.sqlite")
    sub = parser.add_subparsers(dest="command", required=True)
    collect = sub.add_parser("collect", help="Download metadata and optional minute/trade samples")
    collect.add_argument("--series", nargs="+", default=DEFAULT_SERIES)
    collect.add_argument("--year", type=int)
    collect.add_argument("--sample-series", nargs="+", default=[])
    collect.add_argument("--selection", choices=["all", "fixed-threshold", "top-volume-audit"], default="all")
    collect.add_argument("--lookback-days", type=int, default=2)
    collect.add_argument("--period", type=int, choices=[1, 60, 1440], default=1)
    collect.add_argument("--max-trade-pages", type=int, default=0)
    collect.add_argument("--rps", type=float, default=4)
    collect.add_argument("--refresh-markets", action="store_true")
    coverage = sub.add_parser("audit", help="Write per-series/year coverage JSON")
    coverage.add_argument("--series", nargs="+", default=DEFAULT_SERIES)
    coverage.add_argument("--years", nargs="+", type=int, default=[2022, 2023, 2024, 2025, 2026])
    coverage.add_argument("--output", default="output/kalshi-audit.json")
    study = sub.add_parser("research", help="Frozen CPI baseline, scenario ledgers and SVCCA screen")
    study.add_argument("--year", type=int, required=True)
    study.add_argument("--output", default="output/kalshi-cpi-research")
    shadow = sub.add_parser("shadow-once", help="One live read-only book capture; no orders")
    shadow.add_argument("--ticker", required=True)
    shadow.add_argument("--quantity", type=int, default=10)
    shadow.add_argument("--probability-yes", type=float)
    shadow.add_argument("--lower-yes", type=float)
    shadow.add_argument("--upper-yes", type=float)
    shadow.add_argument("--follow-seconds", type=float, default=2)
    portwatch = sub.add_parser("portwatch", help="Collect official Malacca counts and assess a retrospective forecast")
    portwatch.add_argument("--start", default="2019-01-01")
    portwatch.add_argument("--end", default="2025-12-31")
    portwatch.add_argument("--test-year", type=int, default=2025)
    portwatch.add_argument("--output", default="output/portwatch-report.json")
    args = parser.parse_args()
    db = connect(args.db)
    try:
        if args.command == "collect":
            if args.lookback_days < 1 or args.max_trade_pages < 0:
                parser.error("lookback days must be positive; max trade pages cannot be negative")
            if args.sample_series and not args.year:
                parser.error("--year is required with --sample-series")
            with PublicClient(requests_per_second=args.rps) as client:
                print("cutoff", json.dumps(collect_cutoff(client, db)), flush=True)
                for series in args.series:
                    try:
                        collect_series(client, db, series)
                        n_h = collect_markets(client, db, series, "historical", refresh=args.refresh_markets)
                        n_l = collect_markets(client, db, series, "live", refresh=args.refresh_markets)
                        print(f"{series}: historical pages {n_h}, live pages {n_l}", flush=True)
                    except Exception as exc:
                        if not isinstance(exc, APIError):
                            record_error(db, f"series:{series}", None, str(exc))
                        print(f"{series}: collection failed: {exc}", flush=True)
                for series in args.sample_series:
                    result = collect_sample(client, db, series, args.year, args.selection,
                                            args.lookback_days, args.period, args.max_trade_pages)
                    print(f"{series} sample: {result}", flush=True)
        elif args.command == "audit":
            report = audit(db, args.series, args.years)
            save_report(args.output, report)
            print(json.dumps(report["gate_2025_cpi"], indent=2))
            print(args.output)
        elif args.command == "research":
            result = evaluate_cpi(db, args.year)
            result["report"]["svcca_screen"] = screen_thresholds(db, "KXCPI", args.year)
            write_evaluation(args.output, result)
            print(json.dumps({k: v for k, v in result["report"].items() if k not in ("scenarios_by_size", "svcca_screen")}, indent=2))
            print(args.output)
        elif args.command == "shadow-once":
            with PublicClient() as client:
                result = shadow_once(client, db, args.ticker,
                                     requested_quantity=args.quantity,
                                     probability_yes=args.probability_yes,
                                     lower_yes=args.lower_yes, upper_yes=args.upper_yes,
                                     follow_seconds=args.follow_seconds)
                print(json.dumps(result, indent=2))
        elif args.command == "portwatch":
            print(json.dumps(collect_malacca(db, start=args.start, end=args.end), indent=2))
            result = forecast_audit(db, test_year=args.test_year)
            save_report(args.output, result)
            print(json.dumps({k: v for k, v in result.items() if k != "predictions"}, indent=2))
            print(args.output)
    finally:
        db.close()


if __name__ == "__main__":
    main()
