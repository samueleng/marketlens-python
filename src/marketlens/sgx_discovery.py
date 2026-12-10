"""Small, evidence-labelled SGX-relevant discovery tournament.

This never places orders. Kalshi minute candle closes have no historical depth,
so every reported net return is conditional on an unproven fill.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
from collections import defaultdict
from pathlib import Path

from .kalshi_research.collect import epoch
from .kalshi_research.execution import Quote, taker_fee
from .kalshi_research.shipping import evaluate_shipping
from .kalshi_research.arbitrage import screen_nested, screen_partitions
from .kalshi_research.research import wilson

SERIES = {"KXFED": "rates", "KXWTI": "oil", "KXWTIW": "oil"}
REFERENCE_SERIES = ("KXCPI", "KXCPIYOY", "KXGDP")
RULES = ("favorite", "momentum_5c", "reversal_5c", "policy_persistence")
SIZES = (1, 10, 50, 100)
DELAYS = (60, 180)
SLIPPAGES = (0.0, 0.01, 0.03)
MAX_QUOTE_GAP = 300
LOOKBACK = 86400
PRE_CLOSE = 900


def _save_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _valid_quotes(db: sqlite3.Connection, ticker: str, close: int) -> list[Quote]:
    out = []
    for row in db.execute("SELECT end_ts,yes_bid,yes_ask FROM candles WHERE ticker=? "
                          "AND period_minutes=1 ORDER BY end_ts", (ticker,)):
        try:
            quote = Quote(ticker, int(row[0]), float(row[1]), float(row[2]))
        except (TypeError, ValueError):
            continue
        if quote.valid and quote.end_ts < close:
            out.append(quote)
    return out


def _signals_for_event(markets: list[dict], quotes: dict[str, list[Quote]], rule: str,
                       rate_history: dict[float, list[tuple[int, str, str]]] | None = None) -> list[dict]:
    """Use only quotes known when each market first appears in the fixed window."""
    candidates = []
    for market in markets:
        close = market["close_ts"]
        observed = next((q for q in quotes[market["ticker"]]
                         if close-LOOKBACK <= q.end_ts <= close-PRE_CLOSE), None)
        if observed is None:
            continue
        mid = (observed.yes_bid + observed.yes_ask) / 2
        prior_event = None
        if rule == "favorite":
            side = "yes" if mid >= 0.5 else "no"
            prior = None
        elif rule == "policy_persistence":
            if market["category"] != "rates" or market.get("strike") is None:
                continue
            history = (rate_history or {}).get(market["strike"], [])
            earlier = [item for item in history
                       if item[0] < observed.end_ts and item[1] != market["event"]]
            if not earlier:
                continue
            _, prior_event, side = max(earlier, key=lambda item: item[0])
            prior = None
        else:
            prior = next((q for q in reversed(quotes[market["ticker"]])
                          if observed.end_ts-21600 <= q.end_ts <= observed.end_ts-300), None)
            if prior is None:
                continue
            move = mid-(prior.yes_bid+prior.yes_ask)/2
            if abs(move) < .05:
                continue
            side = "yes" if move > 0 else "no"
            if rule == "reversal_5c":
                side = "no" if side == "yes" else "yes"
        candidates.append({"market": market, "quote": observed, "prior": prior,
                           "prior_event": prior_event, "side": side, "mid": mid})
    # One contract per independent event. Choice is made at the first available
    # signal time; ties use only the same observed candle's price and spread.
    return sorted(candidates, key=lambda x: (x["quote"].end_ts,
                  abs(x["mid"]-.5), x["quote"].yes_ask-x["quote"].yes_bid,
                  x["market"]["ticker"]))[:1]


def _next_quote(quotes: list[Quote], signal_ts: int, delay: int, close: int) -> Quote | None:
    target = signal_ts + delay
    next_seen = next((q for q in quotes if q.end_ts >= target), None)
    if next_seen and next_seen.end_ts < close and next_seen.end_ts-target <= MAX_QUOTE_GAP:
        return next_seen
    return None


def _conditional_trade(signal: dict, quotes: dict[str, list[Quote]], *, size: int,
                       delay: int, slippage: float) -> dict:
    market, observed, side = signal["market"], signal["quote"], signal["side"]
    row = {"category": market["category"], "series": market["series"],
           "year": market["year"], "event": market["event"],
           "ticker": market["ticker"], "question": market["question"],
           "rules_primary": market["rules_primary"], "rules_secondary": market["rules_secondary"],
           "historical_rules_verified": market["historical_rules_verified"],
           "settlement_source": market["settlement_source"],
           "signal_ts": observed.end_ts, "entry_ts": None,
           "prior_settled_event": signal.get("prior_event"),
           "settlement_ts": market["settlement_ts"], "side": side,
           "result": market["result"], "size": size, "delay_s": delay,
           "slippage": slippage, "signal_mid": round(signal["mid"], 4),
           "signal_spread": round(observed.yes_ask-observed.yes_bid, 4),
           "historical_trade_history_complete": market["trades_complete"],
           "quote_depth_known": False, "fill_proven": False, "fee_version_verified": False,
           "status": "no_next_quote", "entry_ask": None, "fee": None,
           "conditional_net_pnl": None, "capital_committed": None,
           "holding_days": None}
    quote = _next_quote(quotes[market["ticker"]], observed.end_ts, delay, market["close_ts"])
    if quote is None:
        return row
    ask = quote.ask(side)
    price = math.ceil((ask+slippage-1e-10)/.01)*.01
    if price >= 1:
        row["status"] = "price_at_or_above_one"
        return row
    fee = taker_fee(price, size)
    committed = size*price+fee
    if committed > 100:  # Fixed maximum collateral per independent event.
        row["status"] = "event_cap_100usd"
        return row
    payout = size*int(market["result"] == side)
    row.update(status="conditional_quote_only", entry_ts=quote.end_ts,
               entry_ask=price, fee=fee, conditional_net_pnl=round(payout-committed, 4),
               capital_committed=round(committed, 4),
               holding_days=round((market["settlement_ts"]-quote.end_ts)/86400, 4))
    return row


def _drawdown(rows: list[dict]) -> float:
    peak = equity = 1000.0
    maximum = 0.0
    for row in sorted((r for r in rows if r["conditional_net_pnl"] is not None),
                      key=lambda r: (r["settlement_ts"], r["event"])):
        equity += row["conditional_net_pnl"]
        peak = max(peak, equity)
        maximum = max(maximum, peak-equity)
    return round(maximum, 4)


def _apply_cash_limit(rows: list[dict], starting_cash: float = 1000) -> float:
    """Reserve full entry cost until resolution, including concurrent events."""
    cash = starting_cash
    active: list[dict] = []
    maximum_locked = 0.0
    for row in sorted((r for r in rows if r["conditional_net_pnl"] is not None),
                      key=lambda r: (r["entry_ts"], r["event"])):
        due = [r for r in active if r["settlement_ts"] <= row["entry_ts"]]
        for old in due:
            cash += old["capital_committed"] + old["conditional_net_pnl"]
            active.remove(old)
        if row["capital_committed"] > cash + 1e-9:
            row.update(status="portfolio_cash_limit", entry_ask=None, fee=None,
                       conditional_net_pnl=None, capital_committed=None,
                       holding_days=None)
            continue
        cash -= row["capital_committed"]
        active.append(row)
        maximum_locked = max(maximum_locked, sum(x["capital_committed"] for x in active))
    return round(maximum_locked, 4)


def _summarize(rows: list[dict]) -> dict:
    valid = [r for r in rows if r["conditional_net_pnl"] is not None]
    pnl = round(sum(r["conditional_net_pnl"] for r in valid), 4)
    committed = sum(r["capital_committed"] for r in valid)
    positive = sum(r["conditional_net_pnl"] > 0 for r in valid)
    return {"candidate_events": len(rows), "conditional_quote_entries": len(valid),
            "independent_events": len({r["event"] for r in valid}),
            "positive_event_outcomes": positive,
            "positive_event_fraction_wilson_95": list(wilson(positive, len(valid))) if valid else None,
            "conditional_net_pnl_usd": pnl,
            "conditional_return_on_committed": round(pnl/committed, 6) if committed else None,
            "conditional_realized_max_drawdown_usd": _drawdown(rows),
            "conditional_realized_max_drawdown_pct_of_1000": round(_drawdown(rows)/10, 4),
            "median_spread": sorted(r["signal_spread"] for r in rows)[len(rows)//2] if rows else None,
            "fill_proven": False, "historical_fee_version_verified": False,
            "capital_per_event_limit_usd": 100,
            "starting_cash_usd": 1000}


def kalshi_inventory(db: sqlite3.Connection, out: Path) -> tuple[list[dict], list[dict]]:
    all_series = tuple(SERIES)+REFERENCE_SERIES
    placeholders = ",".join("?" for _ in all_series)
    rows = []
    coverage = defaultdict(lambda: defaultdict(int))
    for m in db.execute(f"SELECT * FROM markets WHERE series_ticker IN ({placeholders})", all_series):
        series = m["series_ticker"]
        year = (m["close_time"] or "unknown")[:4]
        scope = db.execute("SELECT * FROM sample_scope WHERE ticker=?", (m["ticker"],)).fetchone()
        trade_count = db.execute("SELECT count(*) FROM trades WHERE ticker=?", (m["ticker"],)).fetchone()[0]
        candle = db.execute("SELECT count(*),sum(CASE WHEN yes_bid IS NOT NULL AND yes_ask IS NOT NULL THEN 1 ELSE 0 END) "
                            "FROM candles WHERE ticker=? AND period_minutes=1", (m["ticker"],)).fetchone()
        raw = json.loads(m["raw_json"])
        row = {"source": "Kalshi", "category": SERIES.get(series, "rate_context"),
               "series": series, "year": year, "event": m["event_ticker"],
               "ticker": m["ticker"], "question": raw.get("title") or raw.get("subtitle") or m["ticker"],
               "underlying": "Fed target upper bound" if series == "KXFED" else
               "WTI daily futures settlement" if series.startswith("KXWTI") else series,
               "outcome_definition": m["rules_primary"],
               "settlement_source": "Federal Reserve official website" if series == "KXFED" else
               "WTI futures daily settlement; exact source and delivery month require contract rule review" if series.startswith("KXWTI") else
               "Current contract rule text requires source review",
               "rules_secondary": m["rules_secondary"],
               "event_date": m["close_time"], "structure": raw.get("strike_type"),
               "result": m["result"], "current_rules_present": bool(m["rules_primary"]),
               "historical_rules_verified": bool(m["historical_rules_verified"]),
               "minute_candles": candle[0], "quote_observations": candle[1] or 0,
               "candles_complete_in_scope": bool(scope and scope["candles_complete"]),
               "actual_trades": trade_count,
               "trades_complete_in_scope": bool(scope and scope["trades_complete"]),
               "final_market_volume": m["volume_fp"],
               "data_complete_for_execution": False}
        rows.append(row)
        key = (row["category"], series, year)
        count = coverage[key]
        count["markets"] += 1
        count["settled_markets"] += int(m["result"] in ("yes", "no"))
        count["current_rule_text"] += int(row["current_rules_present"])
        count["historical_rule_versions"] += int(row["historical_rules_verified"])
        count["minute_candle_markets"] += int(candle[0] > 0)
        count["complete_candle_markets"] += int(row["candles_complete_in_scope"])
        count["complete_trade_markets"] += int(row["trades_complete_in_scope"])
        count["actual_trade_rows"] += trade_count
    for r in rows:
        coverage[(r["category"],r["series"],r["year"])]["_events"] = set()
    for r in rows:
        coverage[(r["category"],r["series"],r["year"])]["_events"].add(r["event"])
    summary = []
    for (category, series, year), counts in sorted(coverage.items()):
        counts = dict(counts)
        events = counts.pop("_events")
        summary.append({"source": "Kalshi", "category": category, "series": series,
                        "year": year, "independent_events": len(events), **counts})
    _save_csv(out/"kalshi-contract-inventory.csv", rows, list(rows[0]))
    _save_csv(out/"coverage.csv", summary, list(summary[0]))
    return rows, summary


def polymarket_relevant_audit(out: Path, *,
        data: Path = Path("output/winning-trader-data"),
        study: Path = Path("output/winning-trader-study")) -> dict:
    """Retest the frozen fill scorer on narrowly relevant question text.

    The source has question text but no archived settlement rules or order book.
    These are text candidates, never verified equivalent SGX contracts.
    """
    import duckdb
    from .winning_trader.study import _feature_files
    from .winning_trader.validation import _score_expression

    rates = (r"\b(fed|fomc|federal reserve|bank of england|ecb|bank of japan|"
             r"bank of israel|bank of canada|reserve bank of australia|bank of korea|"
             r"swiss national bank)\b.*"
             r"\b(rate|rates|interest|bps|basis points|cut|hike|hold)\b|"
             r"\b(interest rate|federal funds rate)\b")
    oil = (r"\b(brent|wti|crude oil|oil)\b.*"
           r"\b(price|futures|settle|settlement|above|below|up or down)\b|"
           r"\b(price|settlement)\b.*\b(brent|wti|crude oil)\b")
    freight = (r"freight (rate|index)|baltic (dry|index)|shipping rate|"
               r"vessel (traffic|count)|malacca (transit|traffic)")
    frozen = json.loads((study/"report.json").read_text(encoding="utf-8"))
    features = json.loads((study/"features-report.json").read_text(encoding="utf-8"))
    if frozen["source_revision"] != features["source_revision"]:
        raise ValueError("frozen model and feature source revisions differ")
    score, cutoff = _score_expression(frozen["model"])
    file_by_year = _feature_files(data, study)  # verifies source and derived checksums
    files = [str(path).replace("\\", "/") for year in (2025, 2026)
             for path in file_by_year[year]]
    con = duckdb.connect()
    con.execute("SET threads=3")
    con.execute("SET memory_limit='4GB'")
    con.execute("CREATE TEMP TABLE relevant_market AS SELECT market_id,event_id,question,"
                "CASE WHEN regexp_matches(lower(question),?) THEN 'rates' ELSE 'oil' END market_family,"
                "outcome_yes,close_time FROM read_parquet(?) WHERE "
                "(regexp_matches(lower(question),?) OR regexp_matches(lower(question),?)) "
                "AND NOT regexp_matches(lower(question),'derivative:')",
                [rates, str(data/"markets.parquet"), rates, oil])
    candidate_counts = [dict(zip(("category", "markets", "events"), row)) for row in
        con.execute("SELECT market_family,count(*),count(DISTINCT event_id) "
                    "FROM relevant_market GROUP BY 1 ORDER BY 1").fetchall()]
    freight_candidates = con.execute("SELECT count(*) FROM read_parquet(?) "
                                     "WHERE regexp_matches(lower(question),?)",
                                     [str(data/"markets.parquet"), freight]).fetchone()[0]
    con.execute(f"""CREATE TEMP TABLE relevant_fills AS
        SELECT year(f.timestamp) AS sample_year,r.market_family,r.market_id,r.event_id,
               f.maker_address,f.maker_sign,f.price,f.quantity,
               f.markout_1h,f.standalone_settlement_payoff payoff,
               ({score}) >= {cutoff!r} selected
        FROM read_parquet(?,hive_partitioning=false) f
        JOIN relevant_market r ON f.market_id=r.market_id""", [files])
    group_rows = con.execute("""SELECT sample_year,market_family,selected,count(*) fills,
        count(distinct event_id) events,count(distinct maker_address) makers,
        count(markout_1h) one_hour_labels,count(payoff) settled,
        avg(payoff)*100 gross_settlement_cents,
        sum(payoff*quantity)/nullif(sum(CASE WHEN payoff IS NOT NULL THEN quantity ELSE 0 END),0)*100
            quantity_weighted_gross_cents,
        avg(markout_1h)*100 observed_one_hour_cents
        FROM relevant_fills GROUP BY 1,2,3 ORDER BY 1,2,3""").fetchall()
    fields = ("year", "category", "selected", "fills", "events", "makers",
              "one_hour_labels", "settled", "gross_settlement_cents",
              "quantity_weighted_gross_cents", "observed_one_hour_cents")
    groups = [dict(zip(fields, row)) for row in group_rows]
    for row in groups:
        row["settlement_coverage"] = row["settled"]/row["fills"]
        row["one_hour_coverage"] = row["one_hour_labels"]/row["fills"]
    _save_csv(out/"polymarket-relevant-fill-ledger.csv", groups, list(groups[0]))
    prior_files = [str(path).replace("\\", "/") for year in (2023, 2024)
                   for path in file_by_year[year]]
    con.execute("""CREATE TEMP TABLE prior_specialists AS
        SELECT f.maker_address,r.market_family,count(*) prior_relevant_fills,
               count(DISTINCT r.event_id) prior_relevant_events
        FROM read_parquet(?,hive_partitioning=false) f
        JOIN relevant_market r ON f.market_id=r.market_id
        WHERE f.timestamp < TIMESTAMPTZ '2025-01-01 00:00:00+00:00'
        GROUP BY 1,2 HAVING count(*)>=10 AND count(DISTINCT r.event_id)>=3""",
        [prior_files])
    specialists = con.execute("""SELECT f.sample_year,f.market_family,
        p.maker_address IS NOT NULL prior_relevant_specialist,
        count(*) fills,count(DISTINCT f.event_id) events,
        count(DISTINCT f.maker_address) makers,count(f.payoff) settled,
        avg(f.payoff)*100 gross_settlement_cents,
        sum(f.payoff*f.quantity)/nullif(sum(CASE WHEN f.payoff IS NOT NULL THEN f.quantity ELSE 0 END),0)*100
            quantity_weighted_gross_cents
        FROM relevant_fills f LEFT JOIN prior_specialists p
          ON f.maker_address=p.maker_address AND f.market_family=p.market_family
        GROUP BY 1,2,3 ORDER BY 1,2,3""").fetchall()
    specialist_fields = ("year", "category", "prior_relevant_specialist", "fills",
                         "events", "makers", "settled", "gross_settlement_cents",
                         "quantity_weighted_gross_cents")
    specialist_rows = [dict(zip(specialist_fields, row)) for row in specialists]
    for row in specialist_rows:
        row["settlement_coverage"] = row["settled"]/row["fills"]
    _save_csv(out/"polymarket-wallet-specialization.csv", specialist_rows,
              list(specialist_rows[0]) if specialist_rows else list(specialist_fields))
    per_market = con.execute("""SELECT r.market_id,r.event_id,r.question,
        r.market_family,r.outcome_yes,r.close_time,
        count(f.market_id) sampled_fills,count(f.markout_1h) one_hour_labels,
        count(f.payoff) settlement_labels
        FROM relevant_market r LEFT JOIN relevant_fills f ON r.market_id=f.market_id
        GROUP BY 1,2,3,4,5,6 ORDER BY r.market_family,r.market_id""").fetchall()
    names = ("market_id", "event_id", "question", "category", "outcome_yes",
             "close_time", "sampled_fills", "one_hour_labels", "settlement_labels")
    market_rows = [dict(zip(names, row)) for row in per_market]
    for row in market_rows:
        row["settlement_rule_verified"] = False
        row["historical_quote_depth_available"] = False
    _save_csv(out/"polymarket-text-candidates.csv", market_rows, list(market_rows[0]))
    con.close()
    return {"source": "pinned Polymarket Users v1.2 sampled days",
            "candidate_market_counts": candidate_counts,
            "freight_metric_text_candidates": freight_candidates,
            "fill_groups": groups,
            "prior_specialist_definition": "maker wallet had >=10 relevant sampled fills across >=3 distinct events before 2025-01-01 UTC; fixed for both holdout years",
            "prior_specialist_groups": specialist_rows,
            "settlement_rules_archived": False,
            "model": "frozen 2023-2024 ridge scorer, no retraining",
            "execution_validated": False}


def evaluate(db: sqlite3.Connection, out: Path) -> dict:
    inventory, coverage = kalshi_inventory(db, out)
    markets_by_event = defaultdict(list)
    quotes = {}
    rate_history: dict[float, list[tuple[int, str, str]]] = defaultdict(list)
    for prior in db.execute("SELECT event_ticker,settlement_ts,result,raw_json "
                            "FROM markets WHERE series_ticker='KXFED' AND result IN ('yes','no')"):
        strike = json.loads(prior["raw_json"]).get("floor_strike")
        settled_at = epoch(prior["settlement_ts"])
        if strike is not None and settled_at is not None:
            rate_history[float(strike)].append((settled_at, prior["event_ticker"], prior["result"]))
    for record in inventory:
        if record["series"] not in SERIES or record["year"] not in ("2024", "2025", "2026"):
            continue
        if record["result"] not in ("yes", "no") or not record["candles_complete_in_scope"]:
            continue
        close = epoch(record["event_date"])
        m = db.execute("SELECT settlement_ts,raw_json FROM markets WHERE ticker=?", (record["ticker"],)).fetchone()
        settled = epoch(m[0]) if m else None
        if close is None or settled is None or settled < close:
            continue
        item = {"category": record["category"], "series": record["series"],
                "year": record["year"], "event": record["event"],
                "ticker": record["ticker"], "question": record["question"],
                "rules_primary": record["outcome_definition"],
                "rules_secondary": record["rules_secondary"],
                "settlement_source": record["settlement_source"],
                "historical_rules_verified": record["historical_rules_verified"],
                "close_ts": close, "settlement_ts": settled, "result": record["result"],
                "strike": float(raw_strike) if (raw_strike := json.loads(m[1]).get("floor_strike")) is not None else None,
                "trades_complete": record["trades_complete_in_scope"]}
        quotes[item["ticker"]] = _valid_quotes(db, item["ticker"], close)
        markets_by_event[(item["category"], item["year"], item["event"])].append(item)
    all_rows = []
    scoreboard = []
    forecast_scores = []
    for category in ("rates", "oil"):
        for year in ("2024", "2025", "2026"):
            event_groups = [ms for (cat, y, _), ms in markets_by_event.items() if cat == category and y == year]
            for rule in (RULES if category == "rates" else RULES[:-1]):
                signals = [s[0] for ms in event_groups
                           if (s := _signals_for_event(ms, quotes, rule, rate_history))]
                if rule == "favorite":
                    for signal in signals:
                        market = signal["market"]
                        outcome = int(market["result"] == "yes")
                        mid = signal["mid"]
                        forecast_scores.append({"category": category, "year": year,
                            "event": market["event"], "ticker": market["ticker"],
                            "signal_ts": signal["quote"].end_ts, "outcome_yes": outcome,
                            "market_mid": mid, "market_brier": (mid-outcome)**2,
                            "half_probability_brier": (.5-outcome)**2})
                for size in SIZES:
                    for delay in DELAYS:
                        for slip in SLIPPAGES:
                            rows = [dict(_conditional_trade(s, quotes, size=size, delay=delay,
                                                            slippage=slip), algorithm=rule) for s in signals]
                            maximum_locked = _apply_cash_limit(rows)
                            all_rows.extend(rows)
                            scoreboard.append({"category": category, "year": year, "algorithm": rule,
                                               "size": size, "delay_s": delay, "slippage": slip,
                                               **_summarize(rows),
                                               "max_concurrent_capital_usd": maximum_locked})
    _save_csv(out/"conditional-trade-ledger.csv", all_rows, list(all_rows[0]))
    _save_csv(out/"strategy-scoreboard.csv", scoreboard, list(scoreboard[0]))
    _save_csv(out/"forecast-baseline-ledger.csv", forecast_scores,
              list(forecast_scores[0]) if forecast_scores else ["event"])
    shipping = {}
    for year in (2025, 2026):
        result = evaluate_shipping(db, test_year=year)
        selected = next((r for r in result["results"] if r["field"] == "n_total"
                         and r["horizon"] == "daily" and r["threshold_label"] == "q90"), None)
        shipping[str(year)] = {"primary_q90": selected, "publication_vintages_verified": False,
                               "market_prices_matched": False,
                               "test_days": len({r["date"] for r in result["predictions"]})}
        primary = [r for r in result["predictions"] if r["field"] == "n_total"
                   and r["horizon"] == "daily" and r["threshold_label"] == "q90"]
        _save_csv(out/f"freight-q90-{year}-forecast-ledger.csv", primary,
                  list(primary[0]) if primary else ["date"])
    structural = screen_nested(db, ["KXFED", "KXWTI", "KXWTIW"], [2024, 2025, 2026])
    _save_csv(out/"structural-quote-screen.csv", structural["opportunities"],
              list(structural["opportunities"][0]) if structural["opportunities"] else ["series"])
    partitions = screen_partitions(db, ["KXFED", "KXWTI", "KXWTIW"], [2024, 2025, 2026])
    _save_csv(out/"partition-evidence-ledger.csv", partitions["groups"],
              list(partitions["groups"][0]) if partitions["groups"] else ["series"])
    polymarket = polymarket_relevant_audit(out)
    portwatch = db.execute("SELECT min(observed_date),max(observed_date),count(*),"
                           "sum(CASE WHEN publication_at IS NOT NULL THEN 1 ELSE 0 END),"
                           "sum(revision_verified) FROM portwatch_daily").fetchone()
    source_reports = {}
    for name in ("fed", "oil"):
        path = Path("output/sources")/name/"report.json"
        if path.is_file():
            source = json.loads(path.read_text(encoding="utf-8"))
            source_reports[name] = {"decision": source.get("decision"),
                "point_in_time_eligible_distribution_count": source.get("point_in_time_eligible_distribution_count"),
                "point_in_time_probabilities": source.get("point_in_time_probabilities"),
                "reason": source.get("reason")}
    report = {"specification": {"rules": RULES, "signal_window_hours": 24,
               "rule_definitions": {
                   "favorite": "Buy YES when first observed mid >= 50c, otherwise NO; market-following reference",
                   "momentum_5c": "Buy in direction of >=5c midpoint move since a quote 5m-6h earlier",
                   "reversal_5c": "Buy opposite direction after a >=5c midpoint move",
                   "policy_persistence": "Buy the prior settled Fed event's result at the same threshold; only earlier settlement timestamps qualify"},
               "minimum_minutes_before_close": PRE_CLOSE//60, "quote_gap_max_seconds": MAX_QUOTE_GAP,
               "sizes": SIZES, "delays_seconds": DELAYS, "slippage_dollars_per_contract": SLIPPAGES,
               "fee_assumption": "Kalshi 7% * contracts * price * (1-price), rounded up to cent; historical series fee not verified",
               "one_contract_per_event": True, "event_cap_usd": 100,
               "data_status": "2025 and 2026 previously inspected; exploratory chronology, not pristine holdout",
               "entry_status": "next minute candle quote, no depth, hypothetical fill only"},
              "tested_rule_size_delay_slippage_combinations": len(scoreboard),
              "kalshi_coverage": coverage, "scoreboard": scoreboard,
              "forecast_baselines": [
                  {"category": cat, "year": year, "independent_events": len(group),
                   "market_mid_brier": sum(x["market_brier"] for x in group)/len(group),
                   "constant_half_brier": sum(x["half_probability_brier"] for x in group)/len(group)}
                  for cat in ("rates", "oil") for year in ("2024", "2025", "2026")
                  if (group := [x for x in forecast_scores if x["category"] == cat and x["year"] == year])],
              "no_trade_baseline_pnl_usd": 0.0,
              "freight": shipping,
              "portwatch_coverage": {"first_date": portwatch[0], "last_date": portwatch[1],
                  "observations": portwatch[2], "publication_timestamps": portwatch[3],
                  "verified_revision_rows": portwatch[4],
                  "matched_freight_event_market_prices": 0},
              "external_fair_value_source_gates": source_reports,
              "polymarket_relevant_fills": polymarket,
              "structural": {"strategies": structural["strategies"],
                             "partition_screen": partitions["summary"],
                             "historically_proven_profit": False},
              "sgx_contract_specifications_verified": False,
              "verified_executable_profit": False}
    (out/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="output/kalshi-research.sqlite")
    parser.add_argument("--output", default="output/sgx-discovery")
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row
    try:
        report = evaluate(db, out)
    finally:
        db.close()
    print(json.dumps({"output": str(out), "strategies": len(report["scoreboard"]),
                      "verified_executable_profit": report["verified_executable_profit"]}))


if __name__ == "__main__":
    main()
