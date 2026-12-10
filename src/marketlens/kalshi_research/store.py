"""SQLite evidence store; every parsed row points back to a hashed API response."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from .api import Response, utc_now
from . import DATASET_VERSION

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS responses (
 id INTEGER PRIMARY KEY, url TEXT NOT NULL, collected_at TEXT NOT NULL,
 status INTEGER NOT NULL, sha256 TEXT NOT NULL, dataset_version TEXT NOT NULL,
 raw_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS errors (
 id INTEGER PRIMARY KEY, url TEXT NOT NULL, collected_at TEXT NOT NULL,
 status INTEGER, message TEXT NOT NULL, retryable INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoints (
 key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS series (
 ticker TEXT PRIMARY KEY, raw_json TEXT NOT NULL, response_id INTEGER NOT NULL REFERENCES responses(id)
);
CREATE TABLE IF NOT EXISTS markets (
 ticker TEXT PRIMARY KEY, event_ticker TEXT NOT NULL, series_ticker TEXT NOT NULL,
 tier TEXT NOT NULL, close_time TEXT, settlement_ts TEXT, result TEXT,
 volume_fp TEXT, rules_primary TEXT, rules_secondary TEXT,
 historical_rules_verified INTEGER NOT NULL DEFAULT 0,
 raw_json TEXT NOT NULL, response_id INTEGER NOT NULL REFERENCES responses(id)
);
CREATE INDEX IF NOT EXISTS markets_series_year ON markets(series_ticker, settlement_ts);
CREATE TABLE IF NOT EXISTS candles (
 ticker TEXT NOT NULL, period_minutes INTEGER NOT NULL, end_ts INTEGER NOT NULL,
 yes_bid TEXT, yes_ask TEXT, volume_fp TEXT, raw_json TEXT NOT NULL,
 response_id INTEGER NOT NULL REFERENCES responses(id),
 PRIMARY KEY(ticker,period_minutes,end_ts)
);
CREATE INDEX IF NOT EXISTS candles_ticker_time ON candles(ticker,end_ts);
CREATE TABLE IF NOT EXISTS trades (
 trade_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, created_time TEXT NOT NULL,
 yes_price TEXT, count_fp TEXT, is_block_trade INTEGER,
 raw_json TEXT NOT NULL, response_id INTEGER NOT NULL REFERENCES responses(id)
);
CREATE INDEX IF NOT EXISTS trades_ticker_time ON trades(ticker,created_time);
CREATE TABLE IF NOT EXISTS sample_scope (
 ticker TEXT PRIMARY KEY, selection TEXT NOT NULL, lookback_days INTEGER NOT NULL,
 period_minutes INTEGER NOT NULL, candles_complete INTEGER NOT NULL DEFAULT 0,
 trades_complete INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS shadow (
 id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, before_at TEXT NOT NULL,
 after_at TEXT NOT NULL, latency_ms REAL NOT NULL, status TEXT,
 book_response_id INTEGER NOT NULL REFERENCES responses(id),
 market_response_id INTEGER NOT NULL REFERENCES responses(id),
 trade_response_id INTEGER REFERENCES responses(id),
 follow_book_response_id INTEGER REFERENCES responses(id),
 follow_at TEXT, decision_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portwatch_daily (
 portid TEXT NOT NULL, observed_date TEXT NOT NULL, n_total INTEGER NOT NULL,
 n_container INTEGER, n_dry_bulk INTEGER, n_general_cargo INTEGER,
 n_roro INTEGER, n_tanker INTEGER,
 publication_at TEXT, revision_verified INTEGER NOT NULL DEFAULT 0,
 raw_json TEXT NOT NULL, response_id INTEGER NOT NULL REFERENCES responses(id),
 PRIMARY KEY(portid,observed_date)
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    existing_shadow_columns = {row[1] for row in db.execute("PRAGMA table_info(shadow)")}
    for name, kind in (("follow_book_response_id", "INTEGER"), ("follow_at", "TEXT")):
        if name not in existing_shadow_columns:
            db.execute(f"ALTER TABLE shadow ADD COLUMN {name} {kind}")
    db.commit()
    return db


def record_response(db: sqlite3.Connection, response: Response) -> int:
    raw = json.dumps(response.body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    cur = db.execute(
        "INSERT INTO responses(url,collected_at,status,sha256,dataset_version,raw_json) VALUES(?,?,?,?,?,?)",
        (response.url, response.collected_at, response.status, digest, DATASET_VERSION, raw),
    )
    return int(cur.lastrowid)


def record_error(db: sqlite3.Connection, url: str, status: int | None, message: str) -> None:
    db.execute("INSERT INTO errors(url,collected_at,status,message,retryable) VALUES(?,?,?,?,?)",
               (url, utc_now(), status, message[:1000], int(status is None or status == 429 or status >= 500)))
    db.commit()


def checkpoint(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM checkpoints WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_checkpoint(db: sqlite3.Connection, key: str, value: str) -> None:
    db.execute("INSERT INTO checkpoints VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
               (key, value, utc_now()))
    db.commit()


def price(value: dict | None, key: str = "close") -> str | None:
    value = value or {}
    raw = value.get(key + "_dollars", value.get(key))
    return str(raw) if raw is not None else None
