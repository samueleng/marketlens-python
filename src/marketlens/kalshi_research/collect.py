"""Resumable public-data collection. No authenticated API methods exist here."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections import defaultdict
from urllib.parse import quote

from .api import APIError, PublicClient
from .store import checkpoint, price, record_error, record_response


def epoch(value: str | None) -> int | None:
    if not value:
        return None
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("exchange timestamp must include UTC offset")
    return int(parsed.timestamp())


def _get(client: PublicClient, db: sqlite3.Connection, path: str, params: dict | None = None):
    try:
        return client.get(path, params)
    except APIError as exc:
        record_error(db, exc.url, exc.status, exc.detail)
        raise


def collect_series(client: PublicClient, db: sqlite3.Connection, ticker: str) -> None:
    response = _get(client, db, "/series/" + quote(ticker, safe=""))
    item = response.body["series"]
    with db:
        rid = record_response(db, response)
        db.execute("INSERT INTO series VALUES(?,?,?) ON CONFLICT(ticker) DO UPDATE SET raw_json=excluded.raw_json,response_id=excluded.response_id",
                   (ticker, json.dumps(item, ensure_ascii=False), rid))


def collect_cutoff(client: PublicClient, db: sqlite3.Connection) -> dict:
    response = _get(client, db, "/historical/cutoff")
    with db:
        record_response(db, response)
    return response.body


def collect_markets(client: PublicClient, db: sqlite3.Connection, series: str,
                    tier: str, *, refresh: bool = False) -> int:
    if tier not in ("historical", "live"):
        raise ValueError("tier")
    key = f"markets:{tier}:{series}"
    cursor = None if refresh else checkpoint(db, key)
    if cursor == "DONE":
        return 0
    path = "/historical/markets" if tier == "historical" else "/markets"
    pages = 0
    seen = set()
    while True:
        params = {"series_ticker": series, "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        response = _get(client, db, path, params)
        items = response.body.get("markets")
        if not isinstance(items, list):
            raise ValueError(f"missing markets array at {response.url}")
        next_cursor = response.body.get("cursor") or ""
        if not items and next_cursor:
            raise ValueError(f"empty market page with cursor at {response.url}")
        if next_cursor in seen:
            raise ValueError(f"repeated cursor at {response.url}")
        seen.add(next_cursor)
        with db:
            rid = record_response(db, response)
            for m in items:
                db.execute("""INSERT INTO markets(ticker,event_ticker,series_ticker,tier,close_time,settlement_ts,result,
                    volume_fp,rules_primary,rules_secondary,raw_json,response_id)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(ticker) DO UPDATE SET event_ticker=excluded.event_ticker,
                    series_ticker=excluded.series_ticker,tier=excluded.tier,close_time=excluded.close_time,
                    settlement_ts=excluded.settlement_ts,result=excluded.result,volume_fp=excluded.volume_fp,
                    rules_primary=excluded.rules_primary,rules_secondary=excluded.rules_secondary,
                    raw_json=excluded.raw_json,response_id=excluded.response_id
                    WHERE excluded.tier='historical' OR markets.tier!='historical'""",
                    (m["ticker"], m.get("event_ticker") or "", series, tier,
                     m.get("close_time"), m.get("settlement_ts"), m.get("result"),
                     str(m.get("volume_fp", m.get("volume", "0"))),
                     m.get("rules_primary"), m.get("rules_secondary"),
                     json.dumps(m, ensure_ascii=False), rid))
            db.execute("INSERT INTO checkpoints VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                       (key, next_cursor or "DONE", response.collected_at))
        pages += 1
        if not next_cursor:
            return pages
        cursor = next_cursor


def choose_markets(db: sqlite3.Connection, series: str, year: int, selection: str) -> list[sqlite3.Row]:
    rows = db.execute("SELECT * FROM markets WHERE series_ticker=? AND substr(settlement_ts,1,4)=? AND result IN ('yes','no') ORDER BY event_ticker,ticker",
                      (series, str(year))).fetchall()
    if selection == "all":
        return rows
    if selection not in ("top-volume-audit", "fixed-threshold"):
        raise ValueError("selection must be all, fixed-threshold or top-volume-audit")
    by_event = defaultdict(list)
    for row in rows:
        by_event[row["event_ticker"]].append(row)
    if selection == "top-volume-audit":
        # Ex-post selection is permissible only for a coverage audit, never for a backtest.
        return [max(group, key=lambda r: float(r["volume_fp"] or 0)) for group in by_event.values()]
    # Threshold choice uses contract metadata, never final volume or outcome.
    return [min(group, key=lambda r: (abs(float(json.loads(r["raw_json"]).get("floor_strike") or 0)-0.2), r["ticker"]))
            for group in by_event.values()]


def collect_candles(client: PublicClient, db: sqlite3.Connection, market: sqlite3.Row,
                    period: int, lookback_days: int, *, refresh: bool = False) -> bool:
    if period not in (1, 60, 1440):
        raise ValueError("period must be 1, 60 or 1440")
    ticker = market["ticker"]
    meta = json.loads(market["raw_json"])
    close = epoch(market["close_time"])
    opened = epoch(meta.get("open_time"))
    if close is None or opened is None or opened >= close:
        record_error(db, ticker, None, "missing/invalid open or close time")
        return False
    start = max(opened, close - lookback_days * 86400)
    # Bounded at 4,900 periods, with one-period overlap deduplicated by primary key.
    step = period * 60 * 4899
    for chunk_start in range(start, close, step):
        chunk_end = min(close, chunk_start + step)
        key = f"candles:{ticker}:{period}:{chunk_start}:{chunk_end}"
        if not refresh and checkpoint(db, key) == "DONE":
            continue
        if market["tier"] == "historical":
            path = f"/historical/markets/{quote(ticker, safe='')}/candlesticks"
        else:
            path = f"/series/{quote(market['series_ticker'], safe='')}/markets/{quote(ticker, safe='')}/candlesticks"
        response = _get(client, db, path,
                        {"start_ts": chunk_start, "end_ts": chunk_end, "period_interval": period})
        items = response.body.get("candlesticks")
        if not isinstance(items, list):
            raise ValueError(f"missing candlesticks array at {response.url}")
        with db:
            rid = record_response(db, response)
            for candle in items:
                db.execute("""INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(ticker,period_minutes,end_ts) DO UPDATE SET
                    yes_bid=excluded.yes_bid,yes_ask=excluded.yes_ask,volume_fp=excluded.volume_fp,
                    raw_json=excluded.raw_json,response_id=excluded.response_id""",
                    (ticker, period, int(candle["end_period_ts"]),
                     price(candle.get("yes_bid")), price(candle.get("yes_ask")),
                     str(candle.get("volume_fp", candle.get("volume", "0"))),
                     json.dumps(candle, ensure_ascii=False), rid))
            db.execute("INSERT INTO checkpoints VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                       (key, "DONE", response.collected_at))
    return True


def collect_trades(client: PublicClient, db: sqlite3.Connection, ticker: str,
                   tier: str, *, max_pages: int = 0, refresh: bool = False) -> bool:
    path = "/historical/trades" if tier == "historical" else "/markets/trades"
    key = f"trades:{tier}:{ticker}"
    cursor = None if refresh else checkpoint(db, key)
    if cursor == "DONE":
        return True
    seen = set()
    pages = 0
    while True:
        params = {"ticker": ticker, "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        response = _get(client, db, path, params)
        items = response.body.get("trades")
        if not isinstance(items, list):
            raise ValueError(f"missing trades array at {response.url}")
        next_cursor = response.body.get("cursor") or ""
        if not items and next_cursor:
            raise ValueError(f"empty trade page with cursor at {response.url}")
        if next_cursor in seen:
            raise ValueError(f"repeated trade cursor at {response.url}")
        seen.add(next_cursor)
        with db:
            rid = record_response(db, response)
            for trade in items:
                db.execute("""INSERT OR IGNORE INTO trades VALUES(?,?,?,?,?,?,?,?)""",
                           (trade["trade_id"], trade["ticker"], trade["created_time"],
                            str(trade.get("yes_price_dollars", "")), str(trade.get("count_fp", "")),
                            int(bool(trade.get("is_block_trade"))),
                            json.dumps(trade, ensure_ascii=False), rid))
            db.execute("INSERT INTO checkpoints VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                       (key, next_cursor or "DONE", response.collected_at))
        pages += 1
        if not next_cursor:
            return True
        if max_pages and pages >= max_pages:
            return False
        cursor = next_cursor


def collect_sample(client: PublicClient, db: sqlite3.Connection, series: str, year: int,
                   selection: str, lookback_days: int, period: int, max_trade_pages: int = 0,
                   skip_trades: bool = False, event_ticker: str | None = None) -> dict:
    selected = choose_markets(db, series, year, selection)
    if event_ticker is not None:
        selected = [m for m in selected if m["event_ticker"] == event_ticker]
        if not selected:
            raise ValueError(f"no settled {series} markets in {year} for {event_ticker}")
    errors = 0
    for i, market in enumerate(selected, 1):
        ticker = market["ticker"]
        db.execute("INSERT INTO sample_scope(ticker,selection,lookback_days,period_minutes) VALUES(?,?,?,?) ON CONFLICT(ticker) DO UPDATE SET selection=CASE WHEN excluded.selection='all' THEN 'all' ELSE sample_scope.selection END",
                   (ticker, selection, lookback_days, period))
        db.commit()
        try:
            complete = collect_candles(client, db, market, period, lookback_days)
            db.execute("UPDATE sample_scope SET candles_complete=? WHERE ticker=?", (int(complete), ticker))
            db.commit()
            if not skip_trades:
                # Market and trade handoffs are independent: query both trade tiers.
                historical = collect_trades(client, db, ticker, "historical", max_pages=max_trade_pages)
                live = collect_trades(client, db, ticker, "live", max_pages=max_trade_pages)
                db.execute("UPDATE sample_scope SET trades_complete=? WHERE ticker=?",
                           (int(historical and live), ticker))
                db.commit()
        except (APIError, ValueError, KeyError) as exc:
            errors += 1
            if not isinstance(exc, APIError):
                record_error(db, ticker, None, str(exc))
        if i % 10 == 0 or i == len(selected):
            print(f"{series} {year}: {i}/{len(selected)} markets; {errors} errors", flush=True)
    return {"selected": len(selected), "errors": errors}
