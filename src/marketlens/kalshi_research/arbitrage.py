"""Multi-event structural screens; settlement proofs require historical manifests."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from marketlens.strategies.semantics import (
    ContractSemantics, Interval, verify_implication, verify_partition,
)

from .collect import epoch
from .execution import Quote, taker_fee


def load_semantics(path: str | Path | None) -> dict[str, ContractSemantics]:
    if path is None:
        return {}
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for item in raw.get("contracts", []):
        item = dict(item)
        interval = Interval(**item.pop("yes_interval"))
        contract = ContractSemantics(**item, yes_interval=interval)
        out[contract.market_id] = contract
    return out


def _markets(db: sqlite3.Connection, series: str, years: set[int]) -> dict[str, list[dict]]:
    groups = defaultdict(list)
    for row in db.execute("SELECT * FROM markets WHERE series_ticker=?", (series,)):
        if not row["settlement_ts"] or int(row["settlement_ts"][:4]) not in years:
            continue
        item = json.loads(row["raw_json"])
        item["_historical_rules_verified"] = bool(row["historical_rules_verified"])
        groups[row["event_ticker"]].append(item)
    return groups


def _quotes(db: sqlite3.Connection, market: dict) -> dict[int, Quote]:
    close = epoch(market.get("close_time"))
    if close is None:
        return {}
    out = {}
    for row in db.execute("SELECT end_ts,yes_bid,yes_ask FROM candles WHERE ticker=? AND period_minutes=1",
                          (market["ticker"],)):
        end = int(row["end_ts"])
        if end >= close:
            continue
        q = Quote(market["ticker"], end,
                  float(row["yes_bid"]) if row["yes_bid"] is not None else None,
                  float(row["yes_ask"]) if row["yes_ask"] is not None else None)
        if q.valid:
            out[end] = q
    return out


def _normalized_primary(market: dict) -> str:
    primary = market.get("rules_primary") or ""
    return re.sub(r"(?i)\b(greater than|more than|above)\s+\$?[-+]?\d+(?:\.\d+)?%?",
                  r"\1 <strike>", primary).strip().lower()


def _same_measurement(low: dict, high: dict) -> bool:
    return (low.get("event_ticker") == high.get("event_ticker")
            and low.get("strike_type") == high.get("strike_type") == "greater"
            and low.get("close_time") == high.get("close_time")
            and low.get("rules_secondary") == high.get("rules_secondary")
            and _normalized_primary(low) == _normalized_primary(high))


def _next_aligned(low_quotes: dict[int, Quote], high_quotes: dict[int, Quote],
                  signal_end: int, delay: int, close: int) -> tuple[Quote, Quote] | None:
    """Both legs must have a fresh quote at the same later minute boundary."""
    target = signal_end + delay + 1
    common = low_quotes.keys() & high_quotes.keys()
    later = [ts for ts in common if target <= ts < close and ts - target <= 300]
    if not later:
        return None
    ts = min(later)
    return low_quotes[ts], high_quotes[ts]


def screen_nested(db: sqlite3.Connection, series: list[str], years: list[int],
                  *, semantics: dict[str, ContractSemantics] | None = None,
                  quantities: tuple[int, ...] = (1, 10, 50, 100),
                  delays: tuple[int, ...] = (0, 60, 180)) -> dict:
    semantics = semantics or {}
    results = []
    opportunities = []
    for name in series:
        groups = _markets(db, name, set(years))
        counters = Counter()
        by_year = defaultdict(Counter)
        for event, markets in groups.items():
            year = next((int(m["settlement_ts"][:4]) for m in markets if m.get("settlement_ts")), 0)
            counters["inspected_events"] += 1
            by_year[year]["inspected_events"] += 1
            thresholds = sorted(((float(m["floor_strike"]), m) for m in markets
                                 if m.get("strike_type") == "greater" and m.get("floor_strike") is not None),
                                key=lambda pair: (pair[0], pair[1]["ticker"]))
            quotes = {m["ticker"]: _quotes(db, m) for _, m in thresholds}
            for i, (low_value, low) in enumerate(thresholds):
                for high_value, high in thresholds[i+1:]:
                    if not Interval(lower=high_value).subset_of(Interval(lower=low_value)):
                        continue
                    counters["nested_threshold_pairs"] += 1
                    by_year[year]["nested_threshold_pairs"] += 1
                    if not _same_measurement(low, high):
                        counters["current_rule_or_timing_mismatch"] += 1
                        continue
                    counters["current_definition_candidate_pairs"] += 1
                    proof = False
                    if low["ticker"] in semantics and high["ticker"] in semantics:
                        # Higher YES is a strict subset of lower YES.
                        proof, _ = verify_implication(semantics[high["ticker"]], semantics[low["ticker"]],
                                                      int(epoch(low["close_time"])*1000)-1)
                        if proof:
                            counters["historically_verified_pairs"] += 1
                    low_q = quotes[low["ticker"]]
                    high_q = quotes[high["ticker"]]
                    common = low_q.keys() & high_q.keys()
                    counters["aligned_minute_pairs"] += len(common)
                    by_year[year]["aligned_minute_pairs"] += len(common)
                    close = min(epoch(low["close_time"]), epoch(high["close_time"]))
                    for timestamp in sorted(common):
                        yes_ask = low_q[timestamp].ask("yes")
                        no_ask = high_q[timestamp].ask("no")
                        gross = 1-yes_ask-no_ask
                        if gross <= 0:
                            continue
                        counters["gross_violations"] += 1
                        by_year[year]["gross_violations"] += 1
                        row = {"series": name, "year": year, "event_ticker": event,
                               "low_ticker": low["ticker"], "high_ticker": high["ticker"],
                               "end_ts": timestamp, "low_threshold": low_value,
                               "high_threshold": high_value, "yes_ask": yes_ask,
                               "no_ask": no_ask, "gross_edge_per_pair": round(gross, 5),
                               "current_definition_match": True,
                               "historical_semantics_verified": proof,
                               "synchronized_depth_available": False,
                               "fills_proven": False}
                        for size in quantities:
                            fee = (taker_fee(yes_ask, size)+taker_fee(no_ask, size))/size
                            row[f"net_after_assumed_fee_{size}"] = round(gross-fee, 5)
                            if gross > fee:
                                counters[f"net_fee_violations_{size}"] += 1
                        for delay in delays:
                            aligned = _next_aligned(low_q, high_q, timestamp, delay, close)
                            if aligned is None:
                                row[f"delay_{delay}_net_10"] = None
                                continue
                            later_low, later_high = aligned
                            later_yes = later_low.ask("yes")
                            later_no = later_high.ask("no")
                            later_gross = 1-later_yes-later_no
                            later_fee = (taker_fee(later_yes, 10)+taker_fee(later_no, 10))/10
                            row[f"delay_{delay}_net_10"] = round(later_gross-later_fee, 5)
                            if later_gross > later_fee:
                                counters[f"delay_{delay}_survivors_10"] += 1
                        opportunities.append(row)
        results.append({"series": name, "years": years, **dict(counters),
                        "by_year": {str(y): dict(v) for y, v in sorted(by_year.items())},
                        "execution_status": "unverified: minute quotes lack synchronized depth and queue",
                        "historical_rules_status": "unverified unless a contemporaneous semantics manifest passes SVCCA proof"})
    return {"strategies": results, "opportunities": opportunities,
            "assumptions": {"quantities": quantities, "delays_seconds": delays,
                            "taker_fee_rate": .07, "slippage": 0,
                            "quote_max_gap_seconds": 300,
                            "historical_fee_version_verified": False}}


def _grid_candidate(markets: list[dict]) -> tuple[bool, str]:
    less = [m for m in markets if m.get("strike_type") == "less" and m.get("cap_strike") is not None]
    greater = [m for m in markets if m.get("strike_type") == "greater" and m.get("floor_strike") is not None]
    between = sorted((m for m in markets if m.get("strike_type") == "between"
                      and m.get("floor_strike") is not None and m.get("cap_strike") is not None),
                     key=lambda m: float(m["floor_strike"]))
    if len(less) != 1 or len(greater) != 1 or not between:
        return False, "missing_or_multiple_tail_or_middle_buckets"
    if any(m.get("strike_type") not in ("less", "between", "greater") for m in markets):
        return False, "unclassified_extra_outcome"
    if len({m.get("close_time") for m in markets}) != 1 or len({m.get("rules_secondary") for m in markets}) != 1:
        return False, "mixed_close_or_secondary_rules"
    prefixes = set()
    for m in markets:
        primary = (m.get("rules_primary") or "").lower()
        comparator = {"less": " is below ", "greater": " is above ",
                      "between": " is between "}[m["strike_type"]]
        if comparator not in primary:
            return False, "missing_current_comparator_text"
        prefixes.add(primary.split(comparator, 1)[0])
    if len(prefixes) != 1:
        return False, "mixed_current_settlement_templates"
    if round(float(less[0]["cap_strike"])-float(between[0]["floor_strike"]), 2) != 0:
        return False, "lower_tail_boundary_gap"
    if round(float(greater[0]["floor_strike"])-float(between[-1]["cap_strike"]), 2) != 0:
        return False, "upper_tail_boundary_gap"
    for left, right in zip(between, between[1:]):
        if round(float(right["floor_strike"])-float(left["cap_strike"]), 2) != .01:
            return False, "middle_grid_gap_or_overlap"
    return True, "cent_grid_candidate_not_historical_proof"


def screen_partitions(db: sqlite3.Connection, series: list[str], years: list[int],
                      *, semantics: dict[str, ContractSemantics] | None = None) -> dict:
    semantics = semantics or {}
    groups_out = []
    summary = Counter()
    for name in series:
        for event, markets in _markets(db, name, set(years)).items():
            summary["inspected_events"] += 1
            year = int(next(m["settlement_ts"] for m in markets if m.get("settlement_ts"))[:4])
            candidate, reason = _grid_candidate(markets)
            summary[reason] += 1
            proof = False
            if candidate and all(m["ticker"] in semantics for m in markets):
                proof, reason = verify_partition([semantics[m["ticker"]] for m in markets],
                                                 int(epoch(markets[0]["close_time"])*1000)-1)
            quote_sets = [_quotes(db, m) for m in markets] if candidate else []
            common = set.intersection(*(set(q) for q in quote_sets)) if quote_sets else set()
            under_one = 0
            best = None
            for timestamp in common:
                total = sum(q[timestamp].ask("yes") for q in quote_sets)
                if total < 1:
                    under_one += 1
                    best = total if best is None else min(best, total)
            summary["aligned_full_ladder_minutes"] += len(common)
            summary["under_one_price_minutes"] += under_one
            if proof:
                summary["historically_verified_partitions"] += 1
            groups_out.append({"series": name, "year": year, "event_ticker": event,
                               "contracts": len(markets), "cent_grid_candidate": candidate,
                               "rejection_reason": None if proof else reason,
                               "historical_semantics_verified": proof,
                               "aligned_full_ladder_minutes": len(common),
                               "under_one_price_minutes": under_one,
                               "minimum_observed_total_yes_ask": best,
                               "fills_proven": False})
    return {"summary": dict(summary), "groups": groups_out,
            "note": "Cent-grid candidates require proof of source precision, full tails, void/cancel rules and historical rule capture; no synchronized depth is available."}


def save_arbitrage(path: str | Path, result: dict, *, rows_key: str) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    (path/"report.json").write_text(json.dumps({k: v for k, v in result.items() if k != rows_key}, indent=2)+"\n", encoding="utf-8")
    rows = result[rows_key]
    with (path/f"{rows_key}.csv").open("w", newline="", encoding="utf-8") as file:
        if rows:
            fields = sorted(set().union(*(r.keys() for r in rows)))
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
