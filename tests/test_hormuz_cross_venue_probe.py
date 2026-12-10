import json
from decimal import Decimal

import pytest

from scripts.hormuz_cross_venue_probe import PAIRS, POLY_SLUG, score


def test_cross_venue_cost_and_changed_rules_gate() -> None:
    description = "at least 60; figure shown in the chart"
    event = {"slug": POLY_SLUG, "closed": False, "active": True, "description": description,
             "markets": [{"groupItemTitle": date, "closed": False,
                          "enableOrderBook": True, "description": description,
                          "clobTokenIds": json.dumps([f"yes-{index}", f"no-{index}"])}
                         for index, date in enumerate(PAIRS)]}
    kalshi = {ticker: {"market": {"market": {"ticker": ticker, "status": "active",
                                             "rules_primary": f"above 60 before {deadline}"}},
                       "book": {"orderbook_fp": {"yes_dollars": [["0.10", "5"]]}}}
              for ticker, deadline in PAIRS.values()}
    books = [{"asset_id": f"yes-{index}", "min_order_size": "5",
              "asks": [{"price": "0.05", "size": "5"}]}
             for index in range(len(PAIRS))]
    raw = {"poly_event": event, "poly_books": books, "kalshi": kalshi}
    result = score(raw, Decimal(5))
    assert result["gross_positive_pairs"] == 4
    assert result["pairs"][0]["gross_margin_per_1_conditional_floor"] == "0.05"
    assert not result["executable_profit_verified"]
    event["markets"][0]["description"] = "different rules"
    with pytest.raises(ValueError, match="rules changed"):
        score(raw, Decimal(5))
