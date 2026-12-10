"""Read-only January 2027 Fed payoff-basket screen across Kalshi and Polymarket.

The basket mapping covers the five ordinary Fed decision states. It is not a
guaranteed arbitrage: the venues differ in emergency-meeting and no-statement
contingencies, books are collected sequentially, and no orders are sent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from marketlens.kalshi_research.api import PublicClient
from scripts.nyc_metar_threshold_probe import no_asset_id
from scripts.weather_complete_set_scan import book_cost, fetch_books, yes_asset_id

KALSHI_TICKER = "KXFED-27JAN-T4.25"
POLY_SLUG = "fed-decision-in-january-20260729233815502"
POLY_URL = "https://gamma-api.polymarket.com/events/slug/" + POLY_SLUG
STATES = ("50+ bps decrease", "25 bps decrease", "No change",
          "25 bps increase", "50+ bps increase")
NONHIKE = STATES[:3]
HIKE = STATES[3:]


def kalshi_cost(book: dict, side: str, size: Decimal) -> Decimal | None:
    """Walk public bids on the opposite Kalshi side to get a synthetic ask."""
    if side not in ("yes", "no") or size <= 0:
        raise ValueError("Invalid side or size")
    levels = book["orderbook_fp"]["no_dollars" if side == "yes" else "yes_dollars"]
    remaining, total = size, Decimal(0)
    for price, quantity in sorted(((Decimal(p), Decimal(q)) for p, q in levels),
                                  reverse=True):
        take = min(remaining, quantity)
        total += take * (Decimal(1) - price)
        remaining -= take
        if remaining <= 0:
            return total
    return None


def score(kalshi_market: dict, kalshi_book: dict, poly_event: dict,
          poly_books: list[dict], size: Decimal) -> dict:
    if (kalshi_market.get("ticker") != KALSHI_TICKER or
            kalshi_market.get("status") != "active" or
            kalshi_market.get("strike_type") != "greater" or
            Decimal(str(kalshi_market.get("floor_strike"))) != Decimal("4.25") or
            "Jan 27, 2027" not in kalshi_market.get("rules_primary", "")):
        raise ValueError("Unexpected Kalshi contract or rules")
    if (poly_event.get("slug") != POLY_SLUG or not poly_event.get("active") or
            poly_event.get("closed") or not poly_event.get("negRisk") or
            "upper bound" not in poly_event.get("description", "") or
            "January 2027 meeting" not in poly_event.get("description", "")):
        raise ValueError("Unexpected Polymarket event or rules")
    markets = {market.get("groupItemTitle"): market for market in poly_event["markets"]}
    if set(markets) != set(STATES) or len(poly_event["markets"]) != len(STATES):
        raise ValueError("The Polymarket decision partition changed")
    if any(not market.get("active") or market.get("closed") or
           not market.get("enableOrderBook") or
           market.get("description") != poly_event.get("description")
           for market in markets.values()):
        raise ValueError("A Polymarket bracket is inactive or has different rules")
    by_token = {book["asset_id"]: book for book in poly_books}
    poly_costs = {}
    poly_no_costs = {}
    for state, market in markets.items():
        yes_token, no_token = yes_asset_id(market), no_asset_id(market)
        if (yes_token is None or no_token is None or yes_token not in by_token
                or no_token not in by_token):
            raise ValueError(f"Missing token or book: {state}")
        poly_costs[state] = book_cost(by_token[yes_token], size)
        poly_no_costs[state] = book_cost(by_token[no_token], size)
    k_yes = kalshi_cost(kalshi_book, "yes", size)
    k_no = kalshi_cost(kalshi_book, "no", size)
    def basket(legs: dict[str, Decimal | None]) -> dict:
        if any(value is None for value in legs.values()):
            return {"legs": {key: str(value) if value is not None else None
                             for key, value in legs.items()}, "gross_cost_per_1_payoff": None,
                    "gross_margin_per_1_payoff": None, "all_legs_at_size": False}
        total = sum(legs.values(), Decimal(0))
        return {"legs": {key: str(value) for key, value in legs.items()},
                "gross_cost_per_1_payoff": str(total / size),
                "gross_margin_per_1_payoff": str(Decimal(1) - total / size),
                "all_legs_at_size": True}
    return {
        "size_per_leg": str(size),
        "kalshi_yes_plus_poly_nonhike": basket({
            "kalshi_yes": k_yes, **{state: poly_costs[state] for state in NONHIKE}}),
        "kalshi_no_plus_poly_hike": basket({
            "kalshi_no": k_no, **{state: poly_costs[state] for state in HIKE}}),
        "polymarket_complete_set": basket(poly_costs),
        "kalshi_yes_no_pair": basket({"kalshi_yes": k_yes, "kalshi_no": k_no}),
        "polymarket_yes_no_pairs": {
            state: basket({"poly_yes": poly_costs[state], "poly_no": poly_no_costs[state]})
            for state in STATES},
        "kalshi_yes_plus_poly_no_on_one_hike": {
            state: basket({"kalshi_yes": k_yes, "poly_no": poly_no_costs[state]})
            for state in HIKE},
        "kalshi_no_plus_poly_no_on_one_nonhike": {
            state: basket({"kalshi_no": k_no, "poly_no": poly_no_costs[state]})
            for state in NONHIKE},
        "market_rules_equivalent_under_all_contingencies": False,
        "fees_and_slippage_included": False,
        "orders_sent": 0, "executable_profit_verified": False,
    }


def score_snapshot(raw_path: Path, size: Decimal) -> dict:
    raw = json.loads(raw_path.read_bytes())
    result = score(raw["kalshi_market"]["market"], raw["kalshi_book"],
                   raw["poly_event"], raw["poly_books"], size)
    result.update({
        "kalshi_market_received_at": raw["kalshi_market_received_at"],
        "kalshi_book_received_at": raw["kalshi_book_received_at"],
        "poly_event_received_at": raw["poly_event_received_at"],
        "poly_books_received_at": raw["poly_books_received_at"],
        "raw_snapshot_path": str(raw_path),
        "raw_snapshot_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
    })
    return result


def capture(out_dir: Path, size: Decimal) -> dict:
    with PublicClient() as kalshi:
        kalshi_market = kalshi.get(f"/markets/{KALSHI_TICKER}")
        kalshi_book = kalshi.get(f"/markets/{KALSHI_TICKER}/orderbook")
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    event_response = session.get(POLY_URL, timeout=30)
    event_response.raise_for_status()
    poly_event = event_response.json()
    event_received_at = datetime.now(timezone.utc).isoformat()
    tokens = [token for market in poly_event.get("markets", [])
              for token in (yes_asset_id(market), no_asset_id(market))]
    if not tokens or any(token is None for token in tokens):
        raise ValueError("Missing Polymarket YES tokens")
    poly_books = fetch_books(session, tokens)
    books_received_at = datetime.now(timezone.utc).isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = {
        "kalshi_market": kalshi_market.body, "kalshi_market_received_at": kalshi_market.collected_at,
        "kalshi_book": kalshi_book.body, "kalshi_book_received_at": kalshi_book.collected_at,
        "poly_event": poly_event, "poly_event_received_at": event_received_at,
        "poly_books": poly_books, "poly_books_received_at": books_received_at,
    }
    raw_path = out_dir / f"january-2027-fed-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-raw.json"
    raw_path.write_text(json.dumps(raw, separators=(",", ":")) + "\n", encoding="utf-8")
    return score_snapshot(raw_path, size)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=Decimal, default=Decimal(10))
    parser.add_argument("--raw", type=Path, help="Re-score a saved public-data capture")
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/fed-cross-venue"))
    args = parser.parse_args()
    result = score_snapshot(args.raw, args.size) if args.raw else capture(args.out_dir, args.size)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / f"january-2027-fed-size-{args.size}-report.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
