"""Synthetic fixtures prove software invariants, never historical returns."""
from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from marketlens.kalshi_research.api import APIError, Response
from marketlens.kalshi_research.collect import collect_trades, epoch
from marketlens.kalshi_research.execution import (
    Ledger, Quote, Scenario, Signal, choose_next_quote, implied_asks,
    passive_fill_evidence, pricing_study, round_up_tick, run_scenario, taker_fee, walk_book,
)
from marketlens.kalshi_research.research import _prior_outcomes
from marketlens.kalshi_research.store import connect, record_response


def signal(ticker="A", observed=100, size=10):
    return Signal(ticker, "E", observed, "yes", .8, .7, .9, size, "test")


def market(ticker="A", result="yes", close=300, settle=400):
    return {"ticker": ticker, "event_ticker": "E", "close_ts": close,
            "settlement_ts": settle, "result": result}


def test_no_same_bar_or_post_close_fill():
    with pytest.raises(ValueError, match="UTC offset"):
        epoch("2025-01-01T00:00:00")
    s = signal()
    scenario = Scenario("test", 0, 0, 1)
    assert choose_next_quote(s, [Quote("A", 100, .2, .3)], 300, scenario) is None
    assert choose_next_quote(s, [Quote("A", 301, .2, .3)], 300, scenario) is None
    assert choose_next_quote(s, [Quote("B", 120, .2, .3)], 300, scenario) is None
    assert choose_next_quote(s, [Quote("A", 120, .2, .3)], 300, scenario).end_ts == 120


def test_invalid_next_state_and_missing_gap_do_not_become_favorable():
    s = signal()
    scenario = Scenario("test", 0, 0, 1, max_observation_delay=30)
    assert choose_next_quote(s, [Quote("A", 120, .5, .5), Quote("A", 130, .2, .3)], 300, scenario) is None
    assert choose_next_quote(s, [Quote("A", 200, .2, .3)], 300, scenario) is None


def test_yes_no_complements_and_exact_opposite_depth():
    book = {"orderbook_fp": {"yes_dollars": [["0.45", "2"], ["0.44", "9"]],
                             "no_dollars": [["0.40", "3"], ["0.38", "10"]]}}
    asks = implied_asks(book)
    assert asks["yes_ask_ladder"][0] == (.6, 3)
    assert asks["no_ask_ladder"][0] == (.55, 2)
    walk = walk_book(book, "yes", 5)
    assert walk["displayed_supported_quantity"] == 5
    assert walk["levels"] == [{"price": .6, "quantity": 3.0},
                              {"price": .62, "quantity": 2.0}]
    assert not walk["fill_proven"]
    assert walk_book(book, "yes", 20)["unavailable_quantity"] == 7


def test_fee_rounding_and_unverified_fee_status():
    assert taker_fee(.5, 1) == .02
    assert taker_fee(.5, 100) == 1.75
    assert taker_fee(.5, 1, unit="0.0001") == .0175
    assert not run_scenario([], {}, {}, Scenario("test", 0, 0, 1))["fee_schedule_verified"]
    assert round_up_tick(.301, .01) == .31
    assert round_up_tick(.301, .001) == .301


def test_pricing_study_is_not_a_fill():
    result = pricing_study(signal(), Quote("A", 100, .2, .3))
    assert result["status"] == "pricing_only"
    assert result["observed_ask"] == .3
    assert not result["fill_proven"]
    with pytest.raises(ValueError, match="mismatch"):
        pricing_study(signal(), Quote("B", 100, .2, .3))


def test_no_after_close_and_cross_market_execution():
    ledger = Ledger(100, 100)
    with pytest.raises(ValueError, match="cross-market"):
        ledger.enter(signal(), Quote("A", 120, .2, .3), market("B"), Scenario("test", 0, 0, 1))
    assert ledger.enter(signal(), Quote("A", 300, .2, .3), market(), Scenario("test", 0, 0, 1))["status"] == "after_close"
    assert ledger.cash == 100


def test_cash_collateral_partial_and_settlement_ledger():
    ledger = Ledger(6, 4)
    s = signal(size=20)
    row = ledger.enter(s, Quote("A", 120, .2, .3), market(), Scenario("test", 0, 0, 1))
    assert row["status"] == "fill_unknown"
    assert 0 < row["quantity"] < 20
    assert row["unfilled_quantity"] == 20-row["quantity"]
    assert ledger.cash >= 0
    assert ledger.committed_by_event["E"] <= 4
    before = ledger.cash
    ledger.settle_until(300)
    assert ledger.cash == before
    ledger.settle_until(400)
    assert ledger.reconcile()
    assert len([r for r in ledger.rows if r["kind"] == "settlement"]) == 1


