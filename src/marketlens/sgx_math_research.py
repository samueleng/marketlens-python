"""Point-in-time Fed transition experiment and complete event-time quote audit.

Read-only research. Candle closes have no size or executable fill evidence.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import random
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from .kalshi_research.collect import epoch
from .kalshi_research.execution import Quote, taker_fee

HORIZONS = (("24h", 86400, 1800), ("6h", 21600, 900),
            ("1h", 3600, 600), ("15m", 900, 300))
SERIES = ("KXFED", "KXWTI", "KXWTIW")
MIN_TRAIN_EVENTS = 12
ENTRY_DELAY = 60
MAX_ENTRY_GAP = 300
SLIPPAGE = .01
MAX_SPREAD = .10
CONTRACTS = 10


def binary_net_pnl(result: str, side: str, price: float, quantity: int) -> float:
    """Dollar payoff on an assumed binary taker fill, including assumed fee."""
    if result not in ("yes", "no") or side not in ("yes", "no"):
        raise ValueError("binary outcome and side required")
    return quantity*(int(result == side)-price)-taker_fee(price, quantity)


def lower_net_edge(probability: float, price: float, quantity: int) -> float:
    """Conservative expected dollars per contract after the assumed taker fee."""
    from qtmath.level01_probability import expected_sum
    if not 0 <= probability <= 1 or quantity < 1:
        raise ValueError("probability and positive contract quantity required")
    return expected_sum([probability, -price, -taker_fee(price, quantity)/quantity])


def signal_time_order(model: dict, quote: Quote) -> dict:
    """Freeze direction and inclusive limit from information at the signal.

    The later quote may only satisfy or fail this order. It cannot create a
    signal, change sides, or raise the limit after the fact.
    """
    if not quote.valid:
        raise ValueError("valid signal quote required")
    options = []
    for side, p_lower, ask in (("yes", model["p05_yes"], quote.yes_ask),
                               ("no", 1-model["p95_yes"], 1-quote.yes_bid)):
        intended_price = math.ceil((ask+SLIPPAGE-1e-9)*100)/100
        if intended_price >= 1:
            continue
        edge = lower_net_edge(p_lower, intended_price, CONTRACTS)
        if edge > 0 and CONTRACTS*(intended_price+taker_fee(intended_price, CONTRACTS)/CONTRACTS) <= 100:
            options.append((edge, side, intended_price))
    if not options:
        return {"decision": "NO TRADE", "side": None,
                "max_acceptable_price": None, "signal_lower_edge_per_contract": None}
    edge, side, limit = max(options, key=lambda item: (item[0], item[1]))
    return {"decision": "BUY YES" if side == "yes" else "BUY NO",
            "side": side, "max_acceptable_price": limit,
            "signal_lower_edge_per_contract": round(edge, 6)}


def fed_rates(path: Path) -> dict[dt.date, float]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = csv.DictReader(handle)
        if rows.fieldnames != ["observation_date", "DFEDTARU"]:
            raise ValueError("unexpected FRED target-rate schema")
        return {dt.date.fromisoformat(r["observation_date"]): float(r["DFEDTARU"])
                for r in rows if r["DFEDTARU"] not in ("", ".")}


def rate_on_or_before(rates: dict[dt.date, float], day: dt.date) -> float | None:
    for back in range(5):
        value = rates.get(day-dt.timedelta(days=back))
        if value is not None:
            return value
    return None


def rate_events(db: sqlite3.Connection, rates: dict[dt.date, float]) -> list[dict]:
    """The after rate is a retrospective label; never feed it to a decision."""
    events = []
    for row in db.execute("SELECT event_ticker,min(close_time) close_time,"
                          "max(settlement_ts) settlement_ts FROM markets "
                          "WHERE series_ticker='KXFED' AND result IN ('yes','no') "
                          "GROUP BY event_ticker ORDER BY close_time"):
        day = dt.date.fromisoformat(row["close_time"][:10])
        # Two calendar days before the meeting avoids relying on a same-day
        # publication timestamp that the downloaded daily CSV does not carry.
        before = rate_on_or_before(rates, day-dt.timedelta(days=2))
        after = rate_on_or_before(rates, day+dt.timedelta(days=2))
        if before is None or after is None or day.year < 2022:
            continue
        events.append({"event": row["event_ticker"], "meeting_day": day.isoformat(),
                       "settlement_ts": epoch(row["settlement_ts"]),
                       "prior_upper_pct": before, "after_upper_pct": after,
                       "change_pct_points": round(after-before, 4)})
    return events


def fed_probability(history: list[dict], current_rate: float, strike: float,
                    previous_cut: bool) -> dict | None:
    """Bayes update of stationary change frequencies, with a Jeffreys interval.

    Prior Y is the historical fraction of changes which would end above today's
    strike. Z is whether the immediately preceding *settled* event cut rates.
    Likelihoods P(Z|Y) and P(Z|not Y) come only from prior event pairs.
    """
    if len(history) < MIN_TRAIN_EVENTS:
        return None
    from qtmath.level01_probability import bayes_posterior
    from scipy.stats import beta

    pairs = [(current_rate+history[i]["change_pct_points"] > strike,
              history[i-1]["change_pct_points"] < 0)
             for i in range(1, len(history))]
    n_yes = sum(y for y, _ in pairs)
    n_no = len(pairs)-n_yes
    # Four-cell Dirichlet(.5 each): coherent marginals and conditionals.
    # Bayes then equals (n[Y and Z]+.5)/(n[Z]+1), preserving threshold order.
    prior = (n_yes+1)/(len(pairs)+2)
    z_yes = sum(z == previous_cut for y, z in pairs if y)
    z_no = sum(z == previous_cut for y, z in pairs if not y)
    likelihood_yes = (z_yes+.5)/(n_yes+1)
    likelihood_no = (z_no+.5)/(n_no+1)
    posterior = bayes_posterior(prior, likelihood_yes, likelihood_no)
    matched = [y for y, z in pairs if z == previous_cut]
    successes = sum(matched)
    lo, hi = beta.ppf([.05, .95], successes+.5, len(matched)-successes+.5)
    return {"p_yes": float(posterior), "p05_yes": float(lo),
            "p95_yes": float(hi), "training_events": len(history),
            "matching_pairs": len(matched), "training_last_settlement_ts":
            history[-1]["settlement_ts"]}


def _quotes(db: sqlite3.Connection, ticker: str, close: int) -> list[Quote]:
    out = []
    for row in db.execute("SELECT end_ts,yes_bid,yes_ask FROM candles "
                          "WHERE ticker=? AND period_minutes=1 AND end_ts<? ORDER BY end_ts",
                          (ticker, close)):
        try:
            q = Quote(ticker, int(row[0]), float(row[1]), float(row[2]))
        except (TypeError, ValueError):
            continue
        if q.valid:
            out.append(q)
    return out


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def scan(db: sqlite3.Connection, rates: dict[dt.date, float]) -> tuple[list[dict], list[dict]]:
    fed = rate_events(db, rates)
    rate_by_event = {e["event"]: e for e in fed}
    candidates = []
    label_mismatches = []
    for m in db.execute("SELECT * FROM markets WHERE series_ticker IN ('KXFED','KXWTI','KXWTIW') "
                        "AND result IN ('yes','no') ORDER BY close_time,ticker"):
        close = epoch(m["close_time"])
        settlement = epoch(m["settlement_ts"])
        if close is None or settlement is None:
            continue
        year = dt.datetime.fromtimestamp(close, dt.timezone.utc).year
        if year not in (2024, 2025, 2026):
            continue
        raw = json.loads(m["raw_json"])
        strike = raw.get("floor_strike")
        event = m["event_ticker"]
        known = rate_by_event.get(event) if m["series_ticker"] == "KXFED" else None
        if known and strike is not None:
            official = "yes" if known["after_upper_pct"] > float(strike) else "no"
            if official != m["result"]:
                label_mismatches.append(m["ticker"])
        quotes = _quotes(db, m["ticker"], close)
        for name, seconds, tolerance in HORIZONS:
            target = close-seconds
            q = next((q for q in quotes if target <= q.end_ts <= target+tolerance), None)
            row = {"series": m["series_ticker"], "year": year, "event": event,
                   "ticker": m["ticker"], "strike_pct": strike, "result": m["result"],
                   "close_ts": close, "settlement_ts": settlement,
                   "horizon": name, "target_ts": target, "window_s": tolerance,
                   "signal_ts": q.end_ts if q else None,
                   "yes_bid": q.yes_bid if q else None, "yes_ask": q.yes_ask if q else None,
                   "spread": round(q.yes_ask-q.yes_bid, 4) if q else None,
                   "entry_ts": None, "entry_ask": None, "p_yes": None,
                   "p05_yes": None, "p95_yes": None, "training_events": None,
                   "matching_pairs": None, "training_last_settlement_ts": None,
                   "side": None, "decision": "NO TRADE",
                   "max_acceptable_price": None, "signal_lower_edge_per_contract": None,
                   "lower_edge_per_contract": None,
                   "portfolio_selection": None,
                   "conditional_net_pnl_10": None, "status": "missing_signal_quote"}
            if q is None:
                candidates.append(row)
                continue
            if row["spread"] > MAX_SPREAD:
                row["status"] = "spread_over_10c"
            elif m["series_ticker"] != "KXFED":
                row["status"] = "oil_no_contract_matched_fair_value"
            elif known is None or strike is None:
                row["status"] = "fed_definition_or_rate_missing"
            else:
                history = [e for e in fed if e["settlement_ts"] is not None
                           and e["settlement_ts"] < q.end_ts and e["event"] != event]
                history.sort(key=lambda e: e["settlement_ts"])
                if not history:
                    row["status"] = "fed_no_prior_settled_event"
                else:
                    # The rate known two calendar days before the event is the
                    # fixed information-set rate; after_upper is label-only.
                    model = fed_probability(history, known["prior_upper_pct"],
                                            float(strike), history[-1]["change_pct_points"] < 0)
                    if model is None:
                        row["status"] = "fed_under_12_prior_events"
                    else:
                        row.update(model)
                        if model["training_last_settlement_ts"] >= q.end_ts:
                            raise AssertionError("future Fed transition in forecast")
                        row.update(signal_time_order(model, q))
                        if row["decision"] == "NO TRADE":
                            row["status"] = "no_signal_time_edge"
                        else:
                            next_q = next((v for v in quotes if q.end_ts+ENTRY_DELAY <= v.end_ts
                                           <= q.end_ts+ENTRY_DELAY+MAX_ENTRY_GAP), None)
                            if next_q is None:
                                row["status"] = "missing_independent_entry_quote"
                            else:
                                row["entry_ts"] = next_q.end_ts
                                price = math.ceil((next_q.ask(row["side"])+SLIPPAGE-1e-9)*100)/100
                                row["entry_ask"] = price
                                if price >= 1 or price > row["max_acceptable_price"]:
                                    row["status"] = "entry_above_frozen_limit"
                                else:
                                    lower_p = model["p05_yes"] if row["side"] == "yes" else 1-model["p95_yes"]
                                    row["lower_edge_per_contract"] = round(
                                        lower_net_edge(lower_p, price, CONTRACTS), 6)
                                    row["status"] = "conditional_quote_within_limit"
                                    row["conditional_net_pnl_10"] = round(
                                        binary_net_pnl(m["result"], row["side"], price, CONTRACTS), 4)
            candidates.append(row)
    if label_mismatches:
        raise ValueError(f"Fed rate source disagrees with {len(label_mismatches)} settlements: {label_mismatches[:5]}")
    # One funded position per event, selected in chronological decision order.
    # Later horizons cannot replace an earlier selected decision.
    trades = []
    from qtmath.level09_microstructure import implementation_shortfall
    used = set()
    cash = 1000.0
    active = []
    planned = sorted((r for r in candidates if r["decision"] in ("BUY YES", "BUY NO")),
                     key=lambda r: (r["signal_ts"], -r["signal_lower_edge_per_contract"], r["ticker"]))
    for row in planned:
        if row["event"] in used:
            row["portfolio_selection"] = "later_signal_not_selected"
            continue
        used.add(row["event"])
        row["portfolio_selection"] = "first_signal_for_event"
        due = [a for a in active if a[0] <= row["signal_ts"]]
        for _, collateral, pnl in due:
            cash += collateral+pnl
        active = [a for a in active if a[0] > row["signal_ts"]]
        signal_reserve = (CONTRACTS*row["max_acceptable_price"]+
                          taker_fee(row["max_acceptable_price"], CONTRACTS))
        if cash+1e-9 < signal_reserve:
            row["status"] = "portfolio_cash_limit_at_signal"
            continue
        if row["status"] != "conditional_quote_within_limit":
            continue
        fee = taker_fee(row["entry_ask"], CONTRACTS)
        collateral = CONTRACTS*row["entry_ask"]+fee
        if cash+1e-9 < collateral:
            continue
        cash -= collateral
        active.append((row["settlement_ts"], collateral, row["conditional_net_pnl_10"]))
        decision_ask = row["yes_ask"] if row["side"] == "yes" else 1-row["yes_bid"]
        trades.append({**row, "size": CONTRACTS, "capital_committed": round(collateral, 4),
                       "fee_assumption": fee, "fill_proven": False,
                       "assumed_quote_shortfall_usd": round(implementation_shortfall(
                           "buy", decision_ask, [row["entry_ask"]], [CONTRACTS]), 4)})
    return candidates, trades


def forecast_benchmarks(rows: list[dict]) -> list[dict]:
    """One pre-outcome threshold per event: earliest signal, then lowest spread."""
    summaries = []
    rng = random.Random(913)
    for year in (2024, 2025, 2026):
        for horizon, _, _ in HORIZONS:
            eligible = [r for r in rows if r["series"] == "KXFED" and
                        r["year"] == year and r["horizon"] == horizon and
                        r["p_yes"] is not None]
            chosen = {}
            for r in sorted(eligible, key=lambda x: (x["signal_ts"], x["spread"], x["ticker"])):
                chosen.setdefault(r["event"], r)
            sample = list(chosen.values())
            if not sample:
                continue
            differences = []
            for r in sample:
                y = int(r["result"] == "yes")
                mid = (r["yes_bid"]+r["yes_ask"])/2
                differences.append((r["p_yes"]-y)**2-(mid-y)**2)
            n = len(differences)
            boot = sorted(statistics.mean(rng.choices(differences, k=n)) for _ in range(2000))
            summaries.append({"year": year, "horizon": horizon,
                              "independent_events": n,
                              "model_brier": round(statistics.mean(
                                  (r["p_yes"]-int(r["result"] == "yes"))**2 for r in sample), 6),
                              "market_mid_brier": round(statistics.mean(
                                  ((r["yes_bid"]+r["yes_ask"])/2-
                                   int(r["result"] == "yes"))**2 for r in sample), 6),
                              "model_minus_market_brier_ci95_event_bootstrap":
                              [round(boot[50], 6), round(boot[1950], 6)]})
    return summaries


def trade_metrics(trades: list[dict]) -> list[dict]:
    from qtmath.level08_portfolio_risk import max_drawdown
    out = []
    for year in (2024, 2025, 2026):
        sample = [r for r in trades if r["year"] == year]
        equity = [1000.0]
        for r in sorted(sample, key=lambda x: x["settlement_ts"]):
            equity.append(equity[-1]+r["conditional_net_pnl_10"])
        committed = sum(r["capital_committed"] for r in sample)
        out.append({"year": year, "independent_events": len(sample),
                    "conditional_net_pnl_usd": round(equity[-1]-1000, 4),
                    "committed_usd_sum": round(committed, 4),
                    "conditional_return_on_committed": round((equity[-1]-1000)/committed, 6)
                    if committed else None,
                    "realized_max_drawdown_fraction_of_starting_cash": round(max_drawdown(equity), 6),
                    "mean_holding_days": round(statistics.mean(
                        (r["settlement_ts"]-r["entry_ts"])/86400 for r in sample), 3)
                    if sample else None})
    return out


def stress_costs(db: sqlite3.Connection, trades: list[dict]) -> list[dict]:
    """Reprice the same selected decisions; do not retroactively reselect."""
    results = []
    for size in (1, 10):
        for delay in (60, 180):
            for slip in (0.0, .01, .03):
                pnl = 0.0
                available = 0
                for r in trades:
                    q = next((q for q in _quotes(db, r["ticker"], r["close_ts"])
                              if r["signal_ts"]+delay <= q.end_ts <=
                              r["signal_ts"]+delay+MAX_ENTRY_GAP), None)
                    if q is None:
                        continue
                    ask = q.ask(r["side"])
                    price = math.ceil((ask+slip-1e-9)*100)/100
                    if price >= 1 or price > r["max_acceptable_price"]:
                        continue
                    available += 1
                    pnl += binary_net_pnl(r["result"], r["side"], price, size)
                results.append({"size": size, "delay_s": delay,
                                "slippage_usd_per_contract": slip,
                                "selected_events": len(trades), "entry_quote_available": available,
                                "conditional_pnl_on_available_usd": round(pnl, 4),
                                "unavailable_events_treated_as_no_trade": len(trades)-available})
    return results


def run(db_path: Path, rate_path: Path, output: Path) -> dict:
    from qtmath.level02_statistics import bonferroni_alpha
    rates = fed_rates(rate_path)
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    try:
        scan_rows, trades = scan(db, rates)
        stress = stress_costs(db, trades)
    finally:
        db.close()
    _write_csv(output/"event-time-scan.csv", scan_rows, list(scan_rows[0]))
    first_plans = [r for r in scan_rows if r["portfolio_selection"] == "first_signal_for_event"]
    _write_csv(output/"math-event-decisions.csv", first_plans,
               list(scan_rows[0]))
    _write_csv(output/"math-conditional-trades.csv", trades,
               list(trades[0]) if trades else list(scan_rows[0])+["size", "capital_committed", "fee_assumption", "fill_proven"])
    counts = defaultdict(int)
    events = defaultdict(set)
    for row in scan_rows:
        key = (row["series"], row["year"], row["horizon"], row["status"])
        counts[key] += 1
        events[key].add(row["event"])
    coverage = [{"series": s, "year": y, "horizon": h, "status": status,
                 "markets": n, "independent_events": len(events[(s, y, h, status)])}
                for (s, y, h, status), n in sorted(counts.items())]
    _write_csv(output/"math-coverage.csv", coverage, list(coverage[0]))
    digest = hashlib.sha256(rate_path.read_bytes()).hexdigest()
    result = {"source": {"fred_series": "DFEDTARU",
                         "fred_url": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARU&cosd=2021-01-01&coed=2026-12-10",
                         "retrieved_utc_date": "2026-12-10", "rate_csv_sha256": digest,
                         "rate_dates": [min(rates).isoformat(), max(rates).isoformat()],
                         "kalshi_sqlite_sha256": hashlib.sha256(db_path.read_bytes()).hexdigest()},
              "formula": "P(Y|Z)=qtmath.bayes_posterior(P(Y),P(Z|Y),P(Z|not Y)); Jeffreys Beta(0.5,0.5) smoothing and 5th/95th conditional beta bounds",
              "specification": {"horizons": HORIZONS, "min_training_events": MIN_TRAIN_EVENTS,
                                "entry_delay_s": ENTRY_DELAY, "max_entry_gap_s": MAX_ENTRY_GAP,
                                "slippage_usd_per_contract": SLIPPAGE,
                                "max_signal_spread": MAX_SPREAD,
                                "size": CONTRACTS, "starting_cash_usd": 1000,
                                "one_funded_position_per_event": True,
                                "signal_time_decision": "freeze side and inclusive maximum entry price from the completed signal quote and model; later quote can only satisfy or fail the limit",
                                "event_selection": "first qualifying signal in chronological order, even if its later entry quote is missing or over limit; no same-event retry"},
              "status_counts": coverage, "scan_rows": len(scan_rows),
              "conditional_trades": len(trades),
              "first_planned_event_decisions": len(first_plans),
              "first_plan_status_counts": dict(sorted((status, sum(r["status"] == status for r in first_plans))
                                                       for status in {r["status"] for r in first_plans})),
              "conditional_pnl_usd": round(sum(r["conditional_net_pnl_10"] for r in trades), 4),
              "independent_traded_events": len({r["event"] for r in trades}),
              "forecast_benchmarks": forecast_benchmarks(scan_rows),
              "event_level_trade_metrics": trade_metrics(trades),
              "same_signal_cost_latency_stress": stress,
              "multiple_testing": {"distinct_predeclared_horizons": len(HORIZONS),
                                   "bonferroni_familywise_alpha_0_05":
                                   bonferroni_alpha(.05, len(HORIZONS)),
                                   "positive_confirmatory_tests": 0,
                                   "note": "Horizon samples overlap and both years were previously inspected; no confirmatory p-value or deflated Sharpe is claimed"},
              "execution_proven": False, "historical_fee_version_verified": False,
              "historical_rules_verified": False, "sgx_transfer_verified": False,
              "holdout_status": "exploratory: 2025 and 2026 were inspected before this model",
              "selection_status": "conditional quotes only; no depth or confirmed fills"}
    output.mkdir(parents=True, exist_ok=True)
    (output/"math-report.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("output/kalshi-research.sqlite"))
    parser.add_argument("--fed-csv", type=Path,
                        default=Path("reports/sgx-discovery/sources/dfedtaru-2021-2026.csv"))
    parser.add_argument("--output", type=Path, default=Path("output/sgx-discovery"))
    args = parser.parse_args()
    print(json.dumps(run(args.db, args.fed_csv, args.output)))


if __name__ == "__main__":
    main()
