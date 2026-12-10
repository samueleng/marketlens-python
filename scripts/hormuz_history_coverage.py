"""Audit fixed-signal price-history coverage for the closed Hormuz series.

Historical prices are observations, not executable bids/asks. This script makes
no trading or profitability claim.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

SERIES_ID = 11301
CUTOFF_UTC = datetime(2026, 12, 10, tzinfo=timezone.utc)
GAMMA_URL = "https://gamma-api.polymarket.com/events"
PRICE_URL = "https://data-api.polymarket.com/v2/prices-history"
TARGET = re.compile(r"\bon ([A-Z][a-z]+ \d{1,2})(?:, 2026)?\?")
HORIZONS = (7, 1)


def signal_time(question: str, days_before: int) -> int:
    """Freeze at 00:00 UTC before the target calendar date in the question."""
    match = TARGET.search(question)
    if match is None:
        raise ValueError(f"Target date absent from question: {question}")
    target = datetime.strptime(match.group(1) + " 2026", "%B %d %Y").replace(tzinfo=timezone.utc)
    return int((target - timedelta(days=days_before)).timestamp())


def eligible_market(event: dict, market: dict) -> bool:
    outcomes = json.loads(market.get("outcomes") or "[]")
    prices = json.loads(market.get("outcomePrices") or "[]")
    tokens = json.loads(market.get("clobTokenIds") or "[]")
    return (event.get("closed") is True and market.get("closed") is True
            and outcomes == ["Yes", "No"] and len(tokens) == 2
            and len(prices) == 2 and set(prices) == {"0", "1"})


def closed_by_cutoff(event: dict) -> bool:
    closed_time = event.get("closedTime")
    return (event.get("closed") is True and closed_time is not None
            and datetime.fromisoformat(closed_time.replace("Z", "+00:00")) <= CUTOFF_UTC)


def select_point(payload: dict, signal_ts: int) -> dict | None:
    points = payload.get("data", [])
    if len(points) > 1:
        raise ValueError("as_of returned more than one point")
    if not points:
        return None
    point = points[0]
    timestamp = int(point["timestamp"])
    if timestamp > signal_ts or int(point["resolution_seconds"]) == 0:
        raise ValueError("Future or settlement point in pre-event signal")
    return {"timestamp": timestamp, "price": float(point["price"]),
            "resolution_seconds": int(point["resolution_seconds"]),
            "age_hours": round((signal_ts - timestamp) / 3600, 3)}


def fetch_point(token_id: str, signal_ts: int) -> dict:
    response = requests.get(PRICE_URL, params={"token_id": token_id, "as_of": signal_ts},
                            headers={"User-Agent": "MarketLensResearch/0.1 public-readonly"},
                            timeout=30)
    response.raise_for_status()
    payload = response.json()
    return {"payload": payload, "point": select_point(payload, signal_ts)}


def indicative_market_scores(rows: list[dict], horizon: int) -> dict:
    """Score only complete, recently observed event distributions."""
    by_event: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if row["horizon_days"] == horizon:
            by_event[row["event_slug"]].append(row)
    scored = []
    for slug, subset in sorted(by_event.items()):
        if (not all(row["observed_within_24h"] for row in subset)
                or sum(row["resolved_yes"] for row in subset) != 1):
            continue
        total = sum(row["price_point"]["price"] for row in subset)
        if total <= 0:
            continue
        probabilities = [row["price_point"]["price"] / total for row in subset]
        winner_p = next(prob for prob, row in zip(probabilities, subset) if row["resolved_yes"])
        scored.append({"event_slug": slug, "market_count": len(subset),
                       "raw_price_sum": round(total, 6),
                       "winner_normalized_price": round(winner_p, 6),
                       "multiclass_brier": round(sum((prob - int(row["resolved_yes"])) ** 2
                                                       for prob, row in zip(probabilities, subset)), 6),
                       "log_loss": round(-math.log(max(winner_p, 1e-12)), 6)})
    return {"events_scored": len(scored),
            "mean_multiclass_brier": round(sum(row["multiclass_brier"] for row in scored) / len(scored), 6)
            if scored else None,
            "mean_log_loss": round(sum(row["log_loss"] for row in scored) / len(scored), 6)
            if scored else None,
            "events": scored}


def audit(out_dir: Path, workers: int = 4) -> dict:
    response = requests.get(GAMMA_URL, params={"series_id": SERIES_ID, "limit": 100},
                            headers={"User-Agent": "MarketLensResearch/0.1 public-readonly"},
                            timeout=30)
    response.raise_for_status()
    events = response.json()
    if len(events) < 12:
        raise ValueError("Unexpectedly short Hormuz event series")
    jobs = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for event in events:
            if not closed_by_cutoff(event):
                continue
            for market in event.get("markets", []):
                if not eligible_market(event, market):
                    continue
                token = json.loads(market["clobTokenIds"])[0]
                for horizon in HORIZONS:
                    ts = signal_time(market["question"], horizon)
                    jobs[pool.submit(fetch_point, token, ts)] = (event, market, horizon, ts)
        rows = []
        raw_queries = []
        for future in as_completed(jobs):
            event, market, horizon, ts = jobs[future]
            result = future.result()
            point = result["point"]
            row = {"event_id": event["id"], "event_slug": event["slug"],
                   "market_id": market["id"], "market_title": market["groupItemTitle"],
                   "question": market["question"], "horizon_days": horizon,
                   "signal_ts": ts, "signal_utc": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
                   "rule_sha256": hashlib.sha256(event["description"].encode()).hexdigest(),
                   "price_point": point,
                   "resolved_yes": json.loads(market["outcomePrices"])[0] == "1",
                   "observed_within_24h": point is not None and point["age_hours"] <= 24,
                   "execution_verified": False}
            rows.append(row)
            raw_queries.append({"event_id": event["id"], "market_id": market["id"],
                                "horizon_days": horizon, "signal_ts": ts,
                                "response": result["payload"]})
    rows.sort(key=lambda row: (row["signal_ts"], row["event_id"], row["market_id"]))
    raw_queries.sort(key=lambda row: (row["signal_ts"], row["event_id"], row["market_id"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / "hormuz-history-raw.json"
    raw_path.write_text(json.dumps({"events": events, "queries": raw_queries}, separators=(",", ":")) + "\n",
                        encoding="utf-8")
    closed = [event for event in events if closed_by_cutoff(event)]
    report = {"series_id": SERIES_ID, "closed_as_of_utc": CUTOFF_UTC.isoformat(),
              "closed_events": len(closed),
              "distinct_description_hashes": len({hashlib.sha256(e["description"].encode()).hexdigest() for e in closed}),
              "eligible_markets": len(rows) // len(HORIZONS), "horizons_days": list(HORIZONS),
              "rows": rows, "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
              "raw_path": str(raw_path), "historical_order_book_depth_in_this_api": False,
              "executability_verified": False, "forecast_edge_tested": False}
    for horizon in HORIZONS:
        subset = [row for row in rows if row["horizon_days"] == horizon]
        report[f"horizon_{horizon}d"] = {
            "markets": len(subset),
            "any_price_point": sum(row["price_point"] is not None for row in subset),
            "observed_within_24h": sum(row["observed_within_24h"] for row in subset),
            "events_with_any_price": len({row["event_id"] for row in subset if row["price_point"]}),
            "events_with_fresh_price": len({row["event_id"] for row in subset if row["observed_within_24h"]}),
        }
        report[f"horizon_{horizon}d"]["indicative_market_score"] = indicative_market_scores(rows, horizon)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=Path("output/sgx-discovery/hormuz-history"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/sgx-discovery"))
    args = parser.parse_args()
    report = audit(args.out_dir)
    (args.out_dir / "coverage.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {key: value for key, value in report.items() if key != "rows"}
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "hormuz-history-coverage.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    with (args.report_dir / "hormuz-history-coverage.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["event_id", "event_slug", "market_id", "market_title",
                                                  "question", "horizon_days", "signal_ts", "signal_utc",
                                                  "rule_sha256", "price_timestamp", "price", "resolution_seconds",
                                                  "price_age_hours", "resolved_yes", "observed_within_24h",
                                                  "execution_verified"])
        writer.writeheader()
        for row in report["rows"]:
            point = row["price_point"] or {}
            writer.writerow({"event_id": row["event_id"], "event_slug": row["event_slug"],
                             "market_id": row["market_id"], "market_title": row["market_title"],
                             "question": row["question"], "horizon_days": row["horizon_days"],
                             "signal_ts": row["signal_ts"], "signal_utc": row["signal_utc"],
                             "rule_sha256": row["rule_sha256"],
                             "price_timestamp": point.get("timestamp"), "price": point.get("price"),
                             "resolution_seconds": point.get("resolution_seconds"),
                             "price_age_hours": point.get("age_hours"),
                             "resolved_yes": row["resolved_yes"],
                             "observed_within_24h": row["observed_within_24h"],
                             "execution_verified": False})
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
