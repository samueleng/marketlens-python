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
from .arbitrage import load_semantics, save_arbitrage, screen_nested, screen_partitions
from .shipping import evaluate_shipping, save_shipping
from .passive import evaluate_passive, save_passive
from .source_audit import audit_fed, audit_cpi, audit_oil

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
    collect.add_argument("--skip-trades", action="store_true", help="candle-only screen; leaves trade completeness unverified")
    collect.add_argument("--event", help="restrict --sample-series to one exact event ticker")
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
    nested = sub.add_parser("nested-screen", help="SVCCA theoretical screen across stored event ladders")
    nested.add_argument("--series", nargs="+", default=["KXFED", "KXCPI", "KXCPIYOY", "KXWTI", "KXWTIW"])
    nested.add_argument("--years", nargs="+", type=int, default=[2023, 2024, 2025, 2026])
    nested.add_argument("--semantics-json", help="optional contemporaneous ContractSemantics manifest")
    nested.add_argument("--output", default="output/nested-screen")
    partition = sub.add_parser("partition-screen", help="inspect exhaustive outcome candidates")
    partition.add_argument("--series", nargs="+", default=["KXFED", "KXCPI", "KXCPIYOY", "KXWTI", "KXWTIW"])
    partition.add_argument("--years", nargs="+", type=int, default=[2023, 2024, 2025, 2026])
    partition.add_argument("--semantics-json")
    partition.add_argument("--output", default="output/partition-screen")
    shipping = sub.add_parser("shipping-study", help="training-quantile count forecasts, no trading claims")
    shipping.add_argument("--year", type=int, default=2025)
    shipping.add_argument("--output", default="output/shipping-study")
    passive = sub.add_parser("passive-study", help="spread, flow and conditional maker/taker ledgers")
    passive.add_argument("--year", type=int, default=2025)
    passive.add_argument("--output", default="output/passive-study")
    fed_source = sub.add_parser("fed-source-audit", help="save official survey distributions and publication gate")
    fed_source.add_argument("--output", default="output/sources/fed")
    cpi_source = sub.add_parser("cpi-source-audit", help="save official nowcast chart and vintage gate")
    cpi_source.add_argument("--output", default="output/sources/cpi")
    oil_source = sub.add_parser("oil-source-audit", help="audit oil settlement-input availability")
    oil_source.add_argument("--output", default="output/sources/oil")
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
                                            args.lookback_days, args.period, args.max_trade_pages,
                                            args.skip_trades, args.event)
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
            print(json.dumps({k: v for k, v in result["report"].items() if k not in ("scenarios_by_size", "scenarios_by_capital_size", "svcca_screen")}, indent=2))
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
        elif args.command == "nested-screen":
            result = screen_nested(db, args.series, args.years,
                                   semantics=load_semantics(args.semantics_json))
            save_arbitrage(args.output, result, rows_key="opportunities")
            print(json.dumps(result["strategies"], indent=2))
        elif args.command == "partition-screen":
            result = screen_partitions(db, args.series, args.years,
                                       semantics=load_semantics(args.semantics_json))
            save_arbitrage(args.output, result, rows_key="groups")
            print(json.dumps(result["summary"], indent=2))
        elif args.command == "shipping-study":
            result = evaluate_shipping(db, test_year=args.year)
            save_shipping(args.output, result)
            print(json.dumps({"year": args.year, "evaluations": len(result["results"]),
                              "predictions": len(result["predictions"]),
                              "decision": result["decision"]}, indent=2))
        elif args.command == "passive-study":
            result = evaluate_passive(db, year=args.year)
            save_passive(args.output, result)
            print(json.dumps({"year": args.year, "candidates": result["candidate_count"],
                              "trade_through": result["possible_strict_trade_through_count"],
                              "decision": result["decision"]}, indent=2))
        elif args.command == "fed-source-audit":
            result = audit_fed(db, args.output)
            print(json.dumps({k: result[k] for k in ("files_downloaded", "distribution_count",
                "kalshi_horizon_distributions", "earlier_survey_future_horizon_candidates", "decision")}, indent=2))
        elif args.command == "cpi-source-audit":
            result = audit_cpi(args.output)
            print(json.dumps({k: result[k] for k in ("top_level_type", "top_level_items", "decision")}, indent=2))
        elif args.command == "oil-source-audit":
            result = audit_oil(db, args.output)
            print(json.dumps(result, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
