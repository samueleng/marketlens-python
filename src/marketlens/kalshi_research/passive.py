"""Observed spread/flow and conditional maker-versus-taker ledgers."""
from __future__ import annotations

import csv
import json
import math
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from .collect import epoch
from .execution import Quote, passive_fill_evidence, taker_fee

SERIES = ("KXFED", "KXCPI", "KXCPIYOY", "KXGDP", "KXWTI", "KXWTIW")


def _candidate(db: sqlite3.Connection, row: sqlite3.Row) -> tuple[dict | None, list[Quote]]:
    close = epoch(row["close_time"])
    if close is None:
        return None, []
    quotes = []
    for c in db.execute("SELECT end_ts,yes_bid,yes_ask FROM candles WHERE ticker=? AND period_minutes=1 ORDER BY end_ts",
                        (row["ticker"],)):
        q = Quote(row["ticker"], int(c["end_ts"]),
                  float(c["yes_bid"]) if c["yes_bid"] is not None else None,
                  float(c["yes_ask"]) if c["yes_ask"] is not None else None)
        if q.valid and q.end_ts < close:
            quotes.append(q)
    window = [q for q in quotes if close-3600 <= q.end_ts <= close-300]
    if not window:
        return None, quotes
    signal = window[0]
    later = next((q for q in quotes if signal.end_ts+1800 <= q.end_ts <= signal.end_ts+2100), None)
    if later is None:
        return None, quotes
    entry_quotes = {delay: next((q for q in quotes
        if signal.end_ts+delay+1 <= q.end_ts <= signal.end_ts+delay+301
        and q.end_ts < later.end_ts), None) for delay in (0, 60, 180)}
    # Parse timestamps rather than comparing text: historical records may have
    # fractional seconds or offsets with different lexical representations.
    trades = [item for trade in db.execute("SELECT raw_json FROM trades WHERE ticker=?", (row["ticker"],))
              if signal.end_ts < epoch((item := json.loads(trade["raw_json"]))["created_time"]) < later.end_ts]
    evidence = passive_fill_evidence(row["ticker"], "yes", signal.yes_bid, 10,
                                     signal.end_ts+60, later.end_ts, trades)
    return {"ticker": row["ticker"], "series": row["series_ticker"],
            "event_ticker": row["event_ticker"], "signal_end_ts": signal.end_ts,
            "exit_end_ts": later.end_ts, "close_ts": close,
            "entry_bid": signal.yes_bid, "entry_ask": signal.yes_ask,
            "future_bid": later.yes_bid, "future_ask": later.yes_ask,
            **{f"entry_bid_delay_{delay}": q.yes_bid if q else None
               for delay, q in entry_quotes.items()},
            **{f"entry_ask_delay_{delay}": q.yes_ask if q else None
               for delay, q in entry_quotes.items()},
            **{f"entry_end_ts_delay_{delay}": q.end_ts if q else None
               for delay, q in entry_quotes.items()},
            "spread": signal.yes_ask-signal.yes_bid,
            "future_bid_movement": later.yes_bid-signal.yes_bid,
            "strict_trade_through_quantity": evidence["strict_trade_through_quantity"],
            "possible_fill_evidence": evidence["status"] == "possible_fill",
            "queue_position_verifiable": False, "fill_proven": False}, quotes


