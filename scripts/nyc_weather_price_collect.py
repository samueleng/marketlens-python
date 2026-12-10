"""Collect read-only historical CLOB price points for NYC weather holdout days.

Prices are indicative history, not executable historical asks. Every requested
event must have all its brackets open at the frozen signal time; each response
is cached locally so an interrupted collection can resume without repeating it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.nyc_weather_forecast_study import bracket, load_events, load_forecasts
from scripts.weather_complete_set_scan import yes_asset_id

HISTORY_URL = "https://clob.polymarket.com/batch-prices-history"


def collect(data_dir: Path, forecast_path: Path, gamma_path: Path, cache_path: Path) -> dict:
    events, _, _ = load_events(data_dir, load_forecasts(forecast_path))
    gamma = {event["slug"]: event for event in json.loads(gamma_path.read_bytes())}
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {
        "source": HISTORY_URL,
        "gamma_sha256": hashlib.sha256(gamma_path.read_bytes()).hexdigest(),
        "forecast_sha256": hashlib.sha256(forecast_path.read_bytes()).hexdigest(),
        "parameters": {"fidelity_minutes": 60, "lookback_hours": 3,
                       "signal": "24h before local event-day midnight"},
        "events": {},
    }
    if cache["gamma_sha256"] != hashlib.sha256(gamma_path.read_bytes()).hexdigest():
        raise ValueError("Gamma input changed; use a new cache path")
    if cache["forecast_sha256"] != hashlib.sha256(forecast_path.read_bytes()).hexdigest():
        raise ValueError("Forecast input changed; use a new cache path")
    if cache["parameters"] != {"fidelity_minutes": 60, "lookback_hours": 3,
                               "signal": "24h before local event-day midnight"}:
        raise ValueError("Collection parameters changed; use a new cache path")
    session = requests.Session()
    eligible = []
    for event in events:
        if event["year"] != 2026 or event["ticker"] not in gamma:
            continue
        if not all(row["opened_before_signal"] for row in event["brackets"]):
            continue
        remote = gamma[event["ticker"]]
        local_brackets = {(row["lo"], row["hi"]) for row in event["brackets"]}
        remote_brackets = {bracket(market["question"]) for market in remote["markets"]}
        if local_brackets != remote_brackets:
            raise ValueError(f"Gamma bracket mismatch: {event['ticker']}")
        tokens = {f"{lo}:{hi}": yes_asset_id(market)
                  for market in remote["markets"]
                  for lo, hi in [bracket(market["question"])]}
        if any(token is None for token in tokens.values()) or len(tokens) > 20:
            raise ValueError(f"Missing tokens or too many brackets: {event['ticker']}")
        eligible.append((event, tokens))
    for index, (event, tokens) in enumerate(eligible, start=1):
        slug = event["ticker"]
        if slug in cache["events"]:
            continue
        signal_ts = int(datetime.fromisoformat(event["signal_time"]).timestamp())
        payload = {"markets": list(tokens.values()), "start_ts": signal_ts - 10800,
                   "end_ts": signal_ts + 1, "fidelity": 60}
        for attempt in range(4):
            try:
                response = session.post(HISTORY_URL, json=payload, timeout=30)
                response.raise_for_status()
                body = response.json()
                if not isinstance(body.get("history"), dict):
                    raise ValueError("CLOB response has no history object")
                break
            except (requests.RequestException, ValueError):
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        cache["events"][slug] = {
            "signal_ts": signal_ts,
            "received_at": datetime.now(timezone.utc).isoformat(),
            "tokens_by_bracket": tokens,
            "history": body["history"],
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, separators=(",", ":")) + "\n", encoding="utf-8")
        if index % 10 == 0 or index == len(eligible):
            print(f"collected {index}/{len(eligible)}", flush=True)
        time.sleep(0.1)
    return {"eligible": len(eligible), "cached": len(cache["events"]),
            "cache_sha256": hashlib.sha256(cache_path.read_bytes()).hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("output/winning-trader-data"))
    parser.add_argument("--forecast", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-ecmwf-ifs025-day3-2025-2026.json"))
    parser.add_argument("--gamma", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-gamma-2026q1.json"))
    parser.add_argument("--cache", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-prices-2026q1.json"))
    args = parser.parse_args()
    print(json.dumps(collect(args.data, args.forecast, args.gamma, args.cache), indent=2))


if __name__ == "__main__":
    main()
