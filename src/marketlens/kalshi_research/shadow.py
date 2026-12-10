"""A single read-only forward book observation and bounded follow-up."""
from __future__ import annotations

import json
import sqlite3
import time
from urllib.parse import quote

from .api import PublicClient, utc_now
from .execution import implied_asks, taker_fee, walk_book
from .store import record_response


def shadow_once(client: PublicClient, db: sqlite3.Connection, ticker: str,
                *, requested_quantity: int = 10, probability_yes: float | None = None,
                lower_yes: float | None = None, upper_yes: float | None = None,
                quantity_haircut: float = .25, price_haircut: float = .01,
                follow_seconds: float = 2) -> dict:
    if requested_quantity < 1 or not 0 <= follow_seconds <= 30:
        raise ValueError("invalid quantity or follow delay")
    encoded = quote(ticker, safe="")
    before = utc_now()
    t0 = time.monotonic()
    book = client.get(f"/markets/{encoded}/orderbook", {"depth": 20})
    after = utc_now()
    latency_ms = round((time.monotonic()-t0)*1000, 2)
    market = client.get(f"/markets/{encoded}")
    trades = client.get("/markets/trades", {"ticker": ticker, "limit": 100})
    status = market.body["market"].get("status")
    ladder = implied_asks(book.body)
    walks = {side: walk_book(book.body, side, requested_quantity,
                             quantity_haircut=quantity_haircut, price_haircut=price_haircut)
             for side in ("yes", "no")}
    decision = {"action": "NO_TRADE", "reason": "no point-in-time probability and uncertainty supplied",
                "intended_price": None, "intended_quantity": 0, "fill_proven": False}
    if probability_yes is not None:
        if lower_yes is None or upper_yes is None or not 0 <= lower_yes <= probability_yes <= upper_yes <= 1:
            raise ValueError("valid lower/upper probability bounds required")
        decision["reason"] = "no positive conservative edge at displayed executable depth"
        if status == "active":
            candidates = []
            for side, lower in (("yes", lower_yes), ("no", 1-upper_yes)):
                walk = walks[side]
                ask = walk["weighted_ask"]
                if walk["unavailable_quantity"] > 0 or ask is None:
                    continue
                fee = taker_fee(ask, requested_quantity)
                edge = lower-ask-fee/requested_quantity
                if edge > 0:
                    candidates.append((edge, side, ask))
            if candidates:
                edge, side, ask = max(candidates)
                decision = {"action": "HYPOTHETICAL_BUY", "side": side,
                            "intended_price": ask, "intended_quantity": requested_quantity,
                            "conservative_edge_per_contract": edge,
                            "reason": "displayed ladder supports size under haircuts; future fill unproven",
                            "fill_proven": False}
        else:
            decision["reason"] = f"market status {status}"
    time.sleep(follow_seconds)
    follow = client.get(f"/markets/{encoded}/orderbook", {"depth": 20})
    follow_at = utc_now()
    persisted = implied_asks(follow.body) == ladder
    decision["book_unchanged_at_follow_up"] = persisted
    with db:
        book_id = record_response(db, book)
        market_id = record_response(db, market)
        trade_id = record_response(db, trades)
        follow_id = record_response(db, follow)
        db.execute("""INSERT INTO shadow(ticker,before_at,after_at,latency_ms,status,
            book_response_id,market_response_id,trade_response_id,follow_book_response_id,follow_at,decision_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (ticker, before, after, latency_ms, status, book_id, market_id, trade_id,
             follow_id, follow_at, json.dumps(decision)))
    return {"ticker": ticker, "before_at": before, "after_at": after,
            "network_latency_ms": latency_ms, "status": status,
            "yes_bid": ladder["yes_bid"], "no_bid": ladder["no_bid"],
            "yes_ask": ladder["yes_ask_ladder"][0][0] if ladder["yes_ask_ladder"] else None,
            "no_ask": ladder["no_ask_ladder"][0][0] if ladder["no_ask_ladder"] else None,
            "walks": walks, "recent_public_trades": len(trades.body.get("trades", [])),
            "book_unchanged_at_follow_up": persisted, "follow_at": follow_at,
            "decision": decision, "observed_fill": False}
