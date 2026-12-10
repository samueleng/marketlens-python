"""Read-only stratified screen of niche multi-outcome Polymarket order books.

Negative-risk and visible outcomes are discovery filters, not payoff proofs.
Any positive row requires manual review of augmented outcomes and exact rules.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

from scripts.weather_complete_set_scan import fetch_books, scan, yes_asset_id

GAMMA = "https://gamma-api.polymarket.com/events"
VOLUME_STRATA = ((100, 1000), (1000, 10000), (10000, 100000), (100000, 1000000))


def is_future(event: dict, captured_at: datetime) -> bool:
    stamp = event.get("endDate")
    if not stamp:
        return False
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")) > captured_at


def eligible_metadata(event: dict, captured_at: datetime) -> bool:
    markets = event.get("markets", [])
    return (bool(event.get("negRisk")) and 3 <= len(markets) <= 20
            and event.get("active") and not event.get("closed")
            and is_future(event, captured_at)
            and all(market.get("active") and not market.get("closed")
                    and market.get("enableOrderBook") and yes_asset_id(market)
                    for market in markets))


def collect(out_dir: Path, size: Decimal = Decimal(5), tag_slug: str | None = None) -> Path:
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    pages = []
    seen: set[str] = set()
    selected = []
    for lower, upper in VOLUME_STRATA:
        params = {"active": "true", "closed": "false", "limit": 100, "offset": 0,
                  "order": "volume", "ascending": "true", "volume_min": lower,
                  "volume_max": upper}
        if tag_slug:
            params["tag_slug"] = tag_slug
        response = session.get(GAMMA, params=params, timeout=45)
        response.raise_for_status()
        events = response.json()
        if not isinstance(events, list):
            raise ValueError("Gamma events response is not a list")
        received_at = datetime.now(timezone.utc)
        pages.append({"url": response.url, "received_at": received_at.isoformat(),
                      "events": events})
        for event in events:
            key = str(event.get("id"))
            if key in seen:
                continue
            seen.add(key)
            if eligible_metadata(event, received_at):
                selected.append(event)
    tokens = list(dict.fromkeys(yes_asset_id(market) for event in selected
                                for market in event["markets"]))
    books = fetch_books(session, tokens) if tokens else []
    books_received_at = datetime.now(timezone.utc).isoformat()
    snapshot = {"size": str(size), "tag_slug": tag_slug, "pages": pages,
                "selected_ids": [event["id"] for event in selected],
                "books": books, "books_received_at": books_received_at}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"niche-sweep-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.json.gz"
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as stream:
        json.dump(snapshot, stream, separators=(",", ":"))
    return path


def evaluate(path: Path, size: Decimal) -> tuple[dict, list[dict]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        raw = json.load(stream)
    by_id = {event["id"]: event for page in raw["pages"] for event in page["events"]}
    selected = [by_id[event_id] for event_id in raw["selected_ids"]]
    rows = scan(selected, raw["books"], size)
    for row, event in zip(rows, selected, strict=True):
        row.update({"title": event.get("title"), "endDate": event.get("endDate"),
                    "volume": event.get("volume"), "negRiskAugmented": event.get("negRiskAugmented")})
    positives = [row for row in rows if
                 (row["gross_margin_per_share"] is not None and
                  Decimal(row["gross_margin_per_share"]) > 0) or
                 (row["sell_gross_margin_per_share"] is not None and
                  Decimal(row["sell_gross_margin_per_share"]) > 0)]
    ranked = sorted(positives, key=lambda row: max(
        Decimal(row["gross_margin_per_share"] or "-100"),
        Decimal(row["sell_gross_margin_per_share"] or "-100")), reverse=True)
    report = {
        "selection": "first 100 active open events by ascending volume in each of four bands: 100-1k, 1k-10k, 10k-100k, 100k-1m",
        "tag_slug": raw.get("tag_slug"),
        "sampled_event_rows": sum(len(page["events"]) for page in raw["pages"]),
        "unique_sampled_events": len(by_id), "selected_event_groups": len(selected),
        "selected_yes_tokens": len({yes_asset_id(market) for event in selected
                                    for market in event["markets"]}),
        "books_received": len(raw["books"]), "books_received_at": raw["books_received_at"],
        "screened_size_per_leg": str(size),
        "rows_with_complete_buy_depth": sum(row["cost_per_share"] is not None for row in rows),
        "rows_with_complete_sell_depth": sum(row["sell_proceeds_per_share"] is not None for row in rows),
        "gross_positive_rows": len(positives),
        "positive_candidates": [{key: row[key] for key in (
            "slug", "title", "outcomes", "volume", "negRiskAugmented",
            "cost_per_share", "gross_margin_per_share", "sell_proceeds_per_share",
            "sell_gross_margin_per_share")} for row in ranked[:20]],
        "snapshot_path": str(path), "snapshot_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "fees_included": False, "payoff_completeness_verified": False,
        "executable_profit_verified": False,
    }
    return report, rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=Decimal, default=Decimal(5))
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/niche-complete-set"))
    parser.add_argument("--raw", type=Path, help="Re-score an existing compressed capture")
    parser.add_argument("--tag-slug", type=str, help="Filter Gamma event listing by tag")
    args = parser.parse_args()
    raw_path = args.raw if args.raw else collect(args.out_dir, args.size, args.tag_slug)
    report, rows = evaluate(raw_path, args.size)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "niche-sweep-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if rows:
        with (args.out_dir / "niche-sweep-ledger.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