def _simulate(candidates: list[dict], capital: int, size: int, mode: str,
              fill_fraction: float, delay_seconds: int = 0,
              fee_multiplier: float = 1, exit_slippage: float = 0) -> dict:
    cash = float(capital)
    event_committed = defaultdict(float)
    active = []
    ledger = []
    realized = float(capital)
    peak = realized
    drawdown = 0.0
    def exit_due(now: int) -> None:
        nonlocal cash, realized, peak, drawdown, active
        remaining = []
        for position in sorted(active, key=lambda x: x["exit_end_ts"]):
            if position["exit_end_ts"] > now:
                remaining.append(position)
                continue
            cash += position["proceeds"]
            event_committed[position["event_ticker"]] -= position["cost"]
            pnl = position["proceeds"]-position["cost"]
            realized += pnl
            peak = max(peak, realized)
            drawdown = max(drawdown, peak-realized)
            ledger.append({"kind": "conditional_exit", "ticker": position["ticker"],
                           "event_ticker": position["event_ticker"], "timestamp": position["exit_end_ts"],
                           "quantity": position["quantity"], "cash_change": position["proceeds"],
                           "pnl": pnl, "mode": mode, "fill_proven": False})
        active = remaining
    for c in sorted(candidates, key=lambda x: (
            x.get(f"entry_end_ts_delay_{delay_seconds}") or x["signal_end_ts"]+delay_seconds+1,
            x["ticker"])):
        entry_ts = c.get(f"entry_end_ts_delay_{delay_seconds}", c["signal_end_ts"]+delay_seconds+1)
        entry_price = c.get(f"entry_{'bid' if mode == 'maker' else 'ask'}_delay_{delay_seconds}",
                            c.get("entry_bid" if mode == "maker" else "next_taker_ask"))
        if (entry_ts is None or entry_price is None or not 0 < entry_price < 1
                or entry_ts >= c["exit_end_ts"]):
            continue
        exit_due(entry_ts)
        qty = math.floor(size*fill_fraction)
        if qty < 1:
            continue
        entry_rate = .0175 if mode == "maker" else .07
        cap = min(cash, capital*.1-event_committed[c["event_ticker"]])
        while qty:
            fee = taker_fee(entry_price, qty, rate=entry_rate*fee_multiplier)
            cost = qty*entry_price+fee
            if cost <= cap+1e-9:
                break
            qty -= 1
        if qty == 0:
            continue
        exit_price = max(0, c["future_bid"]-exit_slippage)
        exit_fee = taker_fee(exit_price, qty, rate=.07*fee_multiplier) if exit_price > 0 else 0
        proceeds = qty*exit_price-exit_fee
        cash -= cost
        event_committed[c["event_ticker"]] += cost
        active.append({"ticker": c["ticker"], "event_ticker": c["event_ticker"],
                       "exit_end_ts": c["exit_end_ts"], "quantity": qty,
                       "cost": cost, "proceeds": proceeds})
        ledger.append({"kind": "conditional_entry", "ticker": c["ticker"],
                       "event_ticker": c["event_ticker"], "timestamp": entry_ts,
                       "quantity": qty, "entry_price": entry_price, "entry_fee": fee,
                       "exit_fee_assumed": exit_fee, "cash_change": -cost,
                       "strict_trade_through_quantity": c["strict_trade_through_quantity"],
                       "possible_fill_evidence": c["possible_fill_evidence"] if delay_seconds <= 60 else False,
                       "mode": mode, "fill_proven": False})
    exit_due(2**63-1)
    assert abs(cash-(capital+sum(r["cash_change"] for r in ledger))) < 1e-7
    entries = [r for r in ledger if r["kind"] == "conditional_entry"]
    return {"capital": capital, "requested_size": size, "mode": mode,
            "assumed_fill_fraction": fill_fraction, "delay_seconds": delay_seconds,
            "fee_multiplier": fee_multiplier, "exit_slippage": exit_slippage,
            "conditional_entries": len(entries), "conditional_pnl": cash-capital,
            "realized_max_drawdown_dollars": drawdown,
            "cumulative_committed": sum(-r["cash_change"] for r in entries),
            "fill_proven": False, "historical_maker_fee_verified": False,
            "ledger": ledger}


