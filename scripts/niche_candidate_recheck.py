"""Read-only repeat capture and fee screen for a complete-set candidate."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from scripts.weather_complete_set_scan import fetch_books, scan, yes_asset_id

GAMMA_SLUG = "https://gamma-api.polymarket.com/events/slug/"


def sale_proceeds_fee(book: dict, size: Decimal,
                      fee_rate: Decimal) -> tuple[Decimal, Decimal] | None:
    if size <= 0 or fee_rate < 0 or size < Decimal(str(book.get("min_order_size", "0"))):
        return None
    remaining, proceeds, fee = size, Decimal(0), Decimal(0)
    for level in sorted(book.get("bids", []),
                        key=lambda row: Decimal(str(row["price"])), reverse=True):
        price, quantity = Decimal(str(level["price"])), Decimal(str(level["size"]))
        if not Decimal(0) < price < Decimal(1):
            continue
        take = min(remaining, quantity)
        proceeds += take * price
        fee += take * fee_rate * price * (Decimal(1) - price)
        remaining -= take
        if remaining <= 0:
            return proceeds, fee
    return None


def evaluate(raw: dict, size: Decimal, fee_rate: Decimal) -> dict:
    event = raw["event"]
    if (event.get("slug") != raw["slug"] or not event.get("negRisk") or
            len(event.get("markets", [])) != 3 or not event.get("active") or
            event.get("closed") or
            "sports" not in {tag.get("slug") for tag in event.get("tags", [])}):
        raise ValueError("Expected active three-way sports negative-risk event")
    rows = []
    for capture in raw["captures"]:
        books = capture["books"]
        result = scan([event], books, size)[0]
        by_token = {book["asset_id"]: book for book in books}
        sales = [sale_proceeds_fee(by_token[yes_asset_id(market)], size, fee_rate)
                 for market in event["markets"]]
        if any(sale is None for sale in sales):
            fee, net, max_rebate_net = None, None, None
        else:
            proceeds = sum((sale[0] for sale in sales), Decimal(0))
            total_fee = sum((sale[1] for sale in sales), Decimal(0))
            if result["sell_proceeds_per_share"] is not None and proceeds / size != Decimal(result["sell_proceeds_per_share"]):
                raise ValueError("Fee walk disagrees with book proceeds")
            fee = str(total_fee / size)
            net = str((proceeds - total_fee) / size - Decimal(1))
            max_rebate_net = str((proceeds - total_fee * Decimal("0.40")) / size - Decimal(1))
        rows.append({"received_at": capture["received_at"],
                     "gross_sell_proceeds_per_share": result["sell_proceeds_per_share"],
                     "gross_margin_per_share": result["sell_gross_margin_per_share"],
                     "estimated_taker_fee_per_share": fee,
                     "estimated_net_margin_per_share_before_conversion": net,
                     "net_margin_with_60pct_fee_rebate_before_conversion": max_rebate_net,
                     "min_book_timestamp_ms": result["min_book_timestamp_ms"],
                     "max_book_timestamp_ms": result["max_book_timestamp_ms"],
                     "book_timestamp_span_seconds": (
                         (result["max_book_timestamp_ms"] - result["min_book_timestamp_ms"]) / 1000
                         if result["min_book_timestamp_ms"] is not None else None)})
    return {"slug": raw["slug"], "size": str(size), "sports_taker_fee_rate_assumed": str(fee_rate),
            "max_published_taker_rebate_sensitivity": "60% of fees",
            "captures": rows, "rules_complete_partition_manually_verified": False,
            "conversion_cost_included": False, "fills_proven": False,
            "orders_sent": 0, "executable_profit_verified": False}


def capture(slug: str, out_dir: Path, delay_seconds: float) -> Path:
    if not 0 <= delay_seconds <= 30:
        raise ValueError("Delay must be 0 to 30 seconds")
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    response = session.get(GAMMA_SLUG + slug, timeout=30)
    response.raise_for_status()
    event = response.json()
    tokens = [yes_asset_id(market) for market in event.get("markets", [])]
    if not tokens or any(token is None for token in tokens):
        raise ValueError("Missing YES tokens")
    captures = []
    for index in range(2):
        books = fetch_books(session, tokens)
        captures.append({"received_at": datetime.now(timezone.utc).isoformat(), "books": books})
        if index == 0:
            time.sleep(delay_seconds)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / f"{slug}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    raw_path.write_text(json.dumps({"slug": slug, "event": event, "captures": captures},
                                   separators=(",", ":")) + "\n", encoding="utf-8")
    return raw_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("slug", nargs="?", default="lal-dep-bil-2026-12-13")
    parser.add_argument("--size", type=Decimal, default=Decimal(5))
    parser.add_argument("--fee-rate", type=Decimal, default=Decimal("0.05"))
    parser.add_argument("--delay-seconds", type=float, default=2)
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/niche-complete-set"))
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    raw_path = args.raw if args.raw else capture(args.slug, args.out_dir, args.delay_seconds)
    raw = json.loads(raw_path.read_bytes())
    result = evaluate(raw, args.size, args.fee_rate)
    result.update({"raw_snapshot_path": str(raw_path),
                   "raw_snapshot_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()})
    (args.out_dir / "niche-candidate-recheck.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
