"""Structural and accounting invariants; synthetic prices prove no historical edge."""
from __future__ import annotations

import json
import datetime as dt

from marketlens.kalshi_research.api import Response
from marketlens.kalshi_research.arbitrage import (
    _grid_candidate, _next_aligned, screen_nested, screen_partitions,
)
from marketlens.kalshi_research.execution import Quote
from marketlens.kalshi_research.passive import _simulate
from marketlens.kalshi_research.shipping import _probabilities, _quantile
from marketlens.kalshi_research import shipping
from marketlens.kalshi_research.store import connect, record_response


def _market(db, ticker: str, strike: float, *, kind: str = "greater") -> None:
    raw = {"ticker": ticker, "event_ticker": "KXCPI-25JAN", "strike_type": kind,
           "floor_strike": strike, "cap_strike": None,
           "close_time": "2025-01-02T00:10:00Z",
           "settlement_ts": "2025-01-03T00:00:00Z",
           "rules_primary": f"If the same CPI is above {strike}, then Yes.",
           "rules_secondary": "same publication"}
    rid = record_response(db, Response("https://example.test/market", raw,
                                       "2025-01-04T00:00:00Z", 200))
    db.execute("""INSERT INTO markets(ticker,event_ticker,series_ticker,tier,close_time,settlement_ts,
        result,volume_fp,rules_primary,rules_secondary,raw_json,response_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ticker, raw["event_ticker"], "KXCPI", "historical", raw["close_time"],
         raw["settlement_ts"], "yes", "10", raw["rules_primary"],
         raw["rules_secondary"], json.dumps(raw), rid))


def _candle(db, ticker: str, ts: int, bid: float, ask: float) -> None:
    rid = record_response(db, Response("https://example.test/candle", {},
                                       "2025-01-04T00:00:00Z", 200))
    db.execute("INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)",
               (ticker, 1, ts, str(bid), str(ask), "1", "{}", rid))


def test_nested_quotes_require_independent_aligned_later_observation(tmp_path):
    db = connect(tmp_path / "research.sqlite")
    _market(db, "LOW", 1)
    _market(db, "HIGH", 2)
    base = 1735776000  # UTC 2025-01-02 00:00
    _candle(db, "LOW", base+60, .35, .40)
    _candle(db, "HIGH", base+60, .70, .75)
    _candle(db, "LOW", base+120, .75, .80)
    _candle(db, "HIGH", base+120, .10, .15)
    db.commit()
    result = screen_nested(db, ["KXCPI"], [2025])
    row = result["opportunities"][0]
    assert result["strategies"][0]["gross_violations"] == 1
    assert row["gross_edge_per_pair"] == .3
    assert row["delay_0_net_10"] < 0
    assert row["historical_semantics_verified"] is False
    assert row["fills_proven"] is False
    assert _next_aligned({60: Quote("LOW", 60, .1, .2)},
                         {120: Quote("HIGH", 120, .1, .2)}, 0, 0, 300) is None
    db.close()


def test_partition_needs_tails_and_historical_proof(tmp_path):
    def m(kind, floor=None, cap=None):
        return {"strike_type": kind, "floor_strike": floor, "cap_strike": cap,
                "close_time": "same", "rules_secondary": "same",
                "rules_primary": f"WTI on date is {dict(less='below', greater='above', between='between')[kind]} price"}
    ladder = [m("less", cap=56), m("between", 56, 56.99),
              m("between", 57, 57.99), m("greater", floor=57.99)]
    assert _grid_candidate(ladder)[0]
    assert not _grid_candidate(ladder[1:])[0]
    assert not _grid_candidate([ladder[0], m("between", 56.01, 56.99), *ladder[2:]])[0]
    db = connect(tmp_path / "empty.sqlite")
    assert screen_partitions(db, ["KXWTI"], [2025])["summary"].get("inspected_events", 0) == 0
    db.close()


def test_shipping_thresholds_and_probabilities_are_training_only_inputs():
    assert _quantile(list(range(100)), .9) == 89
    p = _probabilities([40, 41, 40, 41], [20, 21, 20, 21], 30)
    assert p["rolling_empirical"] > p["seasonal_empirical"]
    assert all(0 <= value <= 1 for value in p.values())
    assert _probabilities([0, 0], [0, 0], 1)["rolling_negative_binomial"] == 0


def test_shipping_2026_threshold_does_not_retrain_on_inspected_2025(monkeypatch, tmp_path):
    values = [(dt.date(2019, 1, 1)+dt.timedelta(days=i),
               1 if (dt.date(2019, 1, 1)+dt.timedelta(days=i)).year <= 2024 else 100)
              for i in range((dt.date(2027, 1, 1)-dt.date(2019, 1, 1)).days)]
    monkeypatch.setattr(shipping, "FIELDS", ("n_total",))
    monkeypatch.setattr(shipping, "QUANTILES", (.9,))
    monkeypatch.setattr(shipping, "_series", lambda db, field, horizon: values if horizon == "daily" else [])
    db = connect(tmp_path / "shipping.sqlite")
    result = shipping.evaluate_shipping(db, test_year=2026)
    assert result["results"][0]["threshold"] == 1
    assert result["results"][0]["training_observations"] == 2192
    db.close()


def test_passive_cash_cap_and_zero_fill_scenario():
    candidate = {"ticker": "A", "event_ticker": "E", "signal_end_ts": 100,
                 "exit_end_ts": 200, "entry_bid": .5, "next_taker_ask": .6,
                 "future_bid": .45, "strict_trade_through_quantity": 100,
                 "possible_fill_evidence": True}
    assert _simulate([candidate], 1000, 100, "maker", 0)["conditional_entries"] == 0
    result = _simulate([candidate, {**candidate, "ticker": "B"}], 1000, 100, "maker", 1)
    assert result["conditional_entries"] == 2
    assert result["cumulative_committed"] <= 100.000001
    assert result["conditional_pnl"] < 0
    assert result["fill_proven"] is False
    assert all(r["fill_proven"] is False for r in result["ledger"])
    stressed = _simulate([candidate], 1000, 10, "maker", 1,
                         fee_multiplier=2, exit_slippage=.01)
    base = _simulate([candidate], 1000, 10, "maker", 1)
    assert stressed["conditional_pnl"] < base["conditional_pnl"]
