from datetime import datetime, timezone
from decimal import Decimal

from scripts.niche_candidate_recheck import evaluate, sale_proceeds_fee
from scripts.niche_complete_set_sweep import eligible_metadata


def test_sweep_requires_future_open_multi_outcome_books():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    markets = [{"active": True, "closed": False, "enableOrderBook": True,
                "version": "v2", "positionIds": [f"yes-{i}", f"no-{i}"]}
               for i in range(3)]
    event = {"negRisk": True, "active": True, "closed": False,
             "endDate": "2026-12-13T15:15:00Z", "markets": markets}
    assert eligible_metadata(event, now)
    assert not eligible_metadata({**event, "endDate": "2026-12-09T15:15:00Z"}, now)
    assert not eligible_metadata({**event, "negRisk": False}, now)
    markets[0]["enableOrderBook"] = False
    assert not eligible_metadata(event, now)


def test_sports_fee_wipes_out_one_cent_gross_basket():
    prices = ["0.29", "0.28", "0.44"]
    markets = [{"active": True, "closed": False, "enableOrderBook": True,
                "version": "v2", "positionIds": [f"yes-{i}", f"no-{i}"]}
               for i in range(3)]
    event = {"slug": "match", "negRisk": True, "active": True, "closed": False,
             "tags": [{"slug": "sports"}], "markets": markets}
    books = [{"asset_id": f"yes-{i}", "timestamp": "1", "min_order_size": "5",
              "bids": [{"price": price, "size": "5"}], "asks": []}
             for i, price in enumerate(prices)]
    raw = {"slug": "match", "event": event,
           "captures": [{"received_at": "now", "books": books}]}
    result = evaluate(raw, Decimal(5), Decimal("0.05"))["captures"][0]
    assert result["gross_margin_per_share"] == "0.01"
    assert result["estimated_taker_fee_per_share"] == "0.032695"
    assert Decimal(result["estimated_net_margin_per_share_before_conversion"]) < 0
    assert Decimal(result["net_margin_with_60pct_fee_rebate_before_conversion"]) < 0
    assert sale_proceeds_fee(books[0], Decimal(6), Decimal("0.05")) is None
