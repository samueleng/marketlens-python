from decimal import Decimal

from scripts.weather_complete_set_scan import book_cost, book_proceeds, scan, yes_asset_id


def test_order_book_walk_sorts_levels_and_requires_full_depth():
    book = {
        "min_order_size": "5",
        "asks": [{"price": "0.50", "size": "3"}, {"price": "0.40", "size": "2"}],
        "bids": [{"price": "0.50", "size": "3"}, {"price": "0.60", "size": "2"}],
    }
    assert book_cost(book, Decimal(5)) == Decimal("2.30")
    assert book_proceeds(book, Decimal(5)) == Decimal("2.70")
    assert book_cost(book, Decimal(6)) is None
    assert book_proceeds(book, Decimal(6)) is None
    assert book_cost(book, Decimal(4)) is None
    assert yes_asset_id({"version": "v1", "clobTokenIds": '["yes", "no"]'}) == "yes"


def test_complete_set_scores_both_funded_directions():
    event = {
        "id": "one", "slug": "weather-one", "negRisk": True,
        "markets": [
            {"active": True, "closed": False, "enableOrderBook": True,
             "version": "v2", "positionIds": ["yes-a", "no-a"]},
            {"active": True, "closed": False, "enableOrderBook": True,
             "version": "v2", "positionIds": ["yes-b", "no-b"]},
        ],
    }
    books = [
        {"asset_id": "yes-a", "timestamp": "1", "min_order_size": "5",
         "asks": [{"price": "0.45", "size": "5"}],
         "bids": [{"price": "0.42", "size": "5"}]},
        {"asset_id": "yes-b", "timestamp": "2", "min_order_size": "5",
         "asks": [{"price": "0.46", "size": "5"}],
         "bids": [{"price": "0.43", "size": "5"}]},
    ]
    result = scan([event], books)[0]
    assert result["cost_per_share"] == "0.91"
    assert result["gross_margin_per_share"] == "0.09"
    assert result["sell_proceeds_per_share"] == "0.85"
    assert result["sell_gross_margin_per_share"] == "-0.15"
    assert result["min_book_timestamp_ms"] == 1
    assert result["max_book_timestamp_ms"] == 2

    books[0]["bids"][0]["price"] = "0.55"
    books[1]["bids"][0]["price"] = "0.50"
    assert scan([event], books)[0]["sell_gross_margin_per_share"] == "0.05"
