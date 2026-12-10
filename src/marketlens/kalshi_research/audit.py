"""Coverage report that distinguishes metadata from sampled executable evidence."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from .collect import epoch
from .store import checkpoint


def _month(value: str | None) -> str | None:
    return value[:7] if value else None


def audit(db: sqlite3.Connection, series: list[str], years: list[int]) -> dict:
    report: dict = {"series_year": [], "gate_2025_cpi": {}}
    for ticker in series:
        for year in years:
            markets = db.execute("SELECT * FROM markets WHERE series_ticker=? AND substr(settlement_ts,1,4)=?",
                                 (ticker, str(year))).fetchall()
            if not markets:
                report["series_year"].append({"series": ticker, "year": year, "contracts": 0,
                                               "status": "no market metadata"})
                continue
            ids = [m["ticker"] for m in markets]
            selected = db.execute("SELECT * FROM sample_scope WHERE ticker IN (SELECT ticker FROM markets WHERE series_ticker=? AND substr(settlement_ts,1,4)=?)",
                                  (ticker, str(year))).fetchall()
            sampled = {r["ticker"]: r for r in selected}
            closes = [m["settlement_ts"] for m in markets if m["settlement_ts"]]
            months = {_month(m["settlement_ts"]) for m in markets}
            monthly = defaultdict(lambda: {"events": set(), "valid_quotes": 0, "trades": 0})
            for m in markets:
                month = _month(m["settlement_ts"])
                if month:
                    monthly[month]["events"].add(m["event_ticker"])
            minute_bars = bid_ask_bars = valid_bars = post_close_bars = trade_count = 0
            spreads: list[float] = []
            quote_dates: set[str] = set()
            for m in markets:
                if m["ticker"] not in sampled:
                    continue
                month = _month(m["settlement_ts"])
                close = epoch(m["close_time"])
                candles = db.execute("SELECT * FROM candles WHERE ticker=? AND period_minutes=1", (m["ticker"],))
                for c in candles:
                    minute_bars += 1
                    if close is None or c["end_ts"] > close:
                        post_close_bars += 1
                        continue
                    bid = float(c["yes_bid"]) if c["yes_bid"] is not None else None
                    ask = float(c["yes_ask"]) if c["yes_ask"] is not None else None
                    if bid is not None and ask is not None:
                        bid_ask_bars += 1
                    if bid is None or ask is None or not (0 < bid < ask < 1):
                        continue
                    valid_bars += 1
                    spreads.append(ask - bid)
                    quote_dates.add(dt.datetime.fromtimestamp(c["end_ts"], dt.timezone.utc).date().isoformat())
                    if month:
                        monthly[month]["valid_quotes"] += 1
                n = db.execute("SELECT count(*) FROM trades WHERE ticker=?", (m["ticker"],)).fetchone()[0]
                trade_count += n
                if month:
                    monthly[month]["trades"] += n
            all_months = [f"{year}-{month:02}" for month in range(1, 13)]
            error_count = db.execute("SELECT count(*) FROM errors WHERE url LIKE ?", (f"%{ticker}%",)).fetchone()[0]
            volume = sum(float(m["volume_fp"] or 0) for m in markets)
            item = {
                "series": ticker, "year": year, "contracts": len(ids),
                "independent_events": len({m["event_ticker"] for m in markets}),
                "earliest_settlement": min(closes) if closes else None,
                "latest_settlement": max(closes) if closes else None,
                "nonzero_volume_contracts": sum(float(m["volume_fp"] or 0) > 0 for m in markets),
                "actual_contract_volume": round(volume, 2),
                "sampled_contracts": len(sampled),
                "sample_selection": sorted({r["selection"] for r in selected}),
                "sample_candles_complete": sum(r["candles_complete"] for r in selected),
                "sample_trades_complete": sum(r["trades_complete"] for r in selected),
                "one_minute_candles": minute_bars,
                "one_minute_bid_ask_observations": bid_ask_bars,
                "valid_two_sided_preclose_quotes": valid_bars,
                "post_close_candles_excluded": post_close_bars,
                "unique_sampled_quote_days": len(quote_dates),
                "sampled_trade_prints": trade_count,
                "median_spread": round(statistics.median(spreads), 4) if spreads else None,
                "p90_spread": round(sorted(spreads)[int(.9 * (len(spreads)-1))], 4) if spreads else None,
                "quote_sparsity_in_sample": round(1-valid_bars/max(1, minute_bars-post_close_bars), 4),
                "binary_outcomes": sum(m["result"] in ("yes", "no") for m in markets),
                "current_rule_text_present": sum(bool(m["rules_primary"] and m["rules_secondary"]) for m in markets),
                "historical_rule_versions_verified": sum(m["historical_rules_verified"] for m in markets),
                "months_without_settled_events": [x for x in all_months if x not in months],
                "months_without_sampled_valid_quotes": [x for x in all_months if monthly[x]["valid_quotes"] == 0],
                "months_without_sampled_trades": [x for x in all_months if monthly[x]["trades"] == 0],
                "download_errors": error_count,
                "monthly": {k: {"events": len(v["events"]), "valid_quotes": v["valid_quotes"],
                                 "trades": v["trades"]} for k, v in sorted(monthly.items())},
                "historical_depth_available": False,
                "sample_fills_proven": False,
            }
            report["series_year"].append(item)
            if ticker == "KXCPI" and year == 2025:
                report["gate_2025_cpi"] = {
                    "twelve_settlement_months_with_real_preclose_quotes_and_trades":
                    (checkpoint(db, "markets:historical:KXCPI") == "DONE"
                     and checkpoint(db, "markets:live:KXCPI") == "DONE"
                     and len(sampled) == len(markets)
                     and all(r["selection"] == "all" and r["candles_complete"] and r["trades_complete"]
                             for r in selected)
                     and all(monthly[x]["events"] and monthly[x]["valid_quotes"] and monthly[x]["trades"]
                             for x in all_months)),
                    "sampled_contracts": len(sampled), "independent_events": item["independent_events"],
                    "caveat": "Quote sample is only the downloaded lookback window; minute candles have no displayed depth or proven fills.",
                }
    return report


def save_report(path: str | Path, report: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