def test_no_side_collateral_and_loss_accounting():
    s = Signal("A", "E", 100, "no", .1, .05, .2, 5, "test")
    q = Quote("A", 120, .8, .9)  # NO ask = 0.2, not a YES short-credit.
    ledger = Ledger(10, 10)
    row = ledger.enter(s, q, market(result="yes"), Scenario("test", 0, 0, 1))
    assert row["status"] == "fill_unknown"
    assert row["cash_change"] < 0
    ledger.settle_until(400)
    assert ledger.cash < 10
    assert ledger.reconcile()


def test_run_scenario_reconciles_without_proven_fills():
    s = signal()
    quotes = {"A": [Quote("A", 100, .2, .3), Quote("A", 180, .2, .31)]}
    report = run_scenario([s], quotes, {"A": market()}, Scenario("test", 60, 0, 1))
    assert report["conditional_entries"] == 1
    assert report["pnl_reconciles"]
    assert not report["fill_proven"]
    assert report["rows"][0]["timestamp"] > s.observed_end_ts


def test_passive_trade_through_is_never_proof():
    trade = {"ticker": "A", "created_ts": 150, "yes_price_dollars": "0.29",
             "count_fp": "20", "is_block_trade": False}
    result = passive_fill_evidence("A", "yes", .3, 10, 100, 300, [trade], assumed_queue_ahead=5)
    assert result["status"] == "possible_fill"
    assert result["likely_under_assumed_queue"]
    assert not result["fill_proven"]
    assert passive_fill_evidence("B", "yes", .3, 10, 100, 300, [trade])["status"] == "no_fill_supported_by_evidence"


def test_source_hash_and_trades_handoff_dedup(tmp_path):
    db = connect(tmp_path/"sample.sqlite")
    data = {"trades": [{"trade_id": "id", "ticker": "A", "created_time": "2025-01-01T00:00:00Z",
                        "yes_price_dollars": "0.4", "count_fp": "1"}], "cursor": ""}
    class Client:
        def get(self, path, params):
            return Response("https://example.com"+path, data, "2025-01-02T00:00:00Z", 200)
    assert collect_trades(Client(), db, "A", "historical")
    assert collect_trades(Client(), db, "A", "live")
    assert db.execute("SELECT count(*) FROM trades").fetchone()[0] == 1
    row = db.execute("SELECT raw_json,sha256 FROM responses LIMIT 1").fetchone()
    assert hashlib.sha256(row["raw_json"].encode()).hexdigest() == row["sha256"]
    db.close()


def test_http_failure_recorded_not_interpreted_as_no_trades(tmp_path):
    db = connect(tmp_path/"sample.sqlite")
    class Client:
        def get(self, path, params):
            raise APIError("https://example.com"+path, 503, "down")
    from marketlens.kalshi_research.collect import _get
    with pytest.raises(APIError):
        _get(Client(), db, "/historical/trades", {"ticker": "A"})
    assert db.execute("SELECT count(*) FROM errors").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM trades").fetchone()[0] == 0
    db.close()


def test_only_prior_settled_exact_strike_outcomes_enter_base_rate(tmp_path):
    db = connect(tmp_path/"sample.sqlite")
    rows = [
        ("A", "E1", "2024-01-01T00:00:00Z", "yes", .2),
        ("B", "E2", "2026-01-01T00:00:00Z", "no", .2),
        ("C", "E3", "2024-01-01T00:00:00Z", "no", .3),
    ]
    for ticker, event, settled, result, strike in rows:
        db.execute("""INSERT INTO markets(ticker,event_ticker,series_ticker,tier,settlement_ts,result,
            volume_fp,raw_json,response_id) VALUES(?,?,?,?,?,?,?,?,?)""",
            (ticker, event, "KXCPI", "historical", settled, result, "999999",
             json.dumps({"floor_strike": strike, "strike_type": "greater"}),
             record_response(db, Response("https://example.com", {}, "2026-01-01Z", 200))))
    db.commit()
    assert _prior_outcomes(db, {"floor_strike": .2, "strike_type": "greater", "event_ticker": "CURRENT"},
                           1735689600) == (1, 1)
    db.close()
