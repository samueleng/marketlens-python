"""Predeclared retrospective PortWatch count models; no market P&L."""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import random
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from .portwatch import PORTID, poisson_exceed

FIELDS = ("n_total", "n_tanker", "n_container", "n_dry_bulk")
QUANTILES = (.25, .50, .75, .90)
LAG_DAYS = 14  # Sensitivity assumption; historic publication vintages are absent.
SPECIFICATION = {
    "training_cutoff_for_2025": "2024-12-31",
    "threshold_quantiles": QUANTILES,
    "streams": FIELDS,
    "horizons": ("daily", "weekly"),
    "models": ("training_constant", "seasonal_empirical", "rolling_empirical", "rolling_poisson", "rolling_negative_binomial"),
    "primary_comparison": "total daily q90: rolling_negative_binomial versus seasonal_empirical",
    "publication_lag_assumption_days": LAG_DAYS,
    "qualification_rule": "requires verified historical publication vintages, full 12-month evaluation, then independent confirmation",
}


def _quantile(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[int((len(ordered)-1)*q)]


def negative_binomial_exceed(mean: float, variance: float, threshold: int) -> float:
    if mean < 0 or variance < 0 or threshold < 0:
        raise ValueError("invalid count distribution")
    if mean == 0:
        return 0.0
    if variance <= mean:
        return poisson_exceed(mean, threshold)
    shape = mean*mean/(variance-mean)
    prob = shape/(shape+mean)
    log_p = math.log(prob)
    log_q = math.log1p(-prob)
    cdf = 0.0
    for k in range(threshold+1):
        log_mass = (math.lgamma(k+shape)-math.lgamma(shape)-math.lgamma(k+1)
                    +shape*log_p+k*log_q)
        cdf += math.exp(log_mass)
    return max(0.0, min(1.0, 1-cdf))


def _series(db: sqlite3.Connection, field: str, horizon: str) -> list[tuple[dt.date, int]]:
    if field not in FIELDS or horizon not in ("daily", "weekly"):
        raise ValueError("unsupported stream")
    rows = [(dt.date.fromisoformat(r["observed_date"]), int(r[field]))
            for r in db.execute(f"SELECT observed_date,{field} FROM portwatch_daily WHERE portid=? AND {field} IS NOT NULL ORDER BY observed_date", (PORTID,))]
    if horizon == "daily":
        return rows
    grouped = defaultdict(list)
    for day, value in rows:
        grouped[day-dt.timedelta(days=day.weekday())].append((day, value))
    return [(monday, sum(v for _, v in group)) for monday, group in sorted(grouped.items())
            if len(group) == 7 and {d.weekday() for d, _ in group} == set(range(7))]


def _seasonal(history: list[tuple[dt.date, int]], target: dt.date, horizon: str) -> list[int]:
    window = 21 if horizon == "daily" else 3
    period = 365.25 if horizon == "daily" else 52.18
    def offset(day: dt.date) -> int:
        return day.timetuple().tm_yday if horizon == "daily" else day.isocalendar().week
    target_offset = offset(target)
    out = []
    for day, value in history:
        if day.year >= target.year:
            continue
        diff = abs(offset(day)-target_offset)
        if min(diff, abs(period-diff)) <= window:
            out.append(value)
    return out


def _probabilities(history: list[int], seasonal: list[int], threshold: int) -> dict[str, float]:
    mean = statistics.mean(history)
    variance = statistics.variance(history) if len(history) > 1 else mean
    poisson = poisson_exceed(mean, threshold) if mean > 0 else 0.0
    return {
        "seasonal_empirical": (sum(v > threshold for v in seasonal)+1)/(len(seasonal)+2),
        "rolling_empirical": (sum(v > threshold for v in history)+1)/(len(history)+2),
        "rolling_poisson": poisson,
        "rolling_negative_binomial": negative_binomial_exceed(mean, variance, threshold),
    }


def _calibration(rows: list[dict], model: str) -> list[dict]:
    bins = []
    for low in (0, .2, .4, .6, .8):
        group = [r for r in rows if low <= r[model] < low+.2 or (low == .8 and r[model] == 1)]
        if group:
            bins.append({"range": [low, round(low+.2, 1)], "n": len(group),
                         "forecast": statistics.mean(r[model] for r in group),
                         "observed": statistics.mean(r["outcome"] for r in group)})
    return bins


def _month_bootstrap_gain(rows: list[dict], model: str, baseline: str, seed: int = 71) -> list[float]:
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["date"][:7]].append(row)
    gains = [statistics.mean((r[baseline]-r["outcome"])**2-(r[model]-r["outcome"])**2
                             for r in group) for group in grouped.values()]
    rng = random.Random(seed)
    boot = sorted(statistics.mean(rng.choices(gains, k=len(gains))) for _ in range(2000))
    return [boot[50], boot[1950]]


