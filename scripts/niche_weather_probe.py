"""Exploratory, trade-print-only screen for repeated Polymarket weather events.

This is deliberately not an executable backtest: a historical taker print does
not prove that a new order could have bought at the same price or size.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb


CITIES = {
    "nyc-daily-weather": "America/New_York",
    "london-daily-weather": "Europe/London",
}
DATE_RE = re.compile(r"-on-([a-z]+)-(\d{1,2})(?:-(\d{2,4}))?$")
MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
MONTHS.update({name[:3]: number for name, number in list(MONTHS.items())})


def event_date(ticker: str, listed_at: datetime) -> date:
    match = DATE_RE.search(ticker)
    if match is None:
        raise ValueError(f"Cannot parse event date: {ticker}")
    month = MONTHS[match.group(1)]
    day = int(match.group(2))
    year_text = match.group(3)
    if year_text and len(year_text) != 3:
        year = int(year_text)
        if year < 100:
            year += 2000
    else:
        year = listed_at.year + (month == 1 and listed_at.month == 12)
    return date(year, month, day)


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"events": 0, "wins": 0, "gross_dollars_per_contract": None,
                "after_1c_slip_dollars_per_contract": None, "total_after_1c_slip": None}
    gross = sum(int(row["winner"]) - row["price"] for row in rows)
    return {
        "events": len(rows),
        "wins": sum(row["winner"] for row in rows),
        "gross_dollars_per_contract": round(gross / len(rows), 6),
        "after_1c_slip_dollars_per_contract": round(gross / len(rows) - 0.01, 6),
        "total_after_1c_slip": round(gross - 0.01 * len(rows), 6),
    }


def is_early(timestamp: datetime, ticker: str, listed_at: datetime, series: str) -> bool:
    local_start = datetime.combine(event_date(ticker, listed_at), time.min,
                                   tzinfo=ZoneInfo(CITIES[series]))
    return timestamp.astimezone(local_start.tzinfo) <= local_start - timedelta(hours=24)


def run(data_dir: Path) -> dict:
    trades = str(data_dir / "trades/year=*/month=*/day=*/data.parquet")
    events = str(data_dir / "events.parquet")
    markets = str(data_dir / "markets.parquet")
    query = """
      SELECT t.event_id, e.series_id, e.event_ticker, e.event_start_time,
             t.trade_id, t.timestamp, t.price, t.quantity, t.winner,
             m.outcome_yes
      FROM read_parquet(?) t
      JOIN read_parquet(?) e ON t.event_id=e.event_id
      JOIN read_parquet(?) m ON try_cast(t.market_id AS BIGINT)=m.market_id
      WHERE e.series_id IN ('nyc-daily-weather', 'london-daily-weather')
        AND t.year IN (2025, 2026)
        AND t.outcome='No' AND t.taker_bought=true
        AND t.price BETWEEN 0.80 AND 0.95 AND t.quantity >= 10
        AND m.outcome_yes IS NOT NULL
      ORDER BY t.timestamp, t.trade_id
    """
    con = duckdb.connect()
    candidates = con.execute(query, [trades, events, markets]).fetchall()
    chosen = {}
    rejected = defaultdict(int)
    for (event_id, series, ticker, listed_at, trade_id, timestamp, price,
         quantity, winner, outcome_yes) in candidates:
        if event_id in chosen:
            continue
        if bool(winner) != (not outcome_yes):
            rejected["inconsistent_outcome"] += 1
            continue
        try:
            event_day = event_date(ticker, listed_at)
            early = is_early(timestamp, ticker, listed_at, series)
        except (KeyError, ValueError):
            rejected["unparsed_date"] += 1
            continue
        # Event-level rule is fixed before outcome: one first qualifying print,
        # at least 24 hours before the local calendar day being forecast.
        if not early:
            rejected["too_late"] += 1
            continue
        chosen[event_id] = {
            "event_id": event_id, "series": series, "ticker": ticker,
            "trade_id": trade_id, "timestamp": timestamp.isoformat(),
            "price": price, "quantity": quantity, "winner": bool(winner),
            "year": event_day.year,
        }
    by_year = {str(year): summarize([r for r in chosen.values() if r["year"] == year])
               for year in (2025, 2026)}
    by_city_year = {
        f"{city}:{year}": summarize([r for r in chosen.values()
                                     if r["series"] == city and r["year"] == year])
        for city in CITIES for year in (2025, 2026)
    }
    manifest = data_dir / "manifest.json"
    return {
        "definition": "First observed taker-bought NO trade per event, 80-95c, >=10 shares, >=24h before local event day; one share per event at printed price",
        "limitations": "Trade prints are not quotes; zero fees assumed; 1c adverse price sensitivity only; sampled days; selected city series; no fill proof; 2026 only Q1",
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "candidate_prints": len(candidates), "selected_events": len(chosen),
        "rejected": dict(rejected), "by_year": by_year,
        "by_city_year": by_city_year,
        "selected": list(chosen.values()),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("output/winning-trader-data"))
    parser.add_argument("--out", type=Path, default=Path("output/sgx-discovery/niche-weather-probe.json"))
    parser.add_argument("--ledger-out", type=Path,
                        default=Path("reports/sgx-discovery/niche-weather-ledger.csv"))
    args = parser.parse_args()
    result = run(args.data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.ledger_out.parent.mkdir(parents=True, exist_ok=True)
    fields = ("series", "ticker", "timestamp", "price", "quantity", "winner", "year")
    with args.ledger_out.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({field: row[field] for field in fields} for row in result["selected"])
    print(json.dumps({k: v for k, v in result.items() if k != "selected"}, indent=2))


if __name__ == "__main__":
    main()
