"""Read-only nested-threshold payoff screen for one PortWatch Hormuz event."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from scripts.nyc_metar_threshold_probe import no_asset_id
from scripts.weather_complete_set_scan import book_cost, book_proceeds, fetch_books, yes_asset_id

SLUG = "7-day-average-ship-traffic-through-the-strait-of-hormuz-on-january-31"
GAMMA_URL = "https://gamma-api.polymarket.com/events/slug/" + SLUG
THRESHOLD = re.compile(r"^(\d+)\+$")


def score(event: dict, books: list[dict], size: Decimal) -> dict:
    if (event.get("slug") != SLUG or not event.get("active") or event.get("closed") or
            "7-day moving average of transit calls" not in event.get("description", "") or
            "IMF PortWatch" not in event.get("description", "")):
        raise ValueError("Unexpected event or settlement rules")
    markets = {}
    for market in event.get("markets", []):
        match = THRESHOLD.fullmatch(market.get("groupItemTitle", ""))
        if (match is None or market.get("description") != event["description"] or
                not market.get("active") or market.get("closed") or
                not market.get("enableOrderBook")):
            raise ValueError("Unmatched threshold, changed rules or inactive book")
        threshold = int(match.group(1))
        if threshold in markets:
            raise ValueError("Duplicate threshold")
        markets[threshold] = market
    if sorted(markets) != [2, 3, 4, 5, 6, 7]:
        raise ValueError("Expected six consecutive Hormuz thresholds")
    by_token = {book["asset_id"]: book for book in books}
    legs = {}
    for threshold, market in markets.items():
        yes, no = yes_asset_id(market), no_asset_id(market)
        if yes not in by_token or no not in by_token:
            raise ValueError("Missing YES or NO book")
        legs[threshold] = {
            "yes_ask_cost": book_cost(by_token[yes], size),
            "no_ask_cost": book_cost(by_token[no], size),
            "yes_bid_proceeds": book_proceeds(by_token[yes], size),
            "yes_book_timestamp_ms": int(by_token[yes]["timestamp"]),
            "no_book_timestamp_ms": int(by_token[no]["timestamp"]),
        }
    pairs = []
    for lower in sorted(legs):
        for higher in sorted(legs):
            if lower >= higher:
                continue
            low_ask = legs[lower]["yes_ask_cost"]
            high_no_ask = legs[higher]["no_ask_cost"]
            high_yes_bid = legs[higher]["yes_bid_proceeds"]
            direct_cost = low_ask + high_no_ask if low_ask is not None and high_no_ask is not None else None
            funded_cost = low_ask + size - high_yes_bid if low_ask is not None and high_yes_bid is not None else None
            pairs.append({
                "lower_yes_threshold": lower, "higher_no_threshold": higher,
                "direct_yes_no_cost_per_1_payoff": str(direct_cost / size) if direct_cost is not None else None,
                "direct_gross_margin_per_1_payoff": str(Decimal(1) - direct_cost / size) if direct_cost is not None else None,
                "funded_sell_high_yes_cost_per_1_payoff": str(funded_cost / size) if funded_cost is not None else None,
                "funded_gross_margin_per_1_payoff": str(Decimal(1) - funded_cost / size) if funded_cost is not None else None,
                "book_timestamp_span_seconds": (
                    (max(legs[lower]["yes_book_timestamp_ms"], legs[higher]["no_book_timestamp_ms"],
                         legs[higher]["yes_book_timestamp_ms"]) -
                     min(legs[lower]["yes_book_timestamp_ms"], legs[higher]["no_book_timestamp_ms"],
                         legs[higher]["yes_book_timestamp_ms"])) / 1000),
            })
    margins = [Decimal(row[key]) for row in pairs
               for key in ("direct_gross_margin_per_1_payoff", "funded_gross_margin_per_1_payoff")
               if row[key] is not None]
    return {"slug": SLUG, "size": str(size), "thresholds": sorted(legs),
            "pairs_screened": len(pairs), "pairs": pairs,
            "gross_positive_paths": sum(Decimal(row[key]) > 0 for row in pairs
                                        for key in ("direct_gross_margin_per_1_payoff", "funded_gross_margin_per_1_payoff")
                                        if row[key] is not None),
            "best_gross_margin_per_1_payoff": str(max(margins)) if margins else None,
            "fees_included": False, "simultaneous_fills_proven": False,
            "executable_profit_verified": False}


def capture(out_dir: Path, size: Decimal) -> dict:
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    response = session.get(GAMMA_URL, timeout=30)
    response.raise_for_status()
    event = response.json()
    tokens = [token for market in event.get("markets", [])
              for token in (yes_asset_id(market), no_asset_id(market))]
    if len(tokens) != 12 or any(token is None for token in tokens):
        raise ValueError("Expected 12 YES/NO tokens")
    books = fetch_books(session, tokens)
    received_at = datetime.now(timezone.utc).isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / f"hormuz-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    raw_path.write_text(json.dumps({"event": event, "books": books, "received_at": received_at},
                                   separators=(",", ":")) + "\n", encoding="utf-8")
    return replay(raw_path, size)


def replay(raw_path: Path, size: Decimal) -> dict:
    raw = json.loads(raw_path.read_bytes())
    result = score(raw["event"], raw["books"], size)
    result.update({"books_received_at": raw["received_at"],
                   "raw_snapshot_path": str(raw_path),
                   "raw_snapshot_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()})
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=Decimal, default=Decimal(5))
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/hormuz-threshold"))
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    result = replay(args.raw, args.size) if args.raw else capture(args.out_dir, args.size)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "hormuz-threshold-report.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "pairs"}, indent=2))


if __name__ == "__main__":
    main()
