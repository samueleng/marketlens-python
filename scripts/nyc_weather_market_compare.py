"""Compare 2026 NYC weather forecasts with pre-event indicative CLOB prices.

Historical price points have no depth or ask side. This measures forecasting
quality and disagreement only; no historical trade or profit is implied.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np

from scripts.nyc_weather_forecast_study import (
    event_probabilities, fit, load_events, load_forecasts,
)

MAX_PRICE_AGE_SECONDS = 7200
MIN_PRICE_SUM = 0.85
MAX_PRICE_SUM = 1.15


def as_of_price(points: list[dict], signal_ts: int,
                max_age_seconds: int = MAX_PRICE_AGE_SECONDS) -> tuple[float, int] | None:
    eligible = [point for point in points if int(point["t"]) <= signal_ts]
    if not eligible:
        return None
    latest = max(eligible, key=lambda point: int(point["t"]))
    age = signal_ts - int(latest["t"])
    if age > max_age_seconds or not 0 <= float(latest["p"]) <= 1:
        return None
    return float(latest["p"]), age


def brier(probabilities: list[float], winner_index: int) -> float:
    return sum((value - (index == winner_index)) ** 2
               for index, value in enumerate(probabilities))


def compare(data_dir: Path, forecast_path: Path, price_path: Path) -> tuple[dict, list[dict]]:
    events, _, _ = load_events(data_dir, load_forecasts(forecast_path))
    train = [event for event in events if event["year"] == 2025]
    holdout = [event for event in events if event["year"] == 2026]
    bias, sigma = fit(train)
    price_cache = json.loads(price_path.read_bytes())
    if price_cache["forecast_sha256"] != hashlib.sha256(forecast_path.read_bytes()).hexdigest():
        raise ValueError("Price cache is for a different forecast file")
    reasons: dict[str, int] = {}
    ledger = []
    all_complete_price_differences = []
    for event in holdout:
        raw = price_cache["events"].get(event["ticker"])
        if raw is None:
            reason = "not_collected_or_not_open"
        else:
            if raw["signal_ts"] != int(datetime.fromisoformat(event["signal_time"]).timestamp()):
                raise ValueError(f"Cached signal timestamp changed: {event['ticker']}")
            prices = []
            ages = []
            for bracket in event["brackets"]:
                key = f"{bracket['lo']}:{bracket['hi']}"
                token = raw["tokens_by_bracket"].get(key)
                observation = as_of_price(raw["history"].get(token, []), raw["signal_ts"])
                if observation is None:
                    break
                prices.append(observation[0])
                ages.append(observation[1])
            if len(prices) != len(event["brackets"]):
                reason = "missing_or_stale_bracket_price"
            else:
                model = event_probabilities(event, bias, sigma)
                winner_index = next(index for index, bracket in enumerate(event["brackets"])
                                    if bracket["winner"])
                if sum(prices) > 0:
                    all_complete_price_differences.append(
                        brier(model, winner_index) -
                        brier([price / sum(prices) for price in prices], winner_index))
                reason = ("price_sum_outside_0_85_to_1_15"
                          if not MIN_PRICE_SUM <= sum(prices) <= MAX_PRICE_SUM else None)
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        market = [price / sum(prices) for price in prices]
        model_brier = brier(model, winner_index)
        market_brier = brier(market, winner_index)
        ledger.append({
            "day": event["day"], "ticker": event["ticker"],
            "signal_time": event["signal_time"], "brackets": len(prices),
            "raw_price_sum": sum(prices), "max_price_age_seconds": max(ages),
            "model_win_probability": model[winner_index],
            "market_win_probability_normalized": market[winner_index],
            "model_brier": model_brier, "market_brier": market_brier,
            "model_minus_market_brier": model_brier - market_brier,
            "model_top_correct": int(model.index(max(model)) == winner_index),
            "market_top_correct": int(market.index(max(market)) == winner_index),
            "largest_model_minus_raw_price": max(m - p for m, p in zip(model, prices)),
        })
    differences = np.array([row["model_minus_market_brier"] for row in ledger])
    if len(differences):
        rng = np.random.default_rng(20261210)
        boot = rng.choice(differences, size=(10000, len(differences)), replace=True).mean(axis=1)
        interval = [float(np.quantile(boot, q)) for q in (0.025, 0.975)]
    else:
        interval = None
    report = {
        "forecast_sha256": hashlib.sha256(forecast_path.read_bytes()).hexdigest(),
        "price_cache_sha256": hashlib.sha256(price_path.read_bytes()).hexdigest(),
        "signal": "24 hours before NYC local event-day midnight",
        "price_selection": "last CLOB historical point no later than signal, at most 2 hours old, all brackets; normalize prices only if sum is 0.85 to 1.15",
        "training_events_2025": len(train), "holdout_events_2026_q1": len(holdout),
        "price_cache_events": len(price_cache["events"]),
        "matched_event_groups": len(ledger), "excluded_event_groups": reasons,
        "model_mean_brier": float(np.mean([r["model_brier"] for r in ledger])) if ledger else None,
        "market_mean_brier": float(np.mean([r["market_brier"] for r in ledger])) if ledger else None,
        "model_minus_market_mean_brier": float(np.mean(differences)) if ledger else None,
        "paired_event_bootstrap_95pct_exploratory": interval,
        "month_mean_model_minus_market_brier": {
            month: float(np.mean([row["model_minus_market_brier"] for row in ledger
                                  if row["day"].startswith(month)]))
            for month in sorted({row["day"][:7] for row in ledger})},
        "all_complete_price_events_including_bad_price_sums": len(all_complete_price_differences),
        "all_complete_price_mean_model_minus_market_brier": (
            float(np.mean(all_complete_price_differences))
            if all_complete_price_differences else None),
        "model_top_correct": sum(row["model_top_correct"] for row in ledger),
        "market_top_correct": sum(row["market_top_correct"] for row in ledger),
        "executable_profit_verified": False,
    }
    return report, ledger


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("output/winning-trader-data"))
    parser.add_argument("--forecast", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-ecmwf-ifs025-day3-2025-2026.json"))
    parser.add_argument("--prices", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-prices-2026q1.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("output/sgx-discovery/weather-forecast"))
    args = parser.parse_args()
    report, ledger = compare(args.data, args.forecast, args.prices)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "nyc-market-compare.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (args.out_dir / "nyc-market-compare.csv").open("w", newline="", encoding="utf-8") as stream:
        if ledger:
            writer = csv.DictWriter(stream, fieldnames=list(ledger[0]))
            writer.writeheader()
            writer.writerows(ledger)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
