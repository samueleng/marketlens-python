from marketlens.kalshi_research.execution import Quote
from marketlens.sgx_discovery import (
    _apply_cash_limit, _conditional_trade, _next_quote, _signals_for_event,
)


def _market(ticker: str, result: str = "yes") -> dict:
    return {"ticker": ticker, "event": "FED-TEST", "category": "rates",
            "series": "KXFED", "year": "2025", "question": "Fed upper bound > 4%?",
            "rules_primary": "Federal Reserve target upper bound > 4%",
            "rules_secondary": "resolves after meeting",
            "settlement_source": "Federal Reserve official website",
            "historical_rules_verified": False, "trades_complete": False,
            "close_ts": 100000, "settlement_ts": 100100, "result": result}


def test_event_selection_uses_first_observed_quote_not_later_better_price():
    first = _market("FIRST")
    later = _market("LATER")
    quotes = {"FIRST": [Quote("FIRST", 50000, .10, .20)],
              "LATER": [Quote("LATER", 50060, .49, .51)]}
    selected = _signals_for_event([first, later], quotes, "favorite")
    assert len(selected) == 1
    assert selected[0]["market"]["ticker"] == "FIRST"
    assert selected[0]["side"] == "no"


def test_policy_persistence_uses_only_earlier_settled_event():
    market = {**_market("T"), "strike": 4.0}
    quotes = {"T": [Quote("T", 50000, .4, .6)]}
    history = {4.0: [(40000, "OLD", "yes"), (70000, "FUTURE", "no")]}
    selected = _signals_for_event([market], quotes, "policy_persistence", history)
    assert selected[0]["side"] == "yes"
    assert selected[0]["prior_event"] == "OLD"
    assert _signals_for_event([market], quotes, "policy_persistence",
                              {4.0: [(70000, "FUTURE", "no")]}) == []


def test_next_quote_respects_delay_and_freshness():
    quotes = [Quote("T", 50000, .4, .6), Quote("T", 50060, .45, .55),
              Quote("T", 51000, .49, .51)]
    assert _next_quote(quotes, 50000, 60, 52000).end_ts == 50060
    assert _next_quote(quotes, 50000, 180, 52000) is None


def test_conditional_payoff_includes_rounded_fee_and_does_not_prove_fill():
    market = _market("T")
    observed = Quote("T", 50000, .4, .6)
    signal = {"market": market, "quote": observed, "side": "yes", "mid": .5}
    quotes = {"T": [observed, Quote("T", 50060, .5, .6)]}
    row = _conditional_trade(signal, quotes, size=10, delay=60, slippage=0)
    assert row["status"] == "conditional_quote_only"
    assert row["fee"] == .17
    assert row["conditional_net_pnl"] == 3.83
    assert row["capital_committed"] == 6.17
    assert row["fill_proven"] is False
    assert _conditional_trade(signal, quotes, size=10, delay=180,
                              slippage=0)["conditional_net_pnl"] is None


def test_capital_stays_locked_until_settlement():
    rows = [
        {"event": "A", "entry_ts": 100, "settlement_ts": 200,
         "capital_committed": 600.0, "conditional_net_pnl": -100.0, "status": "conditional_quote_only"},
        {"event": "B", "entry_ts": 150, "settlement_ts": 250,
         "capital_committed": 500.0, "conditional_net_pnl": 100.0, "status": "conditional_quote_only"},
        {"event": "C", "entry_ts": 210, "settlement_ts": 300,
         "capital_committed": 500.0, "conditional_net_pnl": 100.0, "status": "conditional_quote_only"},
    ]
    assert _apply_cash_limit(rows) == 600.0
    assert rows[1]["status"] == "portfolio_cash_limit"
    assert rows[1]["conditional_net_pnl"] is None
    assert rows[2]["status"] == "conditional_quote_only"
