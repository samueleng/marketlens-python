"""Causal NYC temperature-bracket forecast study, without a trading claim.

Fits a two-parameter Normal calibration on 2025 settled city-days and scores
2026 Q1. The ECMWF previous_day3 hourly values were predicted 72 hours before
their valid time, early enough for a decision 24 hours before the local day.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
from scipy.optimize import minimize
from scipy.stats import norm

from scripts.niche_weather_probe import event_date

SERIES = "nyc-daily-weather"
ZONE = ZoneInfo("America/New_York")
RANGE = re.compile(r"(?:between\s+)?(\d+)-(\d+)", re.IGNORECASE)
BELOW = re.compile(r"(\d+)\D*or below", re.IGNORECASE)
HIGHER = re.compile(r"(\d+)\D*or higher", re.IGNORECASE)


def bracket(question: str) -> tuple[int | None, int | None]:
    question = question.replace("–", "-").replace("—", "-")
    if match := RANGE.search(question):
        return int(match.group(1)), int(match.group(2))
    if match := BELOW.search(question):
        return None, int(match.group(1))
    if match := HIGHER.search(question):
        return int(match.group(1)), None
    raise ValueError(f"Unparsed bracket: {question}")


def complete_partition(brackets: list[tuple[int | None, int | None]]) -> bool:
    if len(brackets) < 2:
        return False
    ordered = sorted(brackets, key=lambda pair: -1000 if pair[0] is None else pair[0])
    if ordered[0][0] is not None or ordered[-1][1] is not None:
        return False
    return all(left[1] is not None and right[0] is not None and
               right[0] == left[1] + 1 for left, right in zip(ordered, ordered[1:]))


def bracket_probability(lo: int | None, hi: int | None,
                        mean: float, sigma: float) -> float:
    lower = -math.inf if lo is None else lo - 0.5
    upper = math.inf if hi is None else hi + 0.5
    return float(norm.cdf((upper - mean) / sigma) - norm.cdf((lower - mean) / sigma))


def load_forecasts(path: Path) -> dict[str, float]:
    raw = json.loads(path.read_bytes())
    if (raw.get("timezone") != "America/New_York" or
            raw.get("hourly_units", {}).get("temperature_2m_previous_day3") != "°F"):
        raise ValueError("Forecast file must contain New York local, Fahrenheit day-3 values")
    hourly = raw["hourly"]
    groups: dict[str, list[float]] = defaultdict(list)
    for timestamp, value in zip(hourly["time"], hourly["temperature_2m_previous_day3"], strict=True):
        if value is not None:
            groups[timestamp[:10]].append(float(value))
    return {day: max(values) for day, values in groups.items() if len(values) >= 23}


def load_events(data_dir: Path, forecasts: dict[str, float]) -> tuple[list[dict], dict, list[dict]]:
    db = duckdb.connect()
    query = """
      SELECT e.event_id, e.event_ticker, e.event_start_time, m.question,
             m.outcome_yes, m.market_start_time
      FROM read_parquet(?) e JOIN read_parquet(?) m ON e.event_id=m.event_id
      WHERE e.series_id=?
      ORDER BY e.event_id, m.market_id
    """
    rows = db.execute(query, [str(data_dir / "events.parquet"),
                              str(data_dir / "markets.parquet"), SERIES]).fetchall()
    groups: dict[str, list[tuple]] = defaultdict(list)
    for row in rows:
        groups[row[0]].append(row)
    events = []
    rejected: dict[str, int] = defaultdict(int)
    rejected_details = []
    for event_id, event_rows in groups.items():
        _, ticker, listed_at, *_ = event_rows[0]
        try:
            day = event_date(ticker, listed_at)
            parts = [(bracket(question), outcome_yes, market_start_time)
                     for _, _, _, question, outcome_yes, market_start_time in event_rows]
        except (KeyError, ValueError) as exc:
            rejected["unparsed_date_or_bracket"] += 1
            rejected_details.append({"ticker": ticker, "reason": str(exc)})
            continue
        if day.year not in (2025, 2026) or day.year == 2026 and day.month > 3:
            rejected["outside_study_period"] += 1
            continue
        if any(outcome is None for _, outcome, _ in parts):
            rejected["unsettled"] += 1
            continue
        if sum(bool(outcome) for _, outcome, _ in parts) != 1:
            rejected["not_one_winner"] += 1
            continue
        if not complete_partition([bounds for bounds, _, _ in parts]):
            rejected["not_complete_partition"] += 1
            continue
        if day.isoformat() not in forecasts:
            rejected["missing_forecast"] += 1
            continue
        signal = datetime.combine(day, time.min, tzinfo=ZONE) - timedelta(hours=24)
        events.append({
            "event_id": event_id, "ticker": ticker, "day": day.isoformat(),
            "year": day.year, "forecast_high_f": forecasts[day.isoformat()],
            "signal_time": signal.isoformat(),
            "brackets": [{"lo": bounds[0], "hi": bounds[1],
                          "winner": bool(outcome),
                          "opened_before_signal": market_start_time <= signal}
                         for bounds, outcome, market_start_time in parts],
        })
    events.sort(key=lambda event: (event["day"], event["event_id"]))
    return events, dict(rejected), rejected_details


def event_probabilities(event: dict, bias: float, sigma: float) -> list[float]:
    mean = event["forecast_high_f"] + bias
    return [bracket_probability(row["lo"], row["hi"], mean, sigma)
            for row in event["brackets"]]


def fit(train: list[dict]) -> tuple[float, float]:
    def loss(parameters: list[float]) -> float:
        bias, log_sigma = parameters
        sigma = math.exp(log_sigma)
        total = 0.0
        for event in train:
            probabilities = event_probabilities(event, bias, sigma)
            win_index = next(index for index, row in enumerate(event["brackets"])
                             if row["winner"])
            total -= math.log(max(probabilities[win_index], 1e-12))
        return total

    result = minimize(loss, [0.0, math.log(5.0)], method="L-BFGS-B",
                      bounds=[(-20.0, 20.0), (math.log(0.5), math.log(25.0))])
    if not result.success:
        raise RuntimeError(f"Calibration failed: {result.message}")
    return float(result.x[0]), math.exp(float(result.x[1]))


def score(events: list[dict], bias: float, sigma: float) -> tuple[dict, list[dict]]:
    ledger = []
    for event in events:
        probabilities = event_probabilities(event, bias, sigma)
        winner_index = next(index for index, row in enumerate(event["brackets"])
                            if row["winner"])
        winner = event["brackets"][winner_index]
        ledger.append({
            "day": event["day"], "ticker": event["ticker"],
            "signal_time": event["signal_time"],
            "forecast_high_f": event["forecast_high_f"],
            "winning_bracket": f"{winner['lo']}:{winner['hi']}",
            "winner_probability": probabilities[winner_index],
            "top_bracket_correct": int(probabilities.index(max(probabilities)) == winner_index),
            "brier": sum((probability - float(row["winner"])) ** 2
                         for probability, row in zip(probabilities, event["brackets"], strict=True)),
            "log_loss": -math.log(max(probabilities[winner_index], 1e-12)),
            "brackets_open_before_signal": sum(row["opened_before_signal"] for row in event["brackets"]),
            "brackets_total": len(event["brackets"]),
        })
    if not ledger:
        return {"events": 0}, ledger
    return {
        "events": len(ledger),
        "mean_multiclass_brier": sum(row["brier"] for row in ledger) / len(ledger),
        "mean_log_loss": sum(row["log_loss"] for row in ledger) / len(ledger),
        "top_bracket_accuracy": sum(row["top_bracket_correct"] for row in ledger) / len(ledger),
        "all_brackets_open_before_signal": sum(row["brackets_open_before_signal"] == row["brackets_total"]
                                               for row in ledger),
    }, ledger


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("output/winning-trader-data"))
    parser.add_argument("--forecast", type=Path, default=Path("output/sgx-discovery/weather-forecast/nyc-ecmwf-ifs025-day3-2025-2026.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("output/sgx-discovery/weather-forecast"))
    args = parser.parse_args()
    forecasts = load_forecasts(args.forecast)
    events, rejected, rejected_details = load_events(args.data, forecasts)
    train = [event for event in events if event["year"] == 2025]
    holdout = [event for event in events if event["year"] == 2026]
    bias, sigma = fit(train)
    train_score, train_ledger = score(train, bias, sigma)
    holdout_score, holdout_ledger = score(holdout, bias, sigma)
    report = {
        "source_manifest_sha256": hashlib.sha256((args.data / "manifest.json").read_bytes()).hexdigest(),
        "forecast_sha256": hashlib.sha256(args.forecast.read_bytes()).hexdigest(),
        "forecast_model": "Open-Meteo ECMWF IFS 0.25 degree temperature_2m_previous_day3, KLGA coordinates",
        "signal_rule": "24 hours before NYC local event-day midnight; forecast values predicted 72 hours before each valid hour",
        "calibration": {"bias_f": bias, "sigma_f": sigma, "train_period": "2025"},
        "rejected_event_groups": rejected,
        "rejected_details": rejected_details,
        "training": train_score, "holdout_2026_q1": holdout_score,
        "market_price_comparison": None, "executable_profit_verified": False,
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "nyc-forecast-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (args.out_dir / "nyc-forecast-ledger.csv").open("w", newline="", encoding="utf-8") as stream:
        ledger = train_ledger + holdout_ledger
        writer = csv.DictWriter(stream, fieldnames=list(ledger[0]))
        writer.writeheader()
        writer.writerows(ledger)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
