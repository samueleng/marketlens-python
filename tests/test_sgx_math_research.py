import datetime as dt
import json
import sqlite3

import pytest

pytest.importorskip("qtmath")

from marketlens.sgx_math_research import (binary_net_pnl, fed_probability,
                                          lower_net_edge, rate_events, scan)
from marketlens.kalshi_research.collect import epoch


def _event(n, change):
    return {"event": f"E{n}", "settlement_ts": n*1000,
            "change_pct_points": change}


def test_binary_payoff_units_cost_and_contract_count():
    assert binary_net_pnl("yes", "yes", .60, 10) == pytest.approx(3.83)
    assert binary_net_pnl("no", "yes", .60, 10) == pytest.approx(-6.17)
    assert lower_net_edge(.7, .6, 10) > lower_net_edge(.7, .63, 10)
    assert binary_net_pnl("yes", "yes", .63, 10) < binary_net_pnl("yes", "yes", .60, 10)
    with pytest.raises(ValueError):
        binary_net_pnl("maybe", "yes", .6, 10)


def test_bayesian_threshold_probability_is_monotone():
    history = [_event(i, [.25, 0, -.25, 0, .25][i % 5]) for i in range(1, 25)]
    low = fed_probability(history, 4.0, 3.75, False)
    high = fed_probability(history, 4.0, 4.00, False)
    assert low["p_yes"] >= high["p_yes"]
    assert low["p05_yes"] >= high["p05_yes"]
    assert low["p95_yes"] >= high["p95_yes"]
    assert 0 <= high["p05_yes"] < high["p_yes"] < high["p95_yes"] <= 1


def test_rate_label_uses_after_rate_but_prior_uses_earlier_day():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE markets(event_ticker TEXT,close_time TEXT,settlement_ts TEXT,"
               "series_ticker TEXT,result TEXT)")
    db.execute("INSERT INTO markets VALUES(?,?,?,?,?)",
               ("FED-25JAN", "2025-01-29T18:00:00Z", "2025-01-29T20:00:00Z",
                "KXFED", "yes"))
    rates = {dt.date(2025, 1, 27): 4.5, dt.date(2025, 1, 28): 9.0,
             dt.date(2025, 1, 31): 4.25}
    events = rate_events(db, rates)
    assert events[0]["prior_upper_pct"] == 4.5
    assert events[0]["after_upper_pct"] == 4.25
    assert events[0]["change_pct_points"] == -.25


def test_scanner_retains_all_missing_threshold_horizon_rows():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE markets(ticker TEXT,event_ticker TEXT,series_ticker TEXT,"
               "close_time TEXT,settlement_ts TEXT,result TEXT,raw_json TEXT)")
    db.execute("CREATE TABLE candles(ticker TEXT,period_minutes INTEGER,end_ts INTEGER,"
               "yes_bid REAL,yes_ask REAL)")
    for strike in (4.0, 4.25):
        db.execute("INSERT INTO markets VALUES(?,?,?,?,?,?,?)",
                   (f"FED-25JAN-T{strike}", "FED-25JAN", "KXFED",
                    "2025-01-29T18:00:00Z", "2025-01-29T20:00:00Z", "no",
                    json.dumps({"floor_strike": strike})))
    rates = {dt.date(2025, 1, 27): 4.25, dt.date(2025, 1, 31): 4.0}
    rows, trades = scan(db, rates)
    assert len(rows) == 8
    assert all(r["status"] == "missing_signal_quote" for r in rows)
    assert not trades


def test_scanner_excludes_future_settled_transition(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE markets(ticker TEXT,event_ticker TEXT,series_ticker TEXT,"
               "close_time TEXT,settlement_ts TEXT,result TEXT,raw_json TEXT)")
    db.execute("CREATE TABLE candles(ticker TEXT,period_minutes INTEGER,end_ts INTEGER,"
               "yes_bid REAL,yes_ask REAL)")
    close = epoch("2025-01-29T18:00:00Z")
    signal = close-86400
    db.execute("INSERT INTO markets VALUES(?,?,?,?,?,?,?)",
               ("FED-25JAN-T4.00", "FED-25JAN", "KXFED",
                "2025-01-29T18:00:00Z", "2025-01-29T20:00:00Z", "yes",
                json.dumps({"floor_strike": 4.0})))
    db.executemany("INSERT INTO candles VALUES(?,?,?,?,?)",
                   [("FED-25JAN-T4.00", 1, signal, .40, .45),
                    ("FED-25JAN-T4.00", 1, signal+60, .40, .45)])
    old = [{**_event(i, 0), "settlement_ts": signal-100000+i*1000}
           for i in range(1, 13)]
    future = {**_event(13, -5), "settlement_ts": signal+1}
    current = {"event": "FED-25JAN", "settlement_ts": close+7200,
               "prior_upper_pct": 4.25, "after_upper_pct": 4.25,
               "change_pct_points": 0}
    monkeypatch.setattr("marketlens.sgx_math_research.rate_events",
                        lambda _db, _rates: old+[future, current])
    rows, _ = scan(db, {})
    quoted = [r for r in rows if r["p_yes"] is not None]
    assert len(quoted) == 1
    assert quoted[0]["training_events"] == 12
    assert quoted[0]["training_last_settlement_ts"] < quoted[0]["signal_ts"]