def evaluate_shipping(db: sqlite3.Connection, *, test_year: int,
                      lag_days: int = LAG_DAYS) -> dict:
    if lag_days < 0:
        raise ValueError("publication lag")
    results = []
    predictions = []
    for field in FIELDS:
        for horizon in ("daily", "weekly"):
            values = _series(db, field, horizon)
            # Freeze the target at the 2019-2024 development distribution so
            # exploratory 2025 outcomes cannot move the 2026 confirmation bar.
            training = [v for day, v in values if day.year <= 2024]
            test = [(d, v) for d, v in values if d.year == test_year]
            if len(training) < (365 if horizon == "daily" else 52) or not test:
                results.append({"field": field, "horizon": horizon,
                                "status": "insufficient_training_or_test_data"})
                continue
            thresholds = {f"q{round(q*100)}": _quantile(training, q) for q in QUANTILES}
            training_count_mean = statistics.mean(training)
            full_predictions = []
            for day, actual in test:
                cutoff = day-dt.timedelta(days=lag_days)
                available = [(d, v) for d, v in values if d < cutoff]
                rolling = [v for _, v in available[-(56 if horizon == "daily" else 12):]]
                seasonal = _seasonal(available, day, horizon)
                if len(rolling) < (40 if horizon == "daily" else 8) or len(seasonal) < 10:
                    continue
                count_forecasts = {"seasonal_empirical": statistics.mean(seasonal),
                                   "rolling_empirical": statistics.mean(rolling),
                                   "rolling_poisson": statistics.mean(rolling),
                                   "rolling_negative_binomial": statistics.mean(rolling)}
                for label, threshold in thresholds.items():
                    probs = _probabilities(rolling, seasonal, threshold)
                    probs["training_constant"] = (sum(v > threshold for v in training)+1)/(len(training)+2)
                    row = {"field": field, "horizon": horizon, "date": day.isoformat(),
                           "threshold_label": label, "threshold": threshold,
                           "actual": actual, "outcome": int(actual > threshold),
                           "lag_days_assumed": lag_days, **probs,
                           **{f"{k}_count": v for k, v in count_forecasts.items()}}
                    row["training_constant_count"] = training_count_mean
                    full_predictions.append(row)
                    predictions.append(row)
            for label, threshold in thresholds.items():
                rows = [r for r in full_predictions if r["threshold_label"] == label]
                if not rows:
                    continue
                models = {}
                for model in SPECIFICATION["models"]:
                    models[model] = {
                        "brier": statistics.mean((r[model]-r["outcome"])**2 for r in rows),
                        "mae": statistics.mean(abs(r[f"{model}_count"]-r["actual"]) for r in rows),
                        "calibration": _calibration(rows, model),
                        "brier_gain_vs_seasonal_ci95_month_blocks":
                        _month_bootstrap_gain(rows, model, "seasonal_empirical"),
                    }
                results.append({"field": field, "horizon": horizon, "threshold_label": label,
                                "threshold": threshold, "training_observations": len(training),
                                "test_observations": len(rows),
                                "test_positive_rate": statistics.mean(r["outcome"] for r in rows),
                                "models": models,
                                "status": "retrospective_only_unverified_publication_vintages"})
    return {"specification": SPECIFICATION, "test_year": test_year,
            "results": results, "predictions": predictions,
            "market_prices_matched": False, "execution_supported_profit": False,
            "decision": "DATA BLOCKED",
            "reason": "PortWatch has no historic publication/revision vintages and no matching Malacca market-price history."}


def save_shipping(path: str | Path, result: dict) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    (path/"report.json").write_text(json.dumps({k: v for k, v in result.items() if k != "predictions"}, indent=2)+"\n", encoding="utf-8")
    rows = result["predictions"]
    with (path/"predictions.csv").open("w", newline="", encoding="utf-8") as file:
        if rows:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
