import json
from decimal import Decimal

import pytest

from scripts.fed_cross_venue_probe import STATES, kalshi_cost, score


def test_kalshi_ask_is_complement_of_opposite_bids_with_full_depth():
    book = {"orderbook_fp": {"no_dollars": [["0.50", "7"], ["0.55", "3"]],
                             "yes_dollars": [["0.30", "5"]]}}
    assert kalshi_cost(book, "yes", Decimal(5)) == Decimal("2.35")
    assert kalshi_cost(book, "no", Decimal(5)) == Decimal("3.50")
    assert kalshi_cost(book, "yes", Decimal(11)) is None


def test_cross_venue_basket_uses_every_nonhike_state_and_rejects_rule_change():
    rules = "upper bound of the target federal funds range at the January 2027 meeting"
    event = {
        "slug": "fed-decision-in-january-20260729233815502", "active": True,
        "closed": False, "negRisk": True, "description": rules,
        "markets": [{"groupItemTitle": state, "active": True, "closed": False,
                     "enableOrderBook": True, "description": rules, "version": "v1",
                     "clobTokenIds": json.dumps([f"yes-{index}", f"no-{index}"])}
                    for index, state in enumerate(STATES)],
    }
    poly_books = [{"asset_id": f"{side}-{index}", "min_order_size": "5",
                   "asks": [{"price": "0.10" if side == "yes" else "0.90", "size": "5"}]}
                  for index in range(5) for side in ("yes", "no")]
    market = {"ticker": "KXFED-27JAN-T4.25", "status": "active", "strike_type": "greater",
              "floor_strike": 4.25, "rules_primary": "Jan 27, 2027 upper bound above 4.25%"}
    kalshi_book = {"orderbook_fp": {"no_dollars": [["0.55", "5"]],
                                   "yes_dollars": [["0.45", "5"]]}}
    result = score(market, kalshi_book, event, poly_books, Decimal(5))
    assert result["kalshi_yes_plus_poly_nonhike"]["gross_cost_per_1_payoff"] == "0.75"
    assert result["kalshi_yes_plus_poly_nonhike"]["gross_margin_per_1_payoff"] == "0.25"
    assert result["orders_sent"] == 0
    event["markets"][0]["description"] = "different settlement source"
    with pytest.raises(ValueError, match="different rules"):
        score(market, kalshi_book, event, poly_books, Decimal(5))
