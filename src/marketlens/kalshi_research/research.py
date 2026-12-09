"""Frozen, transparent CPI baselines and evidence-labelled scenario reports."""
from __future__ import annotations

import csv
import json
import math
import random
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from .collect import epoch
from .execution import DEFAULT_SCENARIOS, Quote, Signal, passive_fill_evidence, pricing_study, run_scenario


def wilson(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    if trials == 0:
        return (0.0, 1.0)
    p = successes / trials
    d = 1 + z*z/trials
    center = (p+z*z/(2*trials))/d
    width = z*math.sqrt(p*(1-p)/trials+z*z/(4*trials*trials))/d
    return max(0.0, center-width), min(1.0, center+width)


def grouped_interval(rows: list[dict], key: str, *, seed: int = 7, samples: int = 2000) -> dict:
    by_event = defaultdict(list)
    for row in rows:
        by_event[row["event_ticker"]].append(row[key])
    event_means = [statistics.mean(v) for v in by_event.values()]
    if not event_means:
        return {"event_mean": None, "ci95": None, "independent_events": 0}
    rng = random.Random(seed)
    boots = sorted(statistics.mean(rng.choices(event_means, k=len(event_means))) for _ in range(samples))
    return {"event_mean": statistics.mean(event_means),
            "ci95": [boots[int(.025*samples)], boots[int(.975*samples)]],
            "independent_events": len(event_means)}


def _quotes(db: sqlite3.Connection, ticker: str) -> list[Quote]:
    return [Quote(ticker, int(r["end_ts"]),
                  float(r["yes_bid"]) if r["yes_bid"] is not None else None,
                  float(r["yes_ask"]) if r["yes_ask"] is not None else None)
            for r in db.execute("SELECT * FROM candles WHERE ticker=? AND period_minutes=1 ORDER BY end_ts", (ticker,))]


def _prior_outcomes(db: sqlite3.Connection, market: dict, decision_ts: int) -> tuple[int, int]:
    """Only earlier settled identical strike markets, never revised external releases."""
    strike = market.get("floor_strike")
    strike_type = market.get("strike_type")
    if strike is None or strike_type != "greater":
        return 0, 0
    outcomes = {}
    for row in db.execute("SELECT event_ticker,settlement_ts,result,raw_json FROM markets WHERE series_ticker='KXCPI' AND result IN ('yes','no')"):
        settled = epoch(row["settlement_ts"])
        if settled is None or settled >= decision_ts or row["event_ticker"] == market["event_ticker"]:
            continue
        past = json.loads(row["raw_json"])
        if past.get("floor_strike") != strike or past.get("strike_type") != strike_type:
            continue
        outcomes[row["event_ticker"]] = row["result"]
    return sum(x == "yes" for x in outcomes.values()), len(outcomes)


def evaluate_cpi(db: sqlite3.Connection, year: int, *, window_seconds: int = 3600,
                 preclose_buffer_seconds: int = 300, min_training_events: int = 8,
                 order_sizes: tuple[int, ...] = (1, 10, 50, 100),
                 capital_levels: tuple[int, ...] = (1000, 10000)) -> dict:
    """Predefined rules; do not tune on the reported year."""
    markets = db.execute("SELECT * FROM markets WHERE series_ticker='KXCPI' AND substr(settlement_ts,1,4)=? AND result IN ('yes','no') ORDER BY settlement_ts,ticker", (str(year),)).fetchall()
    scores = []
    studies = []
    signals_by_size = {size: [] for size in order_sizes}
    passive = []
    market_map = {}
    quote_map = {}
    skipped = defaultdict(int)
    for row in markets:
        ticker = row["ticker"]
        scope = db.execute("SELECT * FROM sample_scope WHERE ticker=?", (ticker,)).fetchone()
        if scope is None or scope["selection"] == "top-volume-audit" or not scope["candles_complete"]:
            skipped["not_preselected_complete_minute_data"] += 1
            continue
        meta = json.loads(row["raw_json"])
        close = epoch(row["close_time"])
        settled = epoch(row["settlement_ts"])
        if close is None or settled is None:
            skipped["missing_close_or_settlement"] += 1
            continue
        window_open = close-window_seconds
        window_end = close-preclose_buffer_seconds
        quotes = _quotes(db, ticker)
        eligible = [q for q in quotes if q.valid and window_open <= q.end_ts <= window_end]
        if not eligible:
            skipped["no_point_in_time_quote"] += 1
            continue
        # First valid observation after the predefined window opens. At that instant
        # it is selectable without knowing any later quote or the event's result.
        observed = eligible[0]
        prior_yes, prior_n = _prior_outcomes(db, meta, observed.end_ts)
        if prior_n < min_training_events:
            skipped["insufficient_exact_strike_history"] += 1
            continue
        base_p = (prior_yes+1)/(prior_n+2)
        lower, upper = wilson(prior_yes, prior_n)
        market_p = (observed.yes_bid+observed.yes_ask)/2  # scoring only
        outcome = int(row["result"] == "yes")
        scores.append({"ticker": ticker, "event_ticker": row["event_ticker"],
                       "decision_ts": observed.end_ts, "outcome_yes": outcome,
                       "training_events": prior_n, "market_probability": market_p,
                       "base_probability": base_p, "market_brier": (market_p-outcome)**2,
                       "base_brier": (base_p-outcome)**2,
                       "brier_improvement": (market_p-outcome)**2-(base_p-outcome)**2})
        market_map[ticker] = {"ticker": ticker, "event_ticker": row["event_ticker"],
                              "close_ts": close, "settlement_ts": settled, "result": row["result"],
                              "tick_size": max((float(r["step"]) for r in meta.get("price_ranges", [])
                                                if r.get("step")), default=.01)}
        quote_map[ticker] = quotes
        for side in ("yes", "no"):
            signal = Signal(ticker, row["event_ticker"], observed.end_ts, side,
                            base_p, lower, upper, 10, "exact-strike-expanding-base-rate")
            study = pricing_study(signal, observed)
            studies.append({"ticker": ticker, "event_ticker": row["event_ticker"],
                            "side": side, "decision_ts": observed.end_ts, **study})
            if study["conservative_edge_per_contract"] > 0:
                raw_trades = [json.loads(t["raw_json"]) for t in db.execute("SELECT raw_json FROM trades WHERE ticker=?", (ticker,))]
                passive_price = observed.yes_bid if side == "yes" else 1-observed.yes_ask
                passive.append(passive_fill_evidence(ticker, side, passive_price, 10,
                                                     observed.end_ts+60, close, raw_trades))
                for size in order_sizes:
                    signals_by_size[size].append(Signal(ticker, row["event_ticker"], observed.end_ts,
                                                        side, base_p, lower, upper, size,
                                                        "exact-strike-expanding-base-rate"))
    scenario_reports = {}
    capital_reports = {}
    for capital in capital_levels:
        reports = {}
        for size in order_sizes:
            reports[str(size)] = [run_scenario(signals_by_size[size], quote_map, market_map,
                scenario, starting_cash=capital, max_event_collateral=capital*.1)
                for scenario in DEFAULT_SCENARIOS]
        capital_reports[str(capital)] = reports
    scenario_reports = capital_reports.get("1000", {})
    report = {
        "year": year, "model_fixed_specification": {
            "first_valid_quote_window_seconds_before_close": window_seconds,
            "preclose_buffer_seconds": preclose_buffer_seconds,
            "minimum_prior_independent_events_same_strike": min_training_events,
            "base_rate": "Beta(1,1) smoothed exact-strike earlier settled outcomes",
            "uncertainty": "Wilson 95% interval; conservative lower bound must exceed executable ask and assumed fee",
            "fee_assumption": "0.07*C*P*(1-P), rounded up to cent; historical series exceptions unverified",
            "no_external_economic_revisions": True,
            "capital_levels": capital_levels,
            "order_sizes": order_sizes,
        },
        "scored_contracts": len(scores),
        "independent_scored_events": len({r["event_ticker"] for r in scores}),
        "skipped": dict(skipped),
        "market_brier_event_grouped": grouped_interval(scores, "market_brier"),
        "base_rate_brier_event_grouped": grouped_interval(scores, "base_brier"),
        "base_minus_market_brier_improvement_event_grouped": grouped_interval(scores, "brier_improvement"),
        "apparent_positive_raw_edges": sum(s.get("raw_edge_per_contract", 0) > 0 for s in studies),
        "positive_uncertainty_and_fee_adjusted_edges": sum(s.get("conservative_edge_per_contract", 0) > 0 for s in studies),
        "passive_necessary_evidence": {
            "candidate_orders": len(passive),
            "strict_trade_through_possible": sum(x["status"] == "possible_fill" for x in passive),
            "queue_position_verifiable": False,
            "fill_rate_bound": [0, 1],
            "maker_pnl_certified": False,
        },
        "scenarios_by_size": scenario_reports,
        "scenarios_by_capital_size": capital_reports,
        "prediction_status": "point-in-time exact-strike baseline study, current historical rule versions unverified",
        "trading_status": "execution scenarios only; minute candles lack depth and queue; no fill proven",
        "independent_external_forecast_status": "not evaluated: no verified historical publication-time forecast feed",
    }
    return {"report": report, "scores": scores, "studies": studies, "passive": passive}


def write_evaluation(directory: str | Path, result: dict) -> None:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory/"report.json").write_text(json.dumps(result["report"], indent=2)+"\n", encoding="utf-8")
    for name in ("scores", "studies", "passive"):
        rows = result[name]
        with (directory/f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            if rows:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    for size, scenarios in result["report"]["scenarios_by_size"].items():
        for scenario in scenarios:
            with (directory/f"{scenario['scenario']}-{size}-ledger.csv").open("w", newline="", encoding="utf-8") as file:
                rows = scenario["rows"]
                if rows:
                    fields = sorted(set().union(*(r.keys() for r in rows)))
                    writer = csv.DictWriter(file, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
    for capital, by_size in result["report"]["scenarios_by_capital_size"].items():
        if capital == "1000":
            continue
        for size, scenarios in by_size.items():
            for scenario in scenarios:
                rows = scenario["rows"]
                with (directory/f"{scenario['scenario']}-{capital}-{size}-ledger.csv").open("w", newline="", encoding="utf-8") as file:
                    if rows:
                        fields = sorted(set().union(*(r.keys() for r in rows)))
                        writer = csv.DictWriter(file, fieldnames=fields)
                        writer.writeheader()
                        writer.writerows(rows)


def screen_thresholds(db: sqlite3.Connection, series: str, year: int) -> dict:
    """Theoretical synchronized-minute screen, never a certified SVCCA proof."""
    rows = db.execute("SELECT ticker,event_ticker,close_time,raw_json FROM markets WHERE series_ticker=? AND substr(settlement_ts,1,4)=?",
                      (series, str(year))).fetchall()
    groups = defaultdict(list)
    close_by_ticker = {}
    for row in rows:
        m = json.loads(row["raw_json"])
        if m.get("strike_type") == "greater" and m.get("floor_strike") is not None:
            groups[row["event_ticker"]].append((float(m["floor_strike"]), row["ticker"]))
            close_by_ticker[row["ticker"]] = epoch(row["close_time"])
    opportunities = []
    for event, markets in groups.items():
        markets.sort()
        for (low, low_ticker), (high, high_ticker) in zip(markets, markets[1:]):
            if low >= high:
                continue
            low_close = close_by_ticker.get(low_ticker)
            high_close = close_by_ticker.get(high_ticker)
            if low_close is None or high_close is None:
                continue
            low_quotes = {q.end_ts: q for q in _quotes(db, low_ticker) if q.valid and q.end_ts < low_close}
            high_quotes = {q.end_ts: q for q in _quotes(db, high_ticker) if q.valid and q.end_ts < high_close}
            for timestamp in low_quotes.keys() & high_quotes.keys():
                cost = low_quotes[timestamp].ask("yes")+high_quotes[timestamp].ask("no")
                if cost < 1:
                    opportunities.append({"event_ticker": event, "low_ticker": low_ticker,
                                          "high_ticker": high_ticker, "end_ts": timestamp,
                                          "theoretical_gross_edge": round(1-cost, 4)})
    return {"series": series, "year": year, "screened_events": len(groups),
            "apparent_minute_pair_opportunities": len(opportunities),
            "max_theoretical_gross_edge": max((x["theoretical_gross_edge"] for x in opportunities), default=0),
            "semantics_verified": False, "synchronized_depth_available": False,
            "execution_validated": False, "sample": opportunities[:20],
            "reason": "Current rules do not prove historical settlement equivalence; candles have no synchronized depth."}