def evaluate_passive(db: sqlite3.Connection, *, year: int = 2025,
                     capital_levels: tuple[int, ...] = (1000, 10000),
                     sizes: tuple[int, ...] = (1, 10, 50, 100)) -> dict:
    candidates = []
    by_series = defaultdict(lambda: {"spreads": [], "persistence": [], "markets": 0,
                                   "selected_by_final_volume": 0, "trade_complete": 0,
                                   "hourly_trades": []})
    for row in db.execute("SELECT * FROM markets WHERE substr(settlement_ts,1,4)=? AND series_ticker IN ('KXFED','KXCPI','KXCPIYOY','KXGDP','KXWTI','KXWTIW')", (str(year),)):
        scope = db.execute("SELECT * FROM sample_scope WHERE ticker=?", (row["ticker"],)).fetchone()
        if scope is None or not scope["candles_complete"]:
            continue
        result, quotes = _candidate(db, row)
        group = by_series[row["series_ticker"]]
        group["markets"] += 1
        group["selected_by_final_volume"] += int(scope["selection"] == "top-volume-audit")
        group["trade_complete"] += int(scope["trades_complete"])
        close = epoch(row["close_time"])
        for q in quotes:
            hours = (close-q.end_ts)/3600
            band = "0-1h" if hours <= 1 else "1-24h" if hours <= 24 else "24-48h"
            group["spreads"].append((band, q.yes_ask-q.yes_bid))
        for left, right in zip(quotes, quotes[1:]):
            if right.end_ts-left.end_ts <= 300:
                group["persistence"].append(int((left.yes_bid, left.yes_ask) == (right.yes_bid, right.yes_ask)))
        counts = Counter()
        for trade in db.execute("SELECT created_time FROM trades WHERE ticker=?", (row["ticker"],)):
            ts = epoch(trade["created_time"])
            if close-86400 <= ts < close:
                counts[(close-ts)//3600] += 1
        group["hourly_trades"].extend(counts.values())
        if result is not None:
            result["selection"] = scope["selection"]
            result["trade_collection_complete"] = bool(scope["trades_complete"])
            if not scope["trades_complete"]:
                result["possible_fill_evidence"] = False
                result["strict_trade_through_quantity"] = None
            # Final-volume-picked markets are coverage probes, not an ex-ante
            # investable universe. Keep their spreads but omit their P&L.
            if scope["selection"] != "top-volume-audit":
                candidates.append(result)
    series_summary = {}
    for name, group in by_series.items():
        series_summary[name] = {"sampled_markets": group["markets"],
            "ex_post_top_volume_selected_markets": group["selected_by_final_volume"],
            "complete_trade_markets": group["trade_complete"],
            "candidate_quotes_with_future_mark": sum(c["series"] == name for c in candidates),
            "spread_by_time_to_close": {band: {
                "observations": len(values), "median": statistics.median(values)}
                for band in ("0-1h", "1-24h", "24-48h")
                if (values := [v for b, v in group["spreads"] if b == band])},
            "quote_unchanged_next_observed_within_5min_rate":
                statistics.mean(group["persistence"]) if group["persistence"] else None,
            "last_24h_nonempty_hour_trade_count_mean":
                statistics.mean(group["hourly_trades"]) if group["hourly_trades"] else None,
            "last_24h_busiest_hour_trade_count": max(group["hourly_trades"], default=0)}
    scenarios = []
    for capital in capital_levels:
        for size in sizes:
            for delay in (0, 60, 180):
                for mode, fractions in (("maker", (0, .25, 1)), ("taker", (1,))):
                    for fraction in fractions:
                        for fee_multiplier, exit_slippage in ((1, 0), (2, .01)):
                            scenarios.append(_simulate(candidates, capital, size, mode, fraction,
                                                       delay, fee_multiplier, exit_slippage))
    return {"year": year, "series": series_summary,
            "candidate_count": len(candidates),
            "possible_strict_trade_through_count": sum(c["possible_fill_evidence"] for c in candidates),
            "future_bid_movement_mean": statistics.mean(c["future_bid_movement"] for c in candidates) if candidates else None,
            "future_bid_movement_when_trade_through_mean":
                statistics.mean(c["future_bid_movement"] for c in candidates if c["possible_fill_evidence"])
                if any(c["possible_fill_evidence"] for c in candidates) else None,
            "candidates": candidates, "scenarios": scenarios,
            "decision": "EXECUTION VALIDATION INCOMPLETE",
            "reason": "No historical queue or depth; quote and trade-through do not prove maker fills or size."}


def save_passive(path: str | Path, result: dict) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    (path/"report.json").write_text(json.dumps({**result, "candidates": None,
        "scenarios": [{k: v for k, v in s.items() if k != "ledger"} for s in result["scenarios"]]}, indent=2)+"\n", encoding="utf-8")
    ledger = [{**r, "capital": s["capital"], "requested_size": s["requested_size"],
               "assumed_fill_fraction": s["assumed_fill_fraction"],
               "delay_seconds": s["delay_seconds"],
               "fee_multiplier": s["fee_multiplier"],
               "exit_slippage": s["exit_slippage"]}
              for s in result["scenarios"] for r in s["ledger"]]
    for name, rows in (("candidates", result["candidates"]), ("ledger", ledger)):
        with (path/f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            if rows:
                fields = sorted(set().union(*(r.keys() for r in rows)))
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
