"""Read-only complete-set screen for Polymarket daily-temperature events.

This saves public metadata and order books locally, then scores the displayed
cost of buying every YES outcome. It never signs or sends an order. Multi-leg
fills, settlement equivalence, fees and capital availability remain unverified.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import requests

GAMMA = "https://gamma-api.polymarket.com/events"
BOOKS = "https://clob.polymarket.com/books"
DAILY_TEMPERATURE_TAG = 103040
MIN_SIZE = Decimal("5")


def yes_asset_id(market: dict) -> str | None:
    if market.get("version") == "v2":
        identifiers = market.get("positionIds") or []
    else:
        identifiers = market.get("clobTokenIds") or []
        if isinstance(identifiers, str):
            identifiers = json.loads(identifiers)
    return str(identifiers[0]) if len(identifiers) == 2 else None


def book_cost(book: dict, size: Decimal) -> Decimal | None:
    if size < Decimal(str(book.get("min_order_size", "0"))):
        return None
    remaining = size
    cost = Decimal(0)
    asks = sorted(book.get("asks", []), key=lambda row: Decimal(str(row["price"])))
    for level in asks:
        take = min(remaining, Decimal(str(level["size"])))
        cost += take * Decimal(str(level["price"]))
        remaining -= take
        if remaining <= 0:
            return cost
    return None


def book_proceeds(book: dict, size: Decimal) -> Decimal | None:
    if size < Decimal(str(book.get("min_order_size", "0"))):
        return None
    remaining = size
    proceeds = Decimal(0)
    bids = sorted(book.get("bids", []),
                  key=lambda row: Decimal(str(row["price"])), reverse=True)
    for level in bids:
        take = min(remaining, Decimal(str(level["size"])))
        proceeds += take * Decimal(str(level["price"]))
        remaining -= take
        if remaining <= 0:
            return proceeds
    return None


def fetch_events(session: requests.Session, event_day: date) -> list[dict]:
    stamp = datetime.combine(event_day, datetime.min.time(), timezone.utc) + timedelta(hours=12)
    params = {
        "tag_id": DAILY_TEMPERATURE_TAG, "active": "true", "closed": "false",
        "end_date_min": (stamp - timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
        "end_date_max": (stamp + timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
        "limit": 100, "offset": 0,
    }
    events = []
    while True:
        response = session.get(GAMMA, params=params, timeout=30)
        response.raise_for_status()
        page = response.json()
        if not isinstance(page, list):
            raise ValueError("Gamma did not return an event list")
        events.extend(page)
        if len(page) < params["limit"]:
            break
        params["offset"] += params["limit"]
    return events


def fetch_books(session: requests.Session, token_ids: list[str]) -> list[dict]:
    books = []
    for start in range(0, len(token_ids), 400):
        response = session.post(BOOKS,
                                json=[{"token_id": token} for token in token_ids[start:start + 400]],
                                timeout=30)
        response.raise_for_status()
        page = response.json()
        if not isinstance(page, list):
            raise ValueError("CLOB did not return a book list")
        books.extend(page)
    return books


def scan(events: list[dict], books: list[dict], size: Decimal = MIN_SIZE) -> list[dict]:
    by_token = {book["asset_id"]: book for book in books}
    results = []
    for event in events:
        markets = event.get("markets", [])
        row = {"event_id": event.get("id"), "slug": event.get("slug"),
               "outcomes": len(markets), "screened_size": str(size),
               "eligible": False, "reason": None, "gross_margin_per_share": None,
               "cost_per_share": None, "sell_proceeds_per_share": None,
               "sell_gross_margin_per_share": None, "min_book_timestamp_ms": None,
               "max_book_timestamp_ms": None}
        if not event.get("negRisk") or len(markets) < 2:
            row["reason"] = "not_multi_outcome_neg_risk"
        elif any(not market.get("active") or market.get("closed") or
                 not market.get("enableOrderBook") for market in markets):
            row["reason"] = "inactive_leg"
        else:
            token_ids = []
            for market in markets:
                token = yes_asset_id(market)
                if token is None:
                    break
                token_ids.append(token)
            if len(token_ids) != len(markets) or len(set(token_ids)) != len(token_ids):
                row["reason"] = "missing_or_duplicate_yes_token"
            elif any(token not in by_token for token in token_ids):
                row["reason"] = "missing_book"
            else:
                costs = [book_cost(by_token[token], size) for token in token_ids]
                proceeds = [book_proceeds(by_token[token], size) for token in token_ids]
                if any(cost is None for cost in costs) and any(value is None for value in proceeds):
                    row["reason"] = "insufficient_two_sided_depth_or_minimum_size"
                else:
                    row["eligible"] = True
                    if all(cost is not None for cost in costs):
                        total = sum(costs, Decimal(0))
                        row["cost_per_share"] = str(total / size)
                        row["gross_margin_per_share"] = str(Decimal(1) - total / size)
                    if all(value is not None for value in proceeds):
                        total_proceeds = sum(proceeds, Decimal(0))
                        row["sell_proceeds_per_share"] = str(total_proceeds / size)
                        row["sell_gross_margin_per_share"] = str(total_proceeds / size - Decimal(1))
                    stamps = [int(by_token[token]["timestamp"]) for token in token_ids]
                    row["min_book_timestamp_ms"] = min(stamps)
                    row["max_book_timestamp_ms"] = max(stamps)
        results.append(row)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("event_day", type=date.fromisoformat)
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/weather-complete-set"))
    parser.add_argument("--raw", type=Path, help="Re-score a saved raw public-data snapshot")
    parser.add_argument("--csv-out", type=Path, help="Write derived event-level results")
    args = parser.parse_args()
    if args.raw:
        raw_bytes = args.raw.read_bytes()
        raw = json.loads(raw_bytes)
        events, books, received_at = raw["events"], raw["books"], raw["received_at"]
    else:
        session = requests.Session()
        events = fetch_events(session, args.event_day)
        yes_ids = []
        for event in events:
            for market in event.get("markets", []):
                token = yes_asset_id(market)
                if token is not None:
                    yes_ids.append(token)
        books = fetch_books(session, list(dict.fromkeys(yes_ids)))
        received_at = datetime.now(timezone.utc).isoformat()
        raw = {"events": events, "books": books, "received_at": received_at}
        raw_bytes = (json.dumps(raw, sort_keys=True, separators=(",", ":")) + "\n").encode()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = args.out_dir / f"{args.event_day}-raw.json"
    if not args.raw:
        raw_path.write_bytes(raw_bytes)
    results = scan(events, books)
    summary = {
        "event_day": args.event_day.isoformat(), "received_at": received_at,
        "source": {"gamma": GAMMA, "books": BOOKS},
        "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "events": len(events), "yes_books": len(books),
        "buy_depth_events": sum(row["gross_margin_per_share"] is not None for row in results),
        "sell_depth_events": sum(row["sell_gross_margin_per_share"] is not None for row in results),
        "buy_gross_positive": sum(row["gross_margin_per_share"] is not None and Decimal(row["gross_margin_per_share"]) > 0 for row in results),
        "sell_gross_positive": sum(row["sell_gross_margin_per_share"] is not None and Decimal(row["sell_gross_margin_per_share"]) > 0 for row in results),
        "best_buy_gross_margin_per_share": str(max((Decimal(row["gross_margin_per_share"]) for row in results if row["gross_margin_per_share"] is not None), default=Decimal(0))),
        "best_sell_gross_margin_per_share": str(max((Decimal(row["sell_gross_margin_per_share"]) for row in results if row["sell_gross_margin_per_share"] is not None), default=Decimal(0))),
        "execution_verified": False, "fees_included": False,
        "notes": "Five YES per bracket: buy complete set at asks, or split collateral/convert NO then sell at bids. Books are not an atomic snapshot; multi-leg fill, conversion, fees and exact rules unverified.",
        "results": results,
    }
    summary_path = args.out_dir / f"{args.event_day}-summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if args.csv_out:
        args.csv_out.parent.mkdir(parents=True, exist_ok=True)
        with args.csv_out.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(results[0]) if results else
                                    ["event_id", "slug"])
            writer.writeheader()
            writer.writerows(results)
    print(json.dumps({key: value for key, value in summary.items() if key != "results"}, indent=2))
    print("top_buy_events", sorted((row for row in results if row["gross_margin_per_share"] is not None),
                               key=lambda row: Decimal(row["gross_margin_per_share"]),
                               reverse=True)[:5])
    print("top_sell_events", sorted((row for row in results if row["sell_gross_margin_per_share"] is not None),
                                key=lambda row: Decimal(row["sell_gross_margin_per_share"]),
                                reverse=True)[:5])


if __name__ == "__main__":
    main()
