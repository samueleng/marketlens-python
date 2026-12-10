import json
from decimal import Decimal

import pytest

from scripts.hormuz_threshold_parity import SLUG, score


def test_nested_threshold_hedge_has_at_least_one_dollar_payoff():
    for lower in range(2, 7):
        for higher in range(lower + 1, 8):
            for actual in range(0, 10):
                assert int(actual >= lower) + int(actual < higher) >= 1


def test_hormuz_screen_requires_matching_rules_and_full_book_depth():
    description = "7-day moving average of transit calls through the Strait of Hormuz, according to IMF PortWatch"
    markets = [{"groupItemTitle": f"{i}+", "description": description,
                "active": True, "closed": False, "enableOrderBook": True,
                "version": "v1", "clobTokenIds": json.dumps([f"yes-{i}", f"no-{i}"])}
               for i in range(2, 8)]
    event = {"slug": SLUG, "description": description,
             "active": True, "closed": False, "markets": markets}
    books = [{"asset_id": f"{side}-{i}", "timestamp": "1000",
              "min_order_size": "5", "asks": [{"price": "0.4" if (side, i) in
                                               (("yes", 2), ("no", 3)) else "0.5", "size": "5"}],
              "bids": [{"price": "0.3", "size": "5"}]}
             for i in range(2, 8) for side in ("yes", "no")]
    result = score(event, books, Decimal(5))
    assert result["pairs_screened"] == 15
    assert result["best_gross_margin_per_1_payoff"] == "0.2"
    assert result["gross_positive_paths"] >= 1
    markets[0]["description"] = "different source"
    with pytest.raises(ValueError, match="changed rules"):
        score(event, books, Decimal(5))
