"""Read-only, conditional Hormuz normalization screen across two venues."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from marketlens.kalshi_research.api import PublicClient
from scripts.fed_cross_venue_probe import kalshi_cost
from scripts.weather_complete_set_scan import book_cost, fetch_books, yes_asset_id

POLY_SLUG = "strait-of-hormuz-traffic-returns-to-normal-byptptpt"
POLY_URL = "https://gamma-api.polymarket.com/events/slug/" + POLY_SLUG
PAIRS = {
    "January 31, 2027": ("KXHORMUZNORM-26MAR17-B270201", "February 1, 2027"),
    "March 31, 2027": ("KXHORMUZNORM-26MAR17-B270401", "April 1, 2027"),
    "June 30, 2027": ("KXHORMUZNORM-26MAR17-B270701", "July 1, 2027"),
    "December 31, 2027": ("KXHORMUZNORM-26MAR17-B280101", "January 1, 2028"),
}


def score(raw: dict, size: Decimal) -> dict:
    event = raw["poly_event"]
    if (event.get("slug") != POLY_SLUG or event.get("closed") or not event.get("active")
            or "at least 60" not in event.get("description", "")
            or "figure shown in the chart" not in event.get("description", "")):
        raise ValueError("Unexpected Polymarket event or rules")
    markets = {m.get("groupItemTitle"): m for m in event.get("markets", [])}
    if set(markets) != set(PAIRS):
        raise ValueError("Polymarket dates changed")
    poly_books = {book["asset_id"]: book for book in raw["poly_books"]}
    results = []
    for poly_date, (ticker, kalshi_deadline) in PAIRS.items():
        market = markets[poly_date]
        kmarket = raw["kalshi"][ticker]["market"]["market"]
        kbook = raw["kalshi"][ticker]["book"]
        if (market.get("closed") or not market.get("enableOrderBook")
                or market.get("description") != event["description"]
                or kmarket.get("ticker") != ticker or kmarket.get("status") != "active"
                or "above 60" not in kmarket.get("rules_primary", "")
                or f"before {kalshi_deadline}" not in kmarket["rules_primary"]):
            raise ValueError("Market or rules changed")
        token = yes_asset_id(market)
        if token not in poly_books:
            raise ValueError("Missing Polymarket YES book")
        poly_yes = book_cost(poly_books[token], size)
        kalshi_no = kalshi_cost(kbook, "no", size)
        cost = poly_yes + kalshi_no if poly_yes is not None and kalshi_no is not None else None
        results.append({"poly_date": poly_date, "kalshi_deadline": kalshi_deadline,
                        "kalshi_ticker": ticker, "poly_yes_cost": str(poly_yes) if poly_yes is not None else None,
                        "kalshi_no_cost": str(kalshi_no) if kalshi_no is not None else None,
                        "total_cost_per_1_conditional_floor": str(cost / size) if cost is not None else None,
                        "gross_margin_per_1_conditional_floor": str(1 - cost / size) if cost is not None else None})
    return {"size_per_leg": str(size), "pairs": results,
            "gross_positive_pairs": sum(Decimal(row["gross_margin_per_1_conditional_floor"]) > 0
                                        for row in results if row["gross_margin_per_1_conditional_floor"] is not None),
            "all_rule_contingencies_proven_equivalent": False,
            "fees_included": False, "simultaneous_fills_proven": False,
            "executable_profit_verified": False}


def capture(out_dir: Path, size: Decimal) -> dict:
    raw = {"kalshi": {}}
    with PublicClient() as kalshi:
        for ticker, _ in PAIRS.values():
            raw["kalshi"][ticker] = {"market": kalshi.get(f"/markets/{ticker}").body,
                                     "book": kalshi.get(f"/markets/{ticker}/orderbook").body,
                                     "received_at": datetime.now(timezone.utc).isoformat()}
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    response = session.get(POLY_URL, timeout=30)
    response.raise_for_status()
    raw["poly_event"] = response.json()
    tokens = [yes_asset_id(market) for market in raw["poly_event"]["markets"]]
    if len(tokens) != len(PAIRS) or any(token is None for token in tokens):
        raise ValueError("Missing Polymarket market")
    raw["poly_books"] = fetch_books(session, tokens)
    raw["poly_received_at"] = datetime.now(timezone.utc).isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / f"normalization-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    raw_path.write_text(json.dumps(raw, separators=(",", ":")) + "\n", encoding="utf-8")
    return replay(raw_path, size)


def replay(raw_path: Path, size: Decimal) -> dict:
    raw = json.loads(raw_path.read_bytes())
    report = score(raw, size)
    report.update({"poly_received_at": raw["poly_received_at"],
                   "raw_path": str(raw_path), "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()})
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=Decimal, default=Decimal(5))
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/hormuz-cross-venue"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/sgx-discovery"))
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    report = replay(args.raw, args.size) if args.raw else capture(args.out_dir, args.size)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "hormuz-cross-venue-normalization.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
