"""Command line for the separate winning-trader research track."""
from __future__ import annotations

import argparse
import json

from .dataset import collect


def main() -> None:
    parser = argparse.ArgumentParser(description="Pinned public Polymarket user-data research")
    parser.add_argument("--data", default="output/winning-trader-data")
    sub = parser.add_subparsers(dest="command", required=True)
    download = sub.add_parser("collect", help="download fixed calendar sample and corrected PnL")
    download.add_argument("--years", nargs="+", type=int, default=[2023, 2024, 2025, 2026])
    download.add_argument("--max-total-gb", type=float, default=6)
    download.add_argument("--workers", type=int, default=3)
    features = sub.add_parser("features", help="build pre-fill features and later trade markouts")
    features.add_argument("--output", default="output/winning-trader-study")
    study = sub.add_parser("study", help="run chronological wallet and maker-fill validation")
    study.add_argument("--output", default="output/winning-trader-study")
    validation = sub.add_parser("validate", help="evaluate unconditional and event-matched holdout evidence")
    validation.add_argument("--output", default="output/winning-trader-study")
    args = parser.parse_args()
    if args.command == "collect":
        result = collect(args.data, years=tuple(args.years),
                         max_total_bytes=int(args.max_total_gb*1_000_000_000),
                         workers=args.workers)
        print(json.dumps(result, indent=2))
    elif args.command == "features":
        from .features import build_all
        print(json.dumps(build_all(args.data, args.output), indent=2))
    elif args.command == "study":
        from .study import run
        print(json.dumps(run(args.data, args.output), indent=2))
    elif args.command == "validate":
        from .validation import run_validation
        print(json.dumps(run_validation(args.data, args.output), indent=2))


if __name__ == "__main__":
    main()
