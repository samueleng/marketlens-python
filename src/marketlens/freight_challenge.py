"""Challenge the Malacca count model with simple, frozen alternatives.

These are retrospective metric forecasts, never market-price or P&L tests.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import statistics
from pathlib import Path

from .kalshi_research.shipping import (_month_bootstrap_gain, _probabilities,
                                        _quantile, _seasonal, _series)


def _lag_bayes(training: list[tuple[dt.date, int]], threshold: int,
               lagged_high: bool) -> float:
    """Estimate P(high today | high 15 days ago) using pre-2025 pairs."""
    from qtmath.level01_probability import bayes_posterior

    by_day = dict(training)
    pairs = [(value > threshold, by_day[day-dt.timedelta(days=15)] > threshold)
             for day, value in training if day-dt.timedelta(days=15) in by_day]
    yes = sum(y for y, _ in pairs)
    no = len(pairs)-yes
    yes_and_z = sum(z == lagged_high for y, z in pairs if y)
    no_and_z = sum(z == lagged_high for y, z in pairs if not y)
    return bayes_posterior((yes+1)/(len(pairs)+2),
                           (yes_and_z+.5)/(yes+1),
                           (no_and_z+.5)/(no+1))


def challenge(db: sqlite3.Connection) -> dict:
    from qtmath.level05_time_series import autocorrelation, adf_test
    values = _series(db, "n_total", "daily")
    training = [(day, value) for day, value in values if day.year <= 2024]
    threshold = _quantile([value for _, value in training], .90)
    rows = []
    for day, actual in values:
        if day.year not in (2025, 2026):
            continue
        # A 14-calendar-day availability assumption; the strict '<' matches
        # the earlier shipping experiment and uses day-15 as last observation.
        available = [(d, v) for d, v in values if d < day-dt.timedelta(days=14)]
        if len(available) < 180:
            continue
        prior = [v for _, v in available]
        seasonal = _seasonal(available, day, "daily")
        if len(seasonal) < 10:
            continue
        base = _probabilities(prior[-56:], seasonal, threshold)
        row = {"date": day.isoformat(), "year": day.year,
               "threshold": threshold, "actual": actual,
               "outcome": int(actual > threshold),
               **base,
               "rolling_28": (sum(v > threshold for v in prior[-28:])+1)/30,
               "rolling_90": (sum(v > threshold for v in prior[-90:])+1)/92,
               "rolling_180": (sum(v > threshold for v in prior[-180:])+1)/182,
               "lagged_last_indicator": (sum(v > threshold for v in prior[-56:])+1)/58,
               "lagged_bayes": _lag_bayes(training, threshold, prior[-1] > threshold)}
        # The lagged indicator alone is deterministic and uncalibrated; keep it
        # as a diagnostic baseline, not a decision probability.
        row["lagged_last_indicator"] = float(prior[-1] > threshold)
        rows.append(row)
    models = ("rolling_empirical", "rolling_28", "rolling_90", "rolling_180",
              "seasonal_empirical", "rolling_poisson", "rolling_negative_binomial",
              "lagged_last_indicator", "lagged_bayes")
    scores = []
    for year in (2025, 2026):
        group = [r for r in rows if r["year"] == year]
        for model in models:
            scores.append({"year": year, "model": model, "days": len(group),
                           "threshold": threshold,
                           "brier": round(statistics.mean((r[model]-r["outcome"])**2
                                                          for r in group), 6),
                           "gain_vs_rolling56_ci95_month_blocks":
                           _month_bootstrap_gain(group, model, "rolling_empirical")})
    train_counts = [value for _, value in training]
    return {"threshold": threshold, "training_dates": [training[0][0].isoformat(),
            training[-1][0].isoformat()], "assumed_publication_lag_days": 14,
            "training_count_diagnostics": {"acf_lag_1": autocorrelation(train_counts, 1),
                                           "acf_lag_15": autocorrelation(train_counts, 15),
                                           "adf_lags_7_descriptive_only": adf_test(train_counts, 7)},
            "scores": scores, "predictions": rows,
            "publication_vintages_verified": False, "matched_market_prices": False,
            "trading_pnl_available": False,
            "holdout_status": "exploratory: both test years inspected previously"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("output/kalshi-research.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("output/sgx-discovery"))
    args = parser.parse_args()
    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row
    try:
        report = challenge(db)
    finally:
        db.close()
    from .sgx_math_research import _write_csv
    args.output.mkdir(parents=True, exist_ok=True)
    _write_csv(args.output/"freight-challenge-ledger.csv", report["predictions"],
               list(report["predictions"][0]))
    (args.output/"freight-challenge.json").write_text(
        json.dumps({k: v for k, v in report.items() if k != "predictions"}, indent=2)+"\n",
        encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "predictions"}))


if __name__ == "__main__":
    main()
